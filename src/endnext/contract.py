"""OpenAPI 3.0 and 3.1 adapter for offline response checks."""

import hashlib
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import islice
from pathlib import Path
from typing import cast

from jsonschema.exceptions import SchemaError, ValidationError, best_match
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
    MAX_CONTRACT_BYTES,
    MAX_CONTRACT_NODES,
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
    for node in walk(document, "contract", MAX_CONTRACT_NODES):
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


# Values under these keys are data, not schema objects.
_SCHEMA_DATA_KEYS = {"example", "examples", "default", "enum", "const"}


def _drop_empty_required(document: JsonObject) -> None:
    """Treat an empty 3.0 required array as absent.

    OpenAPI 3.0 schemas require at least one entry, yet generators such as
    drf-spectacular emit ``required: []``. Both forms mean that no property is
    required, so the contract keeps its meaning and its digest.
    """
    stack: list[Json] = [document]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        if node.get("required") == []:
            del node["required"]
        stack.extend(
            value
            for key, value in node.items()
            if key not in _SCHEMA_DATA_KEYS and not key.startswith("x-")
        )


_OPENAPI_30_HINTS = {
    "minItems": "An empty array is not allowed here",
    "required": "A required field is missing",
    "additionalProperties": "An unknown field is present",
    "type": "A field has the wrong JSON type",
    "enum": "A field uses a value the 3.0 schema does not allow",
    "pattern": "A field name or value has an unsupported format",
    "uniqueItems": "An array repeats an entry",
}


def _pointer(parts: object) -> str:
    return "/" + "/".join(
        str(item).replace("~", "~0").replace("/", "~1")
        for item in cast(list[object], parts)
        if isinstance(item, (str, int))
    )


def _openapi_30_problem(error: ValidationError) -> str | None:
    if not error.absolute_path:
        return None
    # oneOf failures hide the useful cause among the alternatives. Prefer one
    # that is not the "$ref" alternative of a Reference object.
    cause = error
    if error.context:
        candidates = [
            item
            for item in error.context
            if not (item.validator == "required" and item.validator_value == ["$ref"])
        ]
        cause = best_match(candidates or error.context)
    location = _pointer(list(cause.absolute_path))
    if len(location) > 200 or not location.isprintable():
        return None
    message = f"OpenAPI 3.0 could not read {location}."
    hint = _OPENAPI_30_HINTS.get(str(cause.validator))
    if hint is not None:
        message += f" {hint} (3.0 schema rule {cause.validator})."
    return message + " Check the fields against the 3.0 schema."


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
        data = read_file(path, "contract", MAX_CONTRACT_BYTES)
        document = decode_contract(path, data)
        version = document.get("openapi")
        if not isinstance(version, str):
            raise InputError("The contract requires an OpenAPI version.")
        if not re.fullmatch(r"3\.[01]\.[0-9]+", version):
            raise InputError("Only OpenAPI 3.0.x and 3.1.x contracts are supported.")
        openapi_30 = version.startswith("3.0.")
        _check_offline_references(document)
        if openapi_30:
            _drop_empty_required(document)
        try:
            api = OpenAPI.from_dict(document)
        except ValidationError as error:
            if openapi_30 and (message := _openapi_30_problem(error)) is not None:
                raise InputError(message) from None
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
                                _inventory_operation(
                                    path / method, method, template, path
                                )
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
    spec: SchemaPath, method: str, template: str, path: SchemaPath | None = None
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
        required_query_parameters=_required_query_parameters(spec, path),
    )


def _required_query_parameters(spec: SchemaPath, path: SchemaPath | None) -> list[str]:
    # Operation parameters override path-item parameters with the same name.
    required: dict[str, bool] = {}
    for owner in (path, spec):
        if owner is None or not (owner / "parameters").exists():
            continue
        for parameter in owner / "parameters":
            if (parameter / "in").read_str(None) != "query":
                continue
            name = (parameter / "name").read_str(None)
            if name is not None:
                required[name] = (parameter / "required").read_bool(False)
    return sorted(name for name, needed in required.items() if needed)


