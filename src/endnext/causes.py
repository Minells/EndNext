"""Group repeated findings that share one cause, such as a field format."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .reporting import SavedReport

EXAMPLE_LIMIT = 3
_GROUPED = {"FAIL", "WARN"}


@dataclass(frozen=True)
class Cause:
    """Findings with the same rule and reason across a report."""

    rule: str
    verdict: str
    reason: str
    occurrences: int
    fields: tuple[str, ...]
    cases: tuple[str, ...]
    operations: tuple[str, ...]
    examples: tuple[str, ...]


def _field_name(field: str | None) -> str:
    # The last named segment identifies the field; array indexes vary per item.
    if not field:
        return ""
    for segment in reversed(field.split("/")[1:]):
        if not segment.isdigit():
            return segment
    return ""


def group_causes(report: "SavedReport") -> tuple[Cause, ...]:
    groups: dict[tuple[str, str, str], list[tuple[str, str, str]]] = {}
    for case in report.cases:
        operation = f"{case.operation.method} {case.operation.path_template}"
        for assertion in case.assertions:
            if assertion.verdict not in _GROUPED:
                continue
            key = (assertion.rule, assertion.verdict, assertion.reason)
            groups.setdefault(key, []).append(
                (case.name, operation, assertion.field or "")
            )
    causes = [
        Cause(
            rule,
            verdict,
            reason,
            len(entries),
            tuple(
                sorted(
                    {name for _, _, field in entries if (name := _field_name(field))}
                )
            ),
            tuple(dict.fromkeys(case for case, _, _ in entries)),
            tuple(dict.fromkeys(operation for _, operation, _ in entries)),
            tuple(dict.fromkeys(field for _, _, field in entries if field))[
                :EXAMPLE_LIMIT
            ],
        )
        for (rule, verdict, reason), entries in groups.items()
    ]
    return tuple(
        sorted(
            causes,
            key=lambda cause: (
                cause.verdict != "FAIL",
                -cause.occurrences,
                cause.rule,
                cause.reason,
            ),
        )
    )


def worth_grouping(causes: tuple[Cause, ...]) -> bool:
    """Show causes only when they shorten the list of findings."""
    return any(cause.occurrences > 1 for cause in causes)


def field_list(cause: Cause, limit: int = 6) -> str:
    shown = ", ".join(cause.fields[:limit])
    hidden = len(cause.fields) - limit
    return shown + (f" (+{hidden})" if hidden > 0 else "")


def describe(cause: Cause) -> str:
    cases = len(cause.cases)
    operations = len(cause.operations)
    scope = (
        f"{cases} case{'s' * (cases != 1)}, "
        f"{operations} operation{'s' * (operations != 1)}"
    )
    fields = f" · fields {field_list(cause)}" if cause.fields else ""
    examples = f" · e.g. {', '.join(cause.examples)}" if cause.examples else ""
    return (
        f"{cause.occurrences}× {cause.verdict} {cause.rule} · {cause.reason}"
        f"{fields} · {scope}{examples}"
    )
