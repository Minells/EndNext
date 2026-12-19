"""Offline GraphQL query and unary gRPC response verification."""

import base64
import binascii
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .evidence import Assertion, Operation, Verdict, counts
from .inputs import InputError, Json, JsonObject, decode_json, read_file, walk

_NAME = re.compile(r"[_A-Za-z][_0-9A-Za-z]{0,127}")
_QUALIFIED = re.compile(r"[_A-Za-z][_0-9A-Za-z]*(?:\.[_A-Za-z][_0-9A-Za-z]*){1,15}")


@dataclass(frozen=True)
class Problem:
    verdict: Verdict
    field: str
    reason: str


def _named(items: Json) -> dict[str, JsonObject]:
    if not isinstance(items, list):
        return {}
    result: dict[str, JsonObject] = {}
    for item in items:
        name = item.get("name") if isinstance(item, dict) else None
        if isinstance(item, dict) and isinstance(name, str) and _NAME.fullmatch(name):
            if name in result:
                raise InputError("The protocol description contains duplicate names.")
            result[name] = item
    return result


def _read(path: Path, label: str) -> tuple[JsonObject, str]:
    data = read_file(path, label)
    document = decode_json(data, label)
    for _ in walk(document, label):
        pass
    return document, hashlib.sha256(data).hexdigest()


def _assertion(rule: str, expected: str, problem: Problem | None) -> Assertion:
    if problem is None:
        return Assertion(
            rule, "PASS", expected, "The saved response matches this expectation."
        )
    return Assertion(rule, problem.verdict, expected, problem.reason, problem.field)


def _graphql_value(
    value: Json, item: Json, types: dict[str, JsonObject], path: str
) -> Problem | None:
    if not isinstance(item, dict):
        return Problem(
            "INCONCLUSIVE", path, "The introspection result lacks this field type."
        )
    kind, name = item.get("kind"), item.get("name")
    if not isinstance(kind, str):
        return Problem(
            "INCONCLUSIVE", path, "The introspection result lacks this field type."
        )
    if kind == "NON_NULL":
        return (
            Problem("FAIL", path, "The selected field is non-null.")
            if value is None
            else _graphql_value(value, item.get("ofType"), types, path)
        )
    if value is None:
        return None
    if kind == "LIST":
        if not isinstance(value, list):
            return Problem("FAIL", path, "Expected a GraphQL list.")
        for index, result in enumerate(value):
            if problem := _graphql_value(
                result, item.get("ofType"), types, f"{path}/{index}"
            ):
                return problem
        return None
    if kind == "SCALAR":
        valid = {
            "Int": type(value) is int and -(2**31) <= value < 2**31,
            "Float": type(value) in (int, float),
            "String": isinstance(value, str),
            "ID": isinstance(value, str),
            "Boolean": isinstance(value, bool),
        }
        if isinstance(name, str) and name in valid:
            return (
                None
                if valid[name]
                else Problem("FAIL", path, f"Expected a GraphQL {name} value.")
            )
        return Problem(
            "INCONCLUSIVE", path, "Custom scalar rules require additional evidence."
        )
    definition = types.get(name, {}) if isinstance(name, str) else {}
    if kind == "ENUM":
        known = _named(definition.get("enumValues"))
        if not known:
            return Problem(
                "INCONCLUSIVE", path, "The introspection result lacks the enum values."
            )
        return (
            None
            if isinstance(value, str) and value in known
            else Problem("FAIL", path, "Expected a declared GraphQL enum value.")
        )
    if kind in {"OBJECT", "UNION", "INTERFACE"}:
        if not isinstance(value, dict):
            return Problem(
                "FAIL", path, "Expected an object for the selected GraphQL type."
            )
        if kind in {"UNION", "INTERFACE"}:
            actual = value.get("__typename")
            if not isinstance(actual, str):
                return Problem(
                    "INCONCLUSIVE",
                    path,
                    "Select __typename to verify the concrete response type.",
                )
            if actual not in _named(definition.get("possibleTypes")):
                return Problem(
                    "FAIL",
                    path,
                    "The concrete response type is outside the declared alternatives.",
                )
            definition = types.get(actual, {})
        fields = _named(definition.get("fields"))
        for key in sorted(value):
            if key == "__typename":
                if value[key] != definition.get("name"):
                    return Problem(
                        "FAIL",
                        path + "/__typename",
                        "The response type name differs from the declared type.",
                    )
                continue
            if key not in fields:
                return Problem(
                    "INCONCLUSIVE",
                    path,
                    "A returned field is undeclared or aliased. The query selection is unavailable.",
                )
            if problem := _graphql_value(
                value[key], fields[key].get("type"), types, f"{path}/{key}"
            ):
                return problem
        return None
    return Problem(
        "INCONCLUSIVE", path, "This GraphQL type is not available in the description."
    )


