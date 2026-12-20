"""Render saved EndNext evidence with bounded, escaped presentation."""

import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from .causes import describe, field_list, group_causes, worth_grouping
from .coverage import Coverage
from .evidence import SCHEMA_RULE, VERDICTS, Assertion, Operation, Verdict, counts
from .inputs import (
    MAX_REPORT_NODES,
    InputError,
    Json,
    JsonObject,
    decode_json,
    read_report,
    walk,
)


@dataclass(frozen=True)
class ReportCase:
    name: str
    operation: Operation
    source: str
    assertions: tuple[Assertion, ...]
    fixture: str | None = None
    auth_profile: str | None = None


@dataclass(frozen=True)
class SavedReport:
    cases: tuple[ReportCase, ...]
    counts: dict[str, int]
    requests_sent: int | None
    coverage: Coverage | None = None

    @classmethod
    def load(cls, path: Path, *, identify_artifact: bool = False) -> "SavedReport":
        document = decode_json(read_report(path, "report"), "report")
        if identify_artifact:
            kind = document.get("kind")
            if kind == "baseline_diff":
                raise InputError(
                    "This is a diff artifact. Supply a saved evidence report."
                )
            if kind == "scan_resilience_correlation":
                raise InputError(
                    "This is a correlation artifact. Supply a saved evidence report."
                )
        return cls.from_document(document)

    @classmethod
    def from_document(cls, obj: JsonObject) -> "SavedReport":
        for _ in walk(obj, "report", MAX_REPORT_NODES):
            pass
        version = obj.get("schema_version")
        if version not in ("1", "2", "3"):
            raise InputError("Unsupported EndNext report schema version.")
        cases = obj.get("cases")
        entries: tuple[ReportCase, ...]
        if cases is None:
            entries = (_case(obj, version),)
        elif isinstance(cases, list):
            entries = tuple(_case(_object(case), version) for case in cases)
        else:
            raise InputError("The report contains invalid cases.")
        actual = counts(assertion for case in entries for assertion in case.assertions)
        if version in ("2", "3"):
            declared = obj.get("counts")
            if (
                not isinstance(declared, dict)
                or declared != actual
                or any(type(value) is not int for value in declared.values())
            ):
                raise InputError("The saved report counts do not match its assertions.")
        sent = obj.get("requests_sent")
        if sent is not None and (type(sent) is not int or sent < 0):
            raise InputError("The report contains an invalid request count.")
        coverage = (
            Coverage.from_document(obj["coverage"]) if "coverage" in obj else None
        )
        return cls(entries, actual, sent, coverage)


def _object(value: Json) -> JsonObject:
    if not isinstance(value, dict):
        raise InputError("The report contains an invalid record.")
    return value


def _text(value: Json) -> str:
    if not isinstance(value, str):
        raise InputError("The report contains invalid text metadata.")
    return value


def _assertion(obj: JsonObject, version: Json) -> Assertion:
    verdict = obj.get("verdict")
    if verdict not in VERDICTS:
        raise InputError("The report contains an unknown verdict.")
    field = obj.get("field")
    observed_type = obj.get("observed_type")
    provenance = obj.get("provenance")
    rule = _text(obj.get("rule"))
    constraint = obj.get("constraint") if version == "3" else None
    truncated = obj.get("truncated", False) if version == "3" else False
    if (
        type(truncated) is not bool
        or (
            constraint is not None
            and (
                rule != SCHEMA_RULE
                or verdict != "FAIL"
                or not isinstance(field, str)
                or not isinstance(constraint, str)
                or not re.fullmatch(r"[a-f0-9]{64}", constraint)
            )
        )
        or (truncated and constraint is None)
    ):
        raise InputError("The report contains invalid schema finding metadata.")
    return Assertion(
        rule,
        verdict,
        _text(obj.get("expectation")),
        _text(obj.get("reason")),
        _text(field) if field is not None else None,
        observed_type if isinstance(observed_type, str) else None,
        constraint,
        truncated,
        provenance if isinstance(provenance, str) else None,
    )


