"""Associate saved OTLP span IDs and exported resource names with a run."""

import re
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

from .inputs import (
    InputError,
    Json,
    JsonObject,
    decode_json,
    read_file,
    read_report,
    walk,
)
from .reporting import SavedReport

_RESOURCE = {
    "Service": ("k8s.namespace.name", "k8s.service.name"),
    "HTTPRoute": ("gateway.namespace.name", "gateway.route.name"),
}
_KEYS = {"endnext.run.id", *(key for pair in _RESOURCE.values() for key in pair)}
_RESOURCE_NAME = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")


def _records(value: Json) -> Iterator[JsonObject]:
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                yield item


def _attributes(record: JsonObject) -> dict[str, str]:
    metadata = {}
    for attribute in _records(record.get("attributes")):
        key, value = attribute.get("key"), attribute.get("value")
        if isinstance(key, str) and key in _KEYS and isinstance(value, dict):
            text = value.get("stringValue")
            if isinstance(text, str) and len(text) <= 253:
                if key in metadata:
                    raise InputError(
                        "A span or resource repeats an association attribute."
                    )
                metadata[key] = text
    return metadata


def _resource(path: Path) -> tuple[str, str, str]:
    raw = decode_json(read_file(path, "resource metadata"), "resource metadata")
    kind, meta = raw.get("kind"), raw.get("metadata")
    if not isinstance(kind, str) or kind not in _RESOURCE or not isinstance(meta, dict):
        raise InputError(
            "Supply exported JSON metadata for a Kubernetes Service or Gateway HTTPRoute."
        )
    namespace, name = meta.get("namespace", "default"), meta.get("name")
    if (
        not isinstance(namespace, str)
        or not isinstance(name, str)
        or not _RESOURCE_NAME.fullmatch(namespace)
        or not _RESOURCE_NAME.fullmatch(name)
    ):
        raise InputError("The resource export requires a valid name and namespace.")
    return kind, namespace, name


def link_telemetry(
    report_path: Path, trace_path: Path, resource_paths: list[Path]
) -> JsonObject:
    report = decode_json(read_report(report_path, "report"), "report")
    SavedReport.from_document(report)
    raw_id = report.get("run_id")
    try:
        run = str(UUID(raw_id)) if isinstance(raw_id, str) else ""
    except ValueError:
        run = ""
    if not run:
        raise InputError("Choose a saved evidence report with a valid run ID.")
    trace = decode_json(read_file(trace_path, "OTLP trace"), "OTLP trace")
    for _ in walk(trace, "OTLP trace"):
        pass
    resources = [_resource(path) for path in resource_paths]
    groups = trace.get("resourceSpans")
    if not isinstance(groups, list):
        raise InputError("The OTLP JSON requires a resourceSpans array.")
    matches: list[Json] = []
    for group in _records(groups):
        resource = group.get("resource")
        common = _attributes(resource) if isinstance(resource, dict) else {}
        for scope in _records(group.get("scopeSpans")):
            for span in _records(scope.get("spans")):
                attrs = common | _attributes(span)
                if attrs.get("endnext.run.id") != run:
                    continue
                trace_id, span_id = span.get("traceId"), span.get("spanId")
                if (
                    not isinstance(trace_id, str)
                    or not isinstance(span_id, str)
                    or not re.fullmatch(r"[a-fA-F0-9]{32}", trace_id)
                    or not re.fullmatch(r"[a-fA-F0-9]{16}", span_id)
                    or not int(trace_id, 16)
                    or not int(span_id, 16)
                ):
                    raise InputError(
                        "The linked OTLP span requires valid hexadecimal traceId and spanId values."
                    )
                links: list[Json] = []
                for kind, namespace, name in resources:
                    ns_key, name_key = _RESOURCE[kind]
                    if attrs.get(ns_key) == namespace and attrs.get(name_key) == name:
                        links.append(
                            {"kind": kind, "namespace": namespace, "name": name}
                        )
                matches.append(
                    {
                        "traceId": trace_id.lower(),
                        "spanId": span_id.lower(),
                        "resources": links,
                    }
                )
    return {
        "schema_version": "1",
        "kind": "telemetry_link",
        "run_id": run,
        "correlated": bool(matches),
        "matches": matches,
    }