def _ordered(body: Json) -> Json:
    if isinstance(body, list):
        return [_ordered(item) for item in body]
    if isinstance(body, dict):
        return {key: _ordered(body[key]) for key in sorted(body)}
    return body


def _constraint(path: list[str | int]) -> str:
    encoded = json.dumps(path, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


# Raw validator errors examined per response. Large lists repeat one problem per
# item, so the scan reaches well past the reported findings.
SCHEMA_ERROR_SCAN_LIMIT = 4096


def _collect_failures(errors: Iterator[ValidationError]) -> tuple[Assertion, ...]:
    """Report every distinct violated constraint before repeating any of them."""
    by_constraint: dict[str, dict[str, Assertion]] = {}
    truncated = False
    for error in islice(errors, SCHEMA_ERROR_SCAN_LIMIT):
        finding = _schema_failure(error)
        assert finding.constraint is not None and finding.field is not None
        by_constraint.setdefault(finding.constraint, {}).setdefault(
            finding.field, finding
        )
    else:
        truncated = next(errors, None) is not None
    queues = [list(fields.values()) for fields in by_constraint.values()]
    selected: dict[tuple[str, str], Assertion] = {}
    depth = 0
    while len(selected) < SCHEMA_FINDING_LIMIT and any(len(q) > depth for q in queues):
        for queue in queues:
            if depth < len(queue) and len(selected) < SCHEMA_FINDING_LIMIT:
                finding = queue[depth]
                assert finding.field is not None and finding.constraint is not None
                selected[(finding.field, finding.constraint)] = finding
        depth += 1
    if sum(len(queue) for queue in queues) > len(selected):
        truncated = True
    ordered = tuple(selected[key] for key in sorted(selected))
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
    expectation, reason = _constraint_text(error)
    return Assertion(
        SCHEMA_RULE,
        "FAIL",
        expectation,
        reason,
        pointer,
        constraint=constraint,
    )


_BOUNDS = {
    "minLength": "at least {} characters",
    "maxLength": "at most {} characters",
    "minItems": "at least {} items",
    "maxItems": "at most {} items",
    "minProperties": "at least {} properties",
    "maxProperties": "at most {} properties",
    "minimum": "a value of at least {}",
    "maximum": "a value of at most {}",
    "exclusiveMinimum": "a value greater than {}",
    "exclusiveMaximum": "a value less than {}",
    "multipleOf": "a multiple of {}",
}
_STATIC = {
    "required": ("A documented required property.", "A required property is missing."),
    "enum": (
        "A documented enum value.",
        "The value is not one of the documented enum values.",
    ),
    "const": (
        "The documented constant value.",
        "The value differs from the documented constant.",
    ),
    "pattern": (
        "A value matching the documented pattern.",
        "The value does not match the documented pattern.",
    ),
    "additionalProperties": (
        "Only documented properties.",
        "The object has a property the schema does not allow.",
    ),
    "unevaluatedProperties": (
        "Only documented properties.",
        "The object has a property the schema does not allow.",
    ),
    "uniqueItems": ("Unique array items.", "The array repeats an item."),
    "oneOf": (
        "Exactly one documented alternative.",
        "The value matches none or several of the documented alternatives.",
    ),
    "anyOf": (
        "A documented alternative.",
        "The value matches none of the documented alternatives.",
    ),
    "not": (
        "A value the schema does not exclude.",
        "The value matches a schema the contract excludes.",
    ),
}
_FORMAT = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def _constraint_text(error: ValidationError) -> tuple[str, str]:
    # Wording uses the schema keyword and schema-side values only, never the
    # observed instance, so reports stay free of response content.
    keyword = str(error.validator)
    value = error.validator_value
    if keyword == "format" and isinstance(value, str) and _FORMAT.fullmatch(value):
        return (
            f"A value in format {value}.",
            f"The value does not match the documented format {value}.",
        )
    if (
        keyword in _BOUNDS
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
    ):
        bound = _BOUNDS[keyword].format(value)
        return f"{bound[0].upper()}{bound[1:]}.", f"The schema expects {bound}."
    if keyword in _STATIC:
        return _STATIC[keyword]
    return (
        "The documented JSON response body schema.",
        "A schema constraint failed at this location.",
    )
