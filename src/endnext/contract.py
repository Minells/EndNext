"""OpenAPI 3.0 and 3.1 adapter for offline response checks."""

import hashlib
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import islice
from pathlib import Path
from typing import cast

from jsonschema.exceptions import SchemaError, ValidationError
from jsonschema_path import SchemaPath
from openapi_core import OpenAPI
from openapi_core.templating.responses.exceptions import ResponseNotFound
from openapi_core.templating.responses.finders import ResponseFinder
from openapi_core.validation.schemas import (
    oas30_read_schema_validators_factory,
    oas31_schema_validators_factory,
)
from referencing.exceptions import Unresolvable

from .evidence import (
    SCHEMA_FINDING_LIMIT,
    SCHEMA_RULE,
    Assertion,
    Inventory,
    InventoryOperation,
    Operation,
    SecurityRequirements,
)
from .inputs import (
    METHODS,
    Fixture,
    InputError,
    Json,
    JsonObject,
    read_file,
    walk,
)
from .yaml_input import decode_contract

_DIALECTS = {
    "https://spec.openapis.org/oas/3.1/dialect/base",
    "https://json-schema.org/draft/2020-12/schema",
}
_JSON_TYPES = {
    type(None): "null",
    bool: "boolean",
    int: "integer",
    float: "number",
    str: "string",
    list: "array",
    dict: "object",
}


def _check_offline_references(document: JsonObject) -> None:
    # Inspect the entire tree before either validator can initiate resolution.
    references = (
        "$ref",
        "$dynamicRef",
        "$recursiveRef",
        "operationRef",
        "externalValue",
    )
    for node in walk(document, "contract"):
        if not isinstance(node, dict):
            continue
        for keyword in references:
            value = node.get(keyword)
            if isinstance(value, str) and not value.startswith("#"):
                raise InputError(
                    "External references are unsupported. Bundle the contract into one file with same-document fragments, then try again."
                )
        if isinstance(node.get("$id"), str):
            raise InputError("Schema $id is unsupported in a single-document contract.")
        dialects = (node.get("$schema"), node.get("jsonSchemaDialect"))
        if any(
            isinstance(value, str) and value.rstrip("#") not in _DIALECTS
            for value in dialects
        ):
            raise InputError("The contract uses an unsupported schema dialect.")


@dataclass(frozen=True)
class ResponseSelection:
    operation: Operation
    media_types: list[str] | None
    media: SchemaPath | None = None


@dataclass(frozen=True)
class Contract:
    api: OpenAPI
    digest: str
    openapi_30: bool = False

    @classmethod
    def load(cls, path: Path) -> "Contract":
        data = read_file(path, "contract")
        document = decode_contract(path, data)
        version = document.get("openapi")
        if not isinstance(version, str):
            raise InputError("The contract requires an OpenAPI version.")
        if not re.fullmatch(r"3\.[01]\.[0-9]+", version):
            raise InputError("Only OpenAPI 3.0.x and 3.1.x contracts are supported.")
        openapi_30 = version.startswith("3.0.")
        _check_offline_references(document)
        try:
            api = OpenAPI.from_dict(document)
        except ValidationError as error:
            if openapi_30 and error.absolute_path:
                location = "/" + "/".join(
                    str(item).replace("~", "~0").replace("/", "~1")
                    for item in error.absolute_path
                    if isinstance(item, (str, int))
                )
                if len(location) <= 200 and location.isprintable():
                    raise InputError(
                        f"OpenAPI 3.0 could not read {location}. Check the fields against the 3.0 schema."
                    ) from None
            raise InputError(
                "The OpenAPI contract is invalid or has an unresolved reference."
            ) from None
        except (SchemaError, Unresolvable, RecursionError):
            raise InputError(
                "The OpenAPI contract is invalid or has an unresolved reference."
            ) from None
        return cls(api, hashlib.sha256(data).hexdigest(), openapi_30)

    def inventory(self) -> Inventory:
        paths = self.api.spec / "paths"
        operations = []
        try:
            if paths.exists():
                for template, path in sorted(paths.str_items()):
                    if not template.startswith("/"):
                        continue
                    for method in METHODS:
                        if method in path:
                            operations.append(
                                _inventory_operation(path / method, method, template)
                            )
            return Inventory(_declared_security(self.api.spec), operations)
        except (SchemaError, Unresolvable, RecursionError):
            raise InputError(
                "The OpenAPI contract has an invalid schema or reference."
            ) from None

    def select_response(self, fixture: Fixture) -> ResponseSelection:
        spec = self.api.spec / "paths" / fixture.path_template / fixture.method
        if not spec.exists():
            raise InputError("The fixture operation is absent from the contract.")
        operation = _operation(spec, fixture.method, fixture.path_template)
        responses = spec / "responses"
        if not responses.exists():
            return ResponseSelection(operation, None)
        try:
            response = ResponseFinder(responses).find(str(fixture.status))
            media_types = _media_types(response)
            media = None
            if fixture.media_type is not None:
                family = fixture.media_type.partition("/")[0] + "/*"
                for candidate in (fixture.media_type, family, "*/*"):
                    if candidate in media_types:
                        media = response / "content" / candidate
                        break
            return ResponseSelection(operation, media_types, media)
        except ResponseNotFound:
            return ResponseSelection(operation, None)
        except (SchemaError, Unresolvable, RecursionError):
            raise InputError(
                "The OpenAPI contract has an invalid schema or reference."
            ) from None

    def check(
        self, fixture: Fixture, selection: ResponseSelection
    ) -> tuple[Operation, tuple[Assertion, ...]]:
        try:
            return selection.operation, self._check_body(fixture, selection)
        except (SchemaError, Unresolvable, RecursionError):
            raise InputError(
                "The OpenAPI contract has an invalid schema or reference."
            ) from None

    def _check_body(
        self, fixture: Fixture, selection: ResponseSelection
    ) -> tuple[Assertion, ...]:
        if selection.media is None or "schema" not in selection.media:
            raise InputError("The selected contract response has no body schema.")
        schema = selection.media / "schema"
        value = schema.read_value()
        if value is False:
            return (
                Assertion(
                    SCHEMA_RULE,
                    "FAIL",
                    "The documented JSON response body schema.",
                    "The boolean response schema rejects every JSON body.",
                    "",
                    constraint=_constraint(["false"]),
                ),
            )
        if value is True:
            return (
                Assertion(
                    SCHEMA_RULE,
                    "PASS",
                    "The documented JSON response body schema.",
                    "The boolean response schema accepts any JSON body.",
                ),
            )
        factory = (
            oas30_read_schema_validators_factory
            if self.openapi_30
            else oas31_schema_validators_factory
        )
        validator = factory.create(self.api.spec, schema)
        errors = validator.validator.iter_errors(_ordered(fixture.body))
        findings = _collect_failures(errors)
        if findings:
            return findings
        return (
            Assertion(
                SCHEMA_RULE,
                "PASS",
                "The documented JSON response body schema.",
                "The response body matches its schema.",
            ),
        )