def _case(obj: JsonObject, version: Json) -> ReportCase:
    operation = _object(obj.get("operation"))
    raw_source = obj.get("source")
    fixture = None
    if isinstance(raw_source, dict):
        source = _text(raw_source.get("kind"))
        if raw_source.get("fixture") is not None:
            fixture = _text(raw_source.get("fixture"))
    else:
        source = _text(raw_source)
    identifier = operation.get("operation_id")
    profile = obj.get("auth_profile")
    raw_assertions = obj.get("assertions")
    if isinstance(raw_assertions, list):
        assertions = tuple(
            _assertion(_object(item), version) for item in raw_assertions
        )
    elif version == "1" and "verdict" in obj:
        assertions = (_assertion(obj, version),)
    elif version == "1" and isinstance(obj.get("assertion"), dict):
        assertions = (_assertion(_object(obj.get("assertion")), version),)
    elif version == "1" and obj.get("state") in VERDICTS:
        assertions = (
            Assertion(
                "case.outcome",
                cast(Verdict, obj.get("state")),
                "",
                _text(obj.get("reason")),
            ),
        )
    else:
        raise InputError("The report contains invalid assertions.")
    return ReportCase(
        _text(obj.get("case")),
        Operation(
            _text(operation.get("method")),
            _text(operation.get("path_template")),
            _text(identifier) if identifier is not None else None,
        ),
        source,
        assertions,
        fixture,
        _text(profile) if profile is not None else None,
    )


def safe_terminal(value: str) -> str:
    return "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
        for char in value
    )


_MARKDOWN = re.compile(r"([\\`*_{}\[\]()#+\-!|~])")


def _cell(value: str) -> str:
    return _MARKDOWN.sub(r"\\\1", html.escape(safe_terminal(value)))


def summary_cell(value: str) -> str:
    shortened = value if len(value) <= 120 else value[:119] + "…"
    return _cell(shortened).replace("@", "&#64;")


def render(saved: SavedReport, *, markdown: bool) -> str:
    summary = format_counts(saved.counts)
    if saved.requests_sent is not None:
        summary += f" · {saved.requests_sent} requests sent"
    lines = [summary]
    if any(
        assertion.truncated for case in saved.cases for assertion in case.assertions
    ):
        lines.append("Schema findings were truncated. Additional problems may remain.")
    if saved.coverage is not None:
        lines.extend(("", saved.coverage.summary()))
    lines.extend(_causes(saved, markdown=markdown))
    lines.append("")
    if markdown:
        lines.extend(
            (
                "| Case | Operation | Source | Verdict | Rule | Location | Reason |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            )
        )
    for case in saved.cases:
        operation = f"{case.operation.method} {case.operation.path_template}"
        if case.operation.operation_id:
            operation += f" ({case.operation.operation_id})"
        source = (
            f"{case.source} ({case.fixture})"
            if case.fixture is not None
            else case.source
        )
        if case.auth_profile is not None:
            source += f" ({case.auth_profile})"
        for assertion in case.assertions:
            values = (
                case.name,
                operation,
                f"{source} · {assertion.provenance}"
                if assertion.provenance
                else source,
                assertion.verdict,
                assertion.rule,
                assertion.field or "",
                assertion.reason,
            )
            if markdown:
                lines.append("| " + " | ".join(map(_cell, values)) + " |")
            else:
                lines.append(" · ".join(map(safe_terminal, values)))
    return "\n".join(lines).rstrip()


def _causes(saved: SavedReport, *, markdown: bool) -> list[str]:
    causes = group_causes(saved)
    if not worth_grouping(causes):
        return []
    findings = sum(cause.occurrences for cause in causes)
    heading = f"{findings} findings share {len(causes)} causes."
    if not markdown:
        return [
            "",
            heading,
            *(f"  {safe_terminal(describe(cause))}" for cause in causes),
        ]
    lines = [
        "",
        heading,
        "",
        "| Findings | Verdict | Rule | Reason | Fields | Cases | Operations | Examples |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for cause in causes:
        values = (
            str(cause.occurrences),
            cause.verdict,
            cause.rule,
            cause.reason,
            field_list(cause),
            str(len(cause.cases)),
            str(len(cause.operations)),
            ", ".join(cause.examples),
        )
        lines.append("| " + " | ".join(map(_cell, values)) + " |")
    return lines


def format_counts(totals: dict[str, int]) -> str:
    return " · ".join(f"{verdict} {totals[verdict]}" for verdict in VERDICTS)
