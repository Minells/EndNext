"""Build a dashboard view from saved evidence and publish it as one local file."""

from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from os import link
from pathlib import Path
from tempfile import NamedTemporaryFile

from .baseline import BaselineDiff, Change, CheckKey, compare
from .evidence import Assertion
from .exceptions import load_exceptions
from .inputs import InputError
from .reporting import ReportCase, SavedReport


@dataclass(frozen=True)
class Evidence:
    case: ReportCase
    assertion: Assertion

    @property
    def key(self) -> CheckKey:
        return CheckKey.for_case(self.case, self.assertion.rule)

    @property
    def fingerprint(self) -> str:
        return self.key.fingerprint(self.assertion.field, self.assertion.constraint)


@dataclass(frozen=True)
class Dashboard:
    current_name: str
    current: SavedReport
    results: tuple[Evidence, ...]
    comparison: "Comparison | None"


@dataclass(frozen=True)
class Comparison:
    baseline_name: str
    baseline: SavedReport
    diff: BaselineDiff
    changes: tuple["ChangeEvidence", ...]


@dataclass(frozen=True)
class ChangeEvidence:
    change: Change
    baseline: Evidence | None
    current: Evidence | None

    @property
    def primary(self) -> Evidence:
        if self.current is not None:
            return self.current
        assert self.baseline is not None
        return self.baseline


def _evidence(report: SavedReport) -> Iterator[Evidence]:
    for case in report.cases:
        for assertion in case.assertions:
            yield Evidence(case, assertion)


def load_dashboard(
    current: Path, baseline: Path | None, policy: Path | None
) -> Dashboard:
    if baseline is None and policy is not None:
        raise InputError("--exceptions requires --baseline for a dashboard.")
    report = SavedReport.load(current, identify_artifact=True)
    results = tuple(_evidence(report))
    comparison = None
    if baseline is not None:
        saved = SavedReport.load(baseline, identify_artifact=True)
        exceptions = (
            load_exceptions(policy, today=datetime.now(UTC).date())
            if policy is not None
            else None
        )
        delta = compare(saved, report, exceptions=exceptions)
        before = {entry.fingerprint: entry for entry in _evidence(saved)}
        after = {entry.fingerprint: entry for entry in results}
        changes = tuple(
            ChangeEvidence(
                change,
                before.get(change.baseline.fingerprint) if change.baseline else None,
                after.get(change.current.fingerprint) if change.current else None,
            )
            for change in sorted(delta.changes, key=lambda change: not change.blocks)
        )
        comparison = Comparison(baseline.name, saved, delta, changes)
    return Dashboard(current.name, report, results, comparison)


def publish_dashboard(destination: Path, document: str) -> None:
    """Publish the completed report atomically without replacing any directory entry."""
    pending = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=destination.parent,
            delete=False,
        ) as stream:
            pending = Path(stream.name)
            stream.write(document)
        link(pending, destination)
    except FileExistsError:
        raise InputError(
            "The dashboard output already exists. Choose a new path."
        ) from None
    except OSError:
        raise InputError(
            "Could not write the dashboard. Choose a writable output directory."
        ) from None
    finally:
        if pending is not None:
            with suppress(OSError):
                pending.unlink()
