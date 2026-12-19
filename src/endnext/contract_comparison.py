"""Compare declared operations and associate saved responses by contract digest."""

from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

from .contract import Contract
from .coverage import OperationCoverage
from .evidence import SCHEMA_RULE, InventoryOperation, Operation
from .inputs import MEDIA_TYPE, body_forbidden, decode_json, read_report
from .reporting import SavedReport, safe_terminal, summary_cell

type OperationKey = tuple[str, str]


@dataclass(frozen=True)
class ObservedResponse:
    status: int
    media_type: str | None
    body_check: str


@dataclass(frozen=True)
class DeclaredResponse:
    status: str
    observed: bool | None
    media_types: list[str]
    observed_media_types: list[str]


@dataclass(frozen=True)
class OperationEvidence:
    operation_id: str | None
    selected: bool | None
    executed: bool | None
    incomplete: bool | None
    observed_responses: list[ObservedResponse]
    declared_responses: list[DeclaredResponse]


@dataclass(frozen=True)
class OperationChange:
    method: str
    path_template: str
    change: str
    operation_id_changed: bool
    baseline: OperationEvidence | None
    current: OperationEvidence | None


@dataclass(frozen=True)
class ContractComparison:
    baseline_digest: str
    current_digest: str
    baseline_report: str
    current_report: str
    operations: list[OperationChange]

    def document(self) -> dict[str, object]:
        return {"schema_version": "1", "kind": "contract_comparison", **asdict(self)}


def _key(operation: Operation) -> OperationKey:
    return operation.method.upper(), operation.path_template


def _response_key(declared: dict[str, list[str]], status: int) -> str:
    for key in (str(status), f"{status // 100}XX", "default"):
        if key in declared:
            return key
    return ""


def _media_key(types: list[str], media: str | None) -> str:
    if media is not None:
        for key in (media, media.partition("/")[0] + "/*", "*/*"):
            if key in types:
                return key
    return ""


@dataclass
class RevisionEvidence:
    report_state: str
    scope: dict[OperationKey, OperationCoverage]
    observations: dict[OperationKey, list[ObservedResponse]]

    @classmethod
    def load(cls, digest: str, report_path: Path | None) -> "RevisionEvidence":
        if report_path is None:
            return cls("absent", {}, {})
        raw = decode_json(read_report(report_path, "report"), "report")
        report = SavedReport.from_document(raw)
        if raw.get("contract_digest") is None or raw.get("schema_version") == "1":
            return cls("unknown", {}, {})
        if raw["contract_digest"] != digest:
            return cls("digest_mismatch", {}, {})
        coverage = report.coverage.operations if report.coverage else ()
        scope = {
            _key(coverage_entry.operation): coverage_entry
            for coverage_entry in coverage
        }
        observations: dict[OperationKey, list[ObservedResponse]] = defaultdict(list)
        entries = raw.get("cases")
        if entries is None:
            entries = [raw]
        assert isinstance(entries, list)
        for case, entry in zip(report.cases, entries, strict=True):
            assert isinstance(entry, dict)
            observation = entry.get("observation")
            if not isinstance(observation, dict):
                continue
            status, media = observation.get("status"), observation.get("media_type")
            if type(status) is not int or not 100 <= status <= 599:
                continue
            media_type = (
                media.lower()
                if isinstance(media, str) and MEDIA_TYPE.fullmatch(media)
                else None
            )
            checks = [
                assertion
                for assertion in case.assertions
                if assertion.rule == SCHEMA_RULE
            ]
            if any(
                assertion.truncated or assertion.verdict in {"INCONCLUSIVE", "ERROR"}
                for assertion in checks
            ):
                check = "incomplete"
            elif any(assertion.verdict in {"PASS", "FAIL"} for assertion in checks):
                check = "executed"
            elif body_forbidden(case.operation.method, status):
                check = "not_applicable"
            else:
                check = "unknown"
            observations[_key(case.operation)].append(
                ObservedResponse(status, media_type, check)
            )
        return cls("matched", scope, observations)

    def operation(self, entry: InventoryOperation) -> OperationEvidence:
        key = _key(entry.operation)
        scope = self.scope.get(key)
        observations = self.observations.get(key, [])
        assigned: dict[str, list[ObservedResponse]] = defaultdict(list)
        declared = entry.response_media_types
        for observation in observations:
            assigned[_response_key(declared, observation.status)].append(observation)
        status_known = bool(observations) or scope is not None and not scope.selected
        responses = [
            DeclaredResponse(
                status,
                bool(assigned[status]) if status_known else None,
                sorted(types),
                sorted(
                    {
                        media_key
                        for observed in assigned[status]
                        if (media_key := _media_key(types, observed.media_type))
                    }
                ),
            )
            for status, types in declared.items()
        ]
        return OperationEvidence(
            entry.operation.operation_id,
            scope.selected if scope is not None else None,
            scope.executed if scope is not None else None,
            scope.incomplete if scope is not None else None,
            observations,
            responses,
        )


