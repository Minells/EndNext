"""Summarize saved evidence without changing the engine's verdicts or comparisons."""

from dataclasses import dataclass

from .dashboard import Dashboard, Evidence
from .reporting import SavedReport

_PRIORITY = ("FAIL", "ERROR", "INCONCLUSIVE", "WARN", "SKIPPED", "PASS")
_TYPES = {
    "integer": "a whole number",
    "number": "a number",
    "string": "text",
    "boolean": "a boolean",
    "array": "an array",
    "object": "an object",
    "null": "null",
}


@dataclass(frozen=True)
class Answer:
    title: str
    context: str
    scope: str
    limits: str
    next_step: str
    case: str | None
    outcome: str


def _count(number: int, singular: str) -> str:
    return f"{number} {singular}{'' if number == 1 else 's'}"


def _scope(report: SavedReport) -> str:
    if coverage := report.coverage:
        executed = sum(item.executed for item in coverage.operations)
        return f"Checks ran on {executed} of {_count(len(coverage.operations), 'contract operation')}."
    operations = {
        (case.operation.method, case.operation.path_template)
        for case in report.cases
        if any(a.verdict in {"PASS", "FAIL", "WARN"} for a in case.assertions)
    }
    return f"Checks ran on {_count(len(operations), 'recorded operation')}. Contract coverage is unavailable."


def _headline(lead: Evidence, change: str) -> tuple[str, str]:
    a = lead.assertion
    if a.verdict == "FAIL":
        prefix = {
            "new_failure": "New failure",
            "existing_failure": "Existing failure",
            "first_observation": "First observed failure",
        }.get(change, "Failed check")
        if (
            a.rule == "response.body.schema"
            and a.field
            and a.observed_type in _TYPES
            and a.expectation in _TYPES
        ):
            return (
                f"{prefix}: {a.field} contains {_TYPES[a.observed_type]}, expected {_TYPES[a.expectation]}",
                "Repeat this check after correcting the response or its contract.",
            )
        return (
            f"{prefix} on {lead.case.operation.method} {lead.case.operation.path_template}",
            a.reason or a.expectation,
        )
    if a.verdict in {"ERROR", "INCONCLUSIVE", "SKIPPED"}:
        return (
            "Some checks still need evidence",
            a.reason or "Review the incomplete check and its inputs.",
        )
    if a.verdict == "WARN":
        return (
            "A check needs attention",
            a.reason or "Review the warning and its evidence.",
        )
    return "The recorded checks passed", "Keep this result for your next comparison."


def summarize(model: Dashboard) -> Answer:
    report = model.current
    comparison = model.comparison
    lead = min(
        model.results, key=lambda e: _PRIORITY.index(e.assertion.verdict), default=None
    )
    change = ""
    if comparison:
        # The comparison orders blocking failures ahead of waived or persistent findings.
        failure = next(
            (
                e
                for e in comparison.changes
                if e.current and e.current.assertion.verdict == "FAIL"
            ),
            None,
        )
        if failure and failure.current:
            lead = failure.current
            change = failure.change.kind
            if change == "new_failure" and (
                failure.change.baseline is None
                or failure.change.baseline.verdict not in {"PASS", "WARN", "FAIL"}
            ):
                change = "first_observation"

    title, next_step = (
        _headline(lead, change)
        if lead
        else (
            "No checks were recorded",
            "Provide a captured response or run a ready case.",
        )
    )
    context = ""
    if lead:
        source = {
            "imported_fixture": "saved response",
            "live_http": "live response",
        }.get(lead.case.source, lead.case.source.replace("_", " "))
        context = f"{lead.case.operation.method} {lead.case.operation.path_template} · {source}"

    limits = []
    for key, label in (
        ("FAIL", "Failed checks"),
        ("WARN", "Warnings"),
        ("SKIPPED", "Skipped checks"),
        ("INCONCLUSIVE", "Inconclusive checks"),
        ("ERROR", "Check errors"),
    ):
        if report.counts[key]:
            limits.append(f"{label}: {report.counts[key]}.")
    if lead and lead.assertion.verdict in {"FAIL", "WARN"}:
        if lead.assertion.constraint is not None:
            additional = (
                sum(
                    assertion.constraint is not None
                    for assertion in lead.case.assertions
                )
                - 1
            )
            if additional:
                limits.append(
                    f"{_count(additional, 'other schema problem')} in this response."
                )
        gap = next(
            (
                e
                for e in model.results
                if e.assertion.verdict in {"ERROR", "INCONCLUSIVE", "SKIPPED"}
                and e.assertion.reason
            ),
            None,
        )
        if gap:
            limits.append(
                f"{gap.case.operation.method} {gap.case.operation.path_template}: {gap.assertion.reason}"
            )
    if any(entry.assertion.truncated for entry in model.results):
        limits.append("Schema findings were truncated. Additional problems may remain.")
    if report.coverage and report.coverage.incomplete:
        limits.append(
            f"Operations with incomplete verification: {report.coverage.incomplete}."
        )
    if comparison:
        diff = comparison.diff
        if not diff.compared_checks:
            limits.append("No checks have executed results in both reports.")
            next_step = (
                "Choose a reference with matching checks or repeat the same cases."
            )
        if resolved := diff.counts["resolved_failure"]:
            limits.append(f"Previously failing checks now passing: {resolved}.")
            if lead and lead.assertion.verdict == "PASS":
                title = "Previously failing checks now pass"
        if diff.counts["unverified"]:
            limits.append(
                f"Unverified in this comparison: {diff.counts['unverified']}."
            )
        if diff.incomplete_verification and lead and lead.assertion.verdict == "PASS":
            title = "Recorded checks passed with gaps in the comparison"
    return Answer(
        title,
        context,
        _scope(report),
        " ".join(limits),
        next_step,
        lead.case.name if lead else None,
        lead.assertion.verdict if lead else "INCONCLUSIVE",
    )