def _graphql(
    schema: JsonObject, response: JsonObject, name: str
) -> tuple[Operation, tuple[Assertion, ...]]:
    if not _NAME.fullmatch(name):
        raise InputError("Choose a single root GraphQL query field.")
    data = schema.get("data", schema)
    introspection = data.get("__schema") if isinstance(data, dict) else None
    if not isinstance(introspection, dict):
        raise InputError("Supply an introspection response containing __schema.")
    root = introspection.get("queryType")
    root_name = root.get("name") if isinstance(root, dict) else None
    types = _named(introspection.get("types"))
    root_type = types.get(root_name, {}) if isinstance(root_name, str) else {}
    field = _named(root_type.get("fields")).get(name)
    if field is None:
        raise InputError("The GraphQL description has no matching root query field.")
    result = response.get("data")
    errors = response.get("errors", [])
    if not isinstance(errors, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("message"), str)
        for item in errors
    ):
        raise InputError("A GraphQL errors array must contain records with a message.")
    execution = (
        Problem(
            "FAIL",
            "/errors",
            f"The saved response contains {len(errors)} GraphQL error records.",
        )
        if errors
        else None
    )
    location = f"/data/{name}"
    body: Problem | None
    if not isinstance(result, dict) or name not in result:
        body = Problem(
            "INCONCLUSIVE",
            location,
            "The saved response has no value for the selected field.",
        )
    else:
        body = _graphql_value(result[name], field.get("type"), types, location)
    return Operation("GRAPHQL", f"/query/{name}", name), (
        _assertion(
            "graphql.execution",
            "A GraphQL response without execution errors.",
            execution,
        ),
        _assertion(
            "graphql.response.type", "A value matching the selected field type.", body
        ),
    )


def _grpc_description(
    schema: JsonObject, operation: str
) -> tuple[JsonObject, dict[str, JsonObject], dict[str, set[str]]]:
    files = schema.get("file")
    if not isinstance(files, list) or not files:
        raise InputError(
            "Supply a protobuf FileDescriptorSet represented as ProtoJSON."
        )
    methods = {}
    messages = {}
    enums = {}

    def definitions(prefix: str, records: Json, values: Json) -> None:
        for name, value in _named(values).items():
            enums[prefix + name] = set(_named(value.get("value")))
        for name, record in _named(records).items():
            messages[prefix + name] = record
            definitions(
                prefix + name + ".", record.get("nestedType"), record.get("enumType")
            )

    for file in files:
        if not isinstance(file, dict):
            raise InputError("Invalid file in FileDescriptorSet.")
        package = file.get("package", "")
        if not isinstance(package, str) or any(
            not _NAME.fullmatch(segment) for segment in package.split(".") if package
        ):
            raise InputError("Invalid protobuf package name.")
        prefix = package + "." if package else ""
        definitions(prefix, file.get("messageType"), file.get("enumType"))
        for name, service in _named(file.get("service")).items():
            for method, description in _named(service.get("method")).items():
                methods[f"{prefix}{name}.{method}"] = description
    if operation not in methods:
        raise InputError("The descriptor has no matching gRPC service method.")
    return methods[operation], messages, enums


def _integer(value: Json, lo: int, hi: int) -> bool:
    if type(value) is int:
        return lo <= value <= hi
    return (
        isinstance(value, str)
        and bool(re.fullmatch(r"-?[0-9]{1,20}", value))
        and lo <= int(value) <= hi
    )


def _proto_value(
    value: Json,
    field: JsonObject,
    messages: dict[str, JsonObject],
    enums: dict[str, set[str]],
    path: str,
) -> Problem | None:
    kind, name = field.get("type"), field.get("typeName")
    name = name.removeprefix(".") if isinstance(name, str) else ""
    if kind == "TYPE_MESSAGE":
        return _proto_message(value, name, messages, enums, path)
    valid: bool
    if kind in (
        "TYPE_INT32",
        "TYPE_SINT32",
        "TYPE_SFIXED32",
        "TYPE_INT64",
        "TYPE_SINT64",
        "TYPE_SFIXED64",
    ):
        bits = 64 if str(kind).endswith("64") else 32
        valid = _integer(value, -(2 ** (bits - 1)), 2 ** (bits - 1) - 1)
    elif kind in ("TYPE_UINT32", "TYPE_FIXED32", "TYPE_UINT64", "TYPE_FIXED64"):
        bits = 64 if str(kind).endswith("64") else 32
        valid = _integer(value, 0, 2**bits - 1)
    elif kind in ("TYPE_DOUBLE", "TYPE_FLOAT"):
        valid = type(value) in (int, float) or value in ("NaN", "Infinity", "-Infinity")
    elif kind == "TYPE_BOOL":
        valid = isinstance(value, bool)
    elif kind == "TYPE_STRING":
        valid = isinstance(value, str)
    elif kind == "TYPE_BYTES":
        try:
            valid = (
                isinstance(value, str)
                and base64.b64decode(
                    value + "=" * (-len(value) % 4), altchars=b"-_", validate=True
                )
                is not None
            )
        except (ValueError, binascii.Error):
            valid = False
    elif kind == "TYPE_ENUM" and name in enums:
        valid = (isinstance(value, str) and value in enums[name]) or (
            type(value) is int and _integer(value, -(2**31), 2**31 - 1)
        )
    else:
        return Problem(
            "INCONCLUSIVE",
            path,
            "This protobuf field type requires additional support.",
        )
    return (
        None
        if valid
        else Problem(
            "FAIL", path, "The field does not match its declared ProtoJSON type."
        )
    )


