"""Export EndNext findings for consumers of SARIF 2.1.0."""

import json

from .baseline import Change
from .dashboard import Dashboard, Evidence
from .inputs import JsonObject
from .reporting import safe_terminal
from .source_locations import SourceLocations

SCHEMA = (
    "https://docs.oasis-open.org/sarif/sarif/v2.1.0/os/schemas/sarif-schema-2.1.0.json"
)


def _result(
    evidence: Evidence,
    change: Change | None,
    *,
    historical: bool = False,
    locations: SourceLocations | None = None,
) -> JsonObject:
    assertion, key = evidence.assertion, evidence.key
    level = {"FAIL": "error", "WARN": "warning", "ERROR": "warning"}.get(
        assertion.verdict, "note"
    )
    properties: JsonObject = {
        "case": key.case,
        "source": key.source,
        "method": key.method,
        "pathTemplate": key.path_template,
        "verdict": assertion.verdict,
    }
    message = safe_terminal(assertion.reason or assertion.expectation or assertion.rule)
    if historical:
        level = "note"
        message = (
            "The current check no longer produced this finding."
            if change and change.kind in {"resolved_failure", "resolved_warning"}
            else "The current run did not verify this previous finding."
        )
        properties["evidence"] = "baseline"
    if assertion.field is not None:
        properties["field"] = assertion.field
    if assertion.truncated:
        properties["schemaFindingsTruncated"] = True
    if assertion.provenance:
        properties["ruleProvenance"] = assertion.provenance
    result: JsonObject = {
        "ruleId": key.rule,
        "level": level,
        "message": {"text": message},
        "fingerprints": {"endnext/v1": evidence.fingerprint},
        "properties": properties,
    }
    if locations is not None:
        line = (
            None
            if historical
            else locations.operation_line(key.method, key.path_template)
        )
        if line is None:
            properties["sourceLocation"] = (
                "baseline_revision"
                if historical
                else locations.reason or "operation_position_unknown"
            )
        else:
            result["locations"] = [
                {
                    "physicalLocation": {
                        "artifactLocation": {"uri": locations.uri},
                        "region": {"startLine": line},
                    }
                }
            ]
    if change is not None:
        properties["comparison"] = change.kind
        properties["blocks"] = change.blocks
        if change.kind in {"new_failure", "new_warning"}:
            result["baselineState"] = "new"
        elif change.kind in {"existing_failure", "existing_warning"}:
            result["baselineState"] = "unchanged"
        elif change.kind in {"resolved_failure", "resolved_warning"}:
            result["baselineState"] = "absent"
        if change.exception is not None:
            exception = change.exception
            properties["exception"] = {
                "status": exception.status,
                "expiresOn": exception.expires_on,
            }
            if exception.status == "active":
                result["suppressions"] = [
                    {
                        "kind": "external",
                        "status": "accepted",
                        "justification": safe_terminal(exception.reason),
                    }
                ]
    return result


def render_sarif(
    model: Dashboard, engine_version: str, locations: SourceLocations | None = None
) -> str:
    changes = model.comparison.changes if model.comparison else ()
    current = {
        item.current.fingerprint: item.change
        for item in changes
        if item.current is not None
    }
    results = [
        _result(entry, current.get(entry.fingerprint), locations=locations)
        for entry in model.results
        if entry.assertion.verdict != "PASS"
    ]
    for item in changes:
        if item.baseline is not None and (
            item.change.kind in {"resolved_failure", "resolved_warning"}
            or item.current is None
        ):
            results.append(
                _result(
                    item.baseline, item.change, historical=True, locations=locations
                )
            )
    rules = sorted({str(result["ruleId"]) for result in results})
    properties: JsonObject = {"counts": dict(model.current.counts)}
    if model.comparison:
        diff = model.comparison.diff
        properties["comparedChecks"] = diff.compared_checks
        properties["incompleteVerification"] = diff.incomplete_verification
        properties["blockingRegressions"] = diff.blocking_regressions
    return json.dumps(
        {
            "$schema": SCHEMA,
            "version": "2.1.0",
            "runs": [
                {
                    "tool": {
                        "driver": {
                            "name": "EndNext",
                            "version": engine_version,
                            "rules": [{"id": rule} for rule in rules],
                        }
                    },
                    "properties": properties,
                    "results": results,
                }
            ],
        },
        ensure_ascii=True,
        indent=2,
    )