def _operation(spec: SchemaPath, method: str, template: str) -> Operation:
    return Operation(method.upper(), template, (spec / "operationId").read_str(None))


def _declared_security(spec: SchemaPath) -> SecurityRequirements | None:
    security = spec / "security"
    if not security.exists():
        return None
    return cast(SecurityRequirements, security.read_value())


def _media_types(spec: SchemaPath) -> list[str]:
    content = spec / "content"
    return sorted(content.str_keys()) if content.exists() else []


def _inventory_operation(
    spec: SchemaPath, method: str, template: str
) -> InventoryOperation:
    responses = spec / "responses"
    return InventoryOperation(
        operation=_operation(spec, method, template),
        request_media_types=_media_types(spec / "requestBody"),
        response_media_types={
            status: _media_types(response)
            for status, response in sorted(responses.str_items())
            if not status.startswith("x-")
        }
        if responses.exists()
        else {},
        declared_security=_declared_security(spec),
    )


def _ordered(body: Json) -> Json:
    if isinstance(body, list):
        return [_ordered(item) for item in body]
    if isinstance(body, dict):
        return {key: _ordered(body[key]) for key in sorted(body)}
    return body


def _constraint(path: list[str | int]) -> str:
    encoded = json.dumps(path, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def _collect_failures(errors: Iterator[ValidationError]) -> tuple[Assertion, ...]:
    findings: dict[tuple[str, str], Assertion] = {}
    truncated = False
    for error in islice(errors, 4 * SCHEMA_FINDING_LIMIT + 1):
        finding = _schema_failure(error)
        assert finding.constraint is not None and finding.field is not None
        key = (finding.field, finding.constraint)
        if key not in findings and len(findings) >= SCHEMA_FINDING_LIMIT:
            truncated = True
            break
        findings.setdefault(key, finding)
    else:
        # Also bound raw errors when many dynamic paths collapse to one public field.
        truncated = next(errors, None) is not None
    ordered = tuple(findings[key] for key in sorted(findings))
    return (replace(ordered[0], truncated=True), *ordered[1:]) if truncated else ordered


def _schema_failure(error: ValidationError) -> Assertion:
    # Only static messages, schema paths and JSON type names go into the report.
    schema_path = list(error.absolute_schema_path)
    declared_names = {
        name
        for keyword, name in zip(schema_path, schema_path[1:], strict=False)
        if keyword == "properties" and isinstance(name, str)
    }
    segments = [
        str(part).replace("~", "~0").replace("/", "~1")
        if type(part) is int or part in declared_names
        else "[redacted]"
        for part in error.absolute_path
    ]
    if error.validator == "required" and isinstance(error.validator_value, list):
        for field in error.validator_value:
            if (
                isinstance(field, str)
                and error.message == f"{field!r} is a required property"
            ):
                segments.append(field.replace("~", "~0").replace("/", "~1"))
                break
    pointer = "".join(f"/{part}" for part in segments)
    constraint = _constraint(schema_path)
    if error.validator == "type":
        observed = _JSON_TYPES[type(error.instance)]
        allowed = error.validator_value
        types = allowed if isinstance(allowed, list) else [allowed]
        if all(
            isinstance(item, str) and item in _JSON_TYPES.values() for item in types
        ):
            expected = " or ".join(str(item) for item in types)
            return Assertion(
                SCHEMA_RULE,
                "FAIL",
                expected,
                f"The schema expects {expected}. The observed JSON type is {observed}.",
                pointer,
                observed,
                constraint,
            )
    return Assertion(
        SCHEMA_RULE,
        "FAIL",
        "The documented JSON response body schema.",
        "A schema constraint failed at this location.",
        pointer,
        constraint=constraint,
    )