def _proto_message(
    value: Json,
    name: str,
    messages: dict[str, JsonObject],
    enums: dict[str, set[str]],
    path: str,
) -> Problem | None:
    descriptor = messages.get(name)
    options = descriptor.get("options") if descriptor else None
    if (
        descriptor is None
        or name.startswith("google.protobuf.")
        or isinstance(options, dict)
        and options.get("mapEntry")
    ):
        return Problem(
            "INCONCLUSIVE",
            path,
            "This protobuf message is unavailable or uses a specialized JSON encoding.",
        )
    if not isinstance(value, dict):
        return Problem(
            "FAIL", path, "Expected a JSON object for this protobuf message."
        )
    fields = _named(descriptor.get("field"))
    aliases = {}
    for key, field in fields.items():
        json_name = field.get("jsonName")
        lower_camel = re.sub(r"_([a-z0-9])", lambda match: match[1].upper(), key)
        aliases[json_name if isinstance(json_name, str) else lower_camel] = key
    seen = set()
    oneofs = set()
    for key in sorted(value):
        canonical = aliases.get(key, key)
        if canonical not in fields:
            return Problem("FAIL", path, "The message contains an undeclared field.")
        if canonical in seen:
            return Problem(
                "FAIL",
                path + "/" + canonical,
                "The message contains both spellings of a field.",
            )
        item = value[key]
        if item is None:
            continue
        seen.add(canonical)
        field = fields[canonical]
        group = field.get("oneofIndex")
        if type(group) is int:
            if group in oneofs:
                return Problem(
                    "FAIL", path, "More than one value is present for a protobuf oneof."
                )
            oneofs.add(group)
        field_path = f"{path}/{canonical}"
        if field.get("label") == "LABEL_REPEATED":
            if not isinstance(item, list):
                return Problem(
                    "FAIL", field_path, "Expected a JSON array for a repeated field."
                )
            for index, child in enumerate(item):
                if problem := _proto_value(
                    child, field, messages, enums, f"{field_path}/{index}"
                ):
                    return problem
        elif problem := _proto_value(item, field, messages, enums, field_path):
            return problem
    for key, field in fields.items():
        if field.get("label") == "LABEL_REQUIRED" and key not in seen:
            return Problem(
                "FAIL", f"{path}/{key}", "A required protobuf field is absent."
            )
    return None


def _grpc(
    schema: JsonObject, response: JsonObject, name: str
) -> tuple[Operation, tuple[Assertion, ...]]:
    if not _QUALIFIED.fullmatch(name):
        raise InputError(
            "Choose a gRPC method using its qualified service and method name."
        )
    method, messages, enums = _grpc_description(schema, name)
    if method.get("clientStreaming") or method.get("serverStreaming"):
        raise InputError("This offline check supports unary gRPC methods.")
    status = response.get("grpcStatus")
    status_problem = None
    if type(status) is not int or not 0 <= status <= 16:
        status_problem = Problem(
            "INCONCLUSIVE",
            "/grpcStatus",
            "The saved observation has no valid gRPC status.",
        )
    elif status != 0:
        status_problem = Problem(
            "FAIL", "/grpcStatus", f"The saved call ended with gRPC status {status}."
        )
    output = method.get("outputType")
    body: Problem | None = Problem(
        "INCONCLUSIVE", "/message", "The saved response has no unary message."
    )
    if "message" in response and isinstance(output, str):
        body = _proto_message(
            response["message"], output.removeprefix("."), messages, enums, "/message"
        )
    elif status_problem and status_problem.verdict == "FAIL":
        body = Problem(
            "SKIPPED", "/message", "The gRPC call failed before returning a message."
        )
    service, _, call = name.rpartition(".")
    return Operation("GRPC", f"/{service}/{call}", name), (
        _assertion("grpc.status", "gRPC status 0 (OK).", status_problem),
        _assertion(
            "grpc.response.type",
            "A unary ProtoJSON message matching the descriptor.",
            body,
        ),
    )


def check_protocol(
    protocol: str, schema_path: Path, response_path: Path, name: str, version: str
) -> tuple[str, int]:
    schema, digest = _read(schema_path, "protocol description")
    response, _ = _read(response_path, "saved protocol response")
    operation, checks = (_graphql if protocol == "graphql" else _grpc)(
        schema, response, name
    )
    totals = counts(checks)
    data = {
        "schema_version": "2",
        "engine_version": version,
        "contract_digest": f"sha256:{digest}",
        "run_id": str(uuid4()),
        "case": name,
        "operation": {
            "method": operation.method,
            "path_template": operation.path_template,
            "operation_id": operation.operation_id,
        },
        "source": {"kind": protocol + "_response"},
        "assertions": [item.to_report() for item in checks],
        "counts": totals,
    }
    return json.dumps(data, ensure_ascii=True, indent=2), 1 if totals[
        "FAIL"
    ] else 2 if totals["INCONCLUSIVE"] else 0