def compare_contracts(
    baseline: Path,
    current: Path,
    baseline_report: Path | None,
    current_report: Path | None,
) -> ContractComparison:
    old, new = Contract.load(baseline), Contract.load(current)
    baseline_digest, current_digest = f"sha256:{old.digest}", f"sha256:{new.digest}"
    before = RevisionEvidence.load(baseline_digest, baseline_report)
    after = RevisionEvidence.load(current_digest, current_report)
    old_operations = {
        _key(entry.operation): entry for entry in old.inventory().operations
    }
    new_operations = {
        _key(entry.operation): entry for entry in new.inventory().operations
    }
    operations = []
    for method, template in sorted(old_operations.keys() | new_operations.keys()):
        old_entry = old_operations.get((method, template))
        new_entry = new_operations.get((method, template))
        previous = before.operation(old_entry) if old_entry is not None else None
        actual = after.operation(new_entry) if new_entry is not None else None
        operations.append(
            OperationChange(
                method,
                template,
                "added"
                if previous is None
                else "removed"
                if actual is None
                else "common",
                previous is not None
                and actual is not None
                and previous.operation_id != actual.operation_id,
                previous,
                actual,
            )
        )
    return ContractComparison(
        baseline_digest,
        current_digest,
        before.report_state,
        after.report_state,
        operations,
    )


def describe_contract_comparison(result: ContractComparison, *, markdown: bool) -> str:
    heading = "Contract inventory and observed responses"
    lines = [
        f"### {heading}" if markdown else heading,
        "",
        "Contract inventory shows added and removed operations. Evidence records responses observed in the supplied reports.",
    ]
    counts = {
        change: sum(item.change == change for item in result.operations)
        for change in ("added", "removed", "common")
    }
    lines.extend(
        [
            "",
            " · ".join(f"{count} {change}" for change, count in counts.items()),
            f"Baseline evidence: {result.baseline_report.replace('_', ' ')}. Current evidence: {result.current_report.replace('_', ' ')}.",
            "",
        ]
    )
    format_value = summary_cell if markdown else safe_terminal
    for change in ("added", "removed", "common"):
        rows = [item for item in result.operations if item.change == change]
        if markdown and change == "common":
            rows = [
                item
                for item in rows
                if item.operation_id_changed
                or item.current is not None
                and any(
                    response.observed is False
                    for response in item.current.declared_responses
                )
            ]
        for item in rows[:10] if markdown else rows:
            name = format_value(f"{item.method} {item.path_template}")
            text = f"- {change.capitalize()} {name}"
            if item.operation_id_changed:
                text += " (operationId changed)"
            if item.current is not None:
                current = item.current
                statuses = sorted(
                    {
                        str(observation.status)
                        for observation in current.observed_responses
                    }
                )
                missing = [
                    response.status
                    for response in current.declared_responses
                    if response.observed is False
                ]
                text += ", observed " + (
                    format_value(", ".join(statuses))
                    if statuses
                    else "responses unknown"
                    if all(
                        response.observed is None
                        for response in current.declared_responses
                    )
                    else "none"
                )
                if missing:
                    text += ", declared without observation " + format_value(
                        ", ".join(missing)
                    )
            lines.append(text)
        if markdown and len(rows) > 10:
            lines.append(
                f"- {len(rows) - 10} more in the contract comparison artifact."
            )
    return "\n".join(lines)
