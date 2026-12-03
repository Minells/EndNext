"""Build copyable evidence from typed report metadata and known control outcomes."""

import re

from endnext.answer import Answer
from endnext.dashboard import Dashboard, Evidence
from endnext.inputs import MEDIA_TYPE, JsonObject, acquisition_time

_METHODS = {
    "GET",
    "POST",
    "PUT",
    "PATCH",
    "DELETE",
    "HEAD",
    "OPTIONS",
    "TRACE",
    "CONNECT",
}
_TYPES = {"integer", "number", "string", "boolean", "array", "object", "null"}
_OUTCOMES = {
    "FAIL": "A check failed",
    "WARN": "A check needs attention",
    "INCONCLUSIVE": "Some checks still need evidence",
    "SKIPPED": "Some checks were skipped",
    "ERROR": "A check could not be completed",
    "PASS": "The recorded checks passed",
}
_EXPECTED = {
    "response.status.documented": "An HTTP status documented for this operation",
    "response.status.expected": "The expected HTTP status",
    "response.media_type.documented": "A documented response media type",
    "response.body.schema": "A response body matching the documented schema",
    "security.anonymous_access": "The declared access for an anonymous client",
    "security.authenticated_access": "The declared access for an authenticated client",
    "security.cache_directive": "The declared cache directive",
    "fixture.acquire": "A saved response for this operation",
    "http.acquire": "An HTTP response within the authorized limits",
}
_LOCATION = re.compile(r"/[A-Za-z0-9_./~{}\[\]-]{0,255}")
_CREDENTIAL_ROUTE = re.compile(
    r"/(?:authorization|password|token|secret|api[-_]?key)/[^{/]", re.I
)


def _facts(evidence: Evidence, observation: JsonObject) -> list[str]:
    operation = evidence.case.operation
    path = operation.path_template
    assertion = evidence.assertion
    method = operation.method.upper()
    lines = []
    if (
        method in _METHODS
        and _LOCATION.fullmatch(path)
        and not _CREDENTIAL_ROUTE.search(path)
    ):
        lines.append(f"Operation: {method} {path}")
    if assertion.field and _LOCATION.fullmatch(assertion.field):
        lines.append(f"Field: {assertion.field}")
    expected = _EXPECTED.get(assertion.rule)
    if (
        (
            assertion.rule == "response.body.schema"
            and set(assertion.expectation.split(" or ")) <= _TYPES
        )
        or (
            assertion.rule == "response.status.expected"
            and re.fullmatch(r"HTTP [1-5]\d\d\.", assertion.expectation)
        )
        or (
            assertion.rule
            in {"security.anonymous_access", "security.authenticated_access"}
            and re.fullmatch(
                r"(?:Anonymous|Authenticated) access (?:allowed|denied)\.",
                assertion.expectation,
            )
        )
        or (
            assertion.rule == "security.cache_directive"
            and re.fullmatch(
                r"Cache-Control includes (?:no-cache|no-store|private|public|must-revalidate|immutable)\.",
                assertion.expectation,
            )
        )
    ):
        expected = assertion.expectation
    if expected:
        lines.append(f"Expected: {expected}")
    status = observation.get("status")
    media = observation.get("media_type")
    observed = []
    if type(status) is int and 100 <= status <= 599:
        observed.append(f"HTTP {status}")
    if (
        assertion.rule == "response.media_type.documented"
        and isinstance(media, str)
        and MEDIA_TYPE.fullmatch(media)
    ):
        observed.append(media)
    if assertion.observed_type in _TYPES:
        observed.append(f"JSON {assertion.observed_type}")
    elif assertion.rule == "response.body.schema" and assertion.verdict == "FAIL":
        observed.append("The response did not satisfy the schema")
    if not observed or assertion.verdict in {"SKIPPED", "INCONCLUSIVE", "ERROR"}:
        observed.append(_OUTCOMES[assertion.verdict])
    lines.append("Observed: " + ", ".join(observed))
    source = {"live_http": "live response", "imported_fixture": "saved response"}.get(
        evidence.case.source
    )
    lines.append(f"Source: {source or 'unavailable'}")
    return lines


def summary(model: Dashboard, answer: Answer, raw: JsonObject) -> dict[str, object]:
    results = model.results
    lead = next(
        (
            e
            for e in results
            if e.case.name == answer.case and e.assertion.verdict == answer.outcome
        ),
        None,
    )
    lines = [_OUTCOMES[answer.outcome] if lead else "No checks were recorded"]
    observed: JsonObject = {}
    if lead:
        entries = raw.get("cases", [raw])
        if isinstance(entries, list):
            entry = next(
                (
                    item
                    for item in entries
                    if isinstance(item, dict) and item.get("case") == lead.case.name
                ),
                None,
            )
            if isinstance(entry, dict):
                observation = entry.get("observation")
                observed = observation if isinstance(observation, dict) else entry
        lines.extend(_facts(lead, observed))
    lines.append(answer.scope)
    lines.extend(
        f"{label}: {number}."
        for label, number in (
            ("Failed checks", model.current.counts["FAIL"]),
            ("Warnings", model.current.counts["WARN"]),
            ("Skipped checks", model.current.counts["SKIPPED"]),
            ("Inconclusive checks", model.current.counts["INCONCLUSIVE"]),
            ("Check errors", model.current.counts["ERROR"]),
        )
        if number
    )
    if model.comparison:
        diff = model.comparison.diff
        lines.append(
            f"Comparison: {diff.compared_checks} comparable checks, {diff.counts['unverified']} unverified."
        )
    if any(entry.assertion.truncated for entry in results):
        lines.append("Schema findings were truncated. Additional problems may remain.")
    return {
        "lines": lines,
        "acquired_at": acquisition_time(observed.get("acquired_at")),
    }
