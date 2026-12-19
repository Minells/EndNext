"""Version 1 of the offline fixture verification API."""

import json
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

from .contract import Contract
from .entry import CONTRACT_TIMEOUT
from .evidence import Assertion, Operation, Verdict, primary, report
from .inputs import Fixture, InputError
from .rules import verify

__all__ = [
    "Assertion",
    "CheckResult",
    "ExecutionError",
    "FixtureChecker",
    "IsolatedFixtureChecker",
    "InputError",
    "Operation",
    "Verdict",
]


class ExecutionError(Exception):
    """An unexpected failure with a message safe to log."""


@contextmanager
def _safe_errors() -> Iterator[None]:
    try:
        yield
    except InputError:
        raise
    except Exception:
        raise ExecutionError(
            "EndNext could not complete fixture verification."
        ) from None


@dataclass(frozen=True)
class CheckResult:
    operation: Operation
    assertions: tuple[Assertion, ...]
    case: str
    fixture: str
    status: int
    media_type: str | None
    contract_digest: str
    acquired_at: str | None = None

    @property
    def assertion(self) -> Assertion:
        return primary(self.assertions)

    @property
    def exit_code(self) -> int:
        verdict = self.assertion.verdict
        if verdict in {"ERROR", "INCONCLUSIVE"}:
            return 2
        return int(verdict == "FAIL")

    def to_report(self) -> dict[str, object]:
        """Produce a v2 evidence report with a fresh run ID."""
        return report(
            self.assertion,
            self.operation,
            engine_version=version("endnext"),
            contract_digest=self.contract_digest,
            case=self.case,
            fixture=self.fixture,
            status=self.status,
            media_type=self.media_type,
            assertions=self.assertions,
            acquired_at=self.acquired_at,
        )


class FixtureChecker:
    """Validate one local contract and reuse it for sequential fixture checks."""

    def __init__(self, contract: str | Path):
        with _safe_errors():
            self._contract = Contract.load(Path(contract))

    def check(self, fixture: str | Path) -> CheckResult:
        with _safe_errors():
            loaded = Fixture.load(Path(fixture))
        return self._check_observation(loaded)

    def _check_observation(self, loaded: Fixture) -> CheckResult:
        with _safe_errors():
            operation, assertions = verify(self._contract, loaded, imported=True)
        return CheckResult(
            operation,
            assertions,
            loaded.case,
            loaded.filename,
            loaded.status,
            loaded.media_type,
            self._contract.digest,
            loaded.acquired_at,
        )


class IsolatedFixtureChecker:
    """Read the contract afresh for each check and return a bounded CLI report."""

    def __init__(self, contract: str | Path):
        self._path = Path(contract)

    def check(self, fixture: str | Path) -> dict[str, object]:
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-m",
                    "endnext.cli",
                    "check",
                    str(self._path),
                    str(fixture),
                    "--format",
                    "json",
                ],
                capture_output=True,
                timeout=CONTRACT_TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise ExecutionError("Contract processing timed out.") from None
        if result.stderr.startswith(b"ERROR [input]"):
            raise InputError("Invalid contract or fixture.") from None
        if result.returncode not in (0, 1, 2) or not result.stdout:
            raise ExecutionError("EndNext could not complete fixture verification.")
        report: dict[str, object] = json.loads(result.stdout)
        return report
