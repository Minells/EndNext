"""Acquire observations for the live cases admitted by the offline planner."""

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal

from .contract import Contract
from .credentials import CredentialProblem, Credentials, required_grant
from .evidence import Assertion, Operation, Verdict, primary
from .inputs import (
    BodyState,
    Fixture,
    InputError,
    Json,
    decode_json_value,
    is_json_media_type,
    walk,
)
from .planner import AUTHORIZATION_RULE, Case, PlanConfig, PlannedCase, build_plan
from .policy import Target
from .resilience_evidence import ClientObservation
from .rules import verify
from .transport import Acquisition, LoopbackTransport

_UNSENT = {"outside_target_scope", "request_budget_exhausted", "run_deadline_exhausted"}
_INTERRUPTED = {"request_timeout", "transport_error"}
type RecordCapture = Callable[[str, Acquisition, int], None]
type OnResponse = Callable[
    [Case, Operation, Acquisition, str | None, tuple[str, ...]], None
]


@dataclass(frozen=True)
class CapturedResponse:
    """A completed live response, kept in memory for chaining or saving."""

    case: Case
    operation: Operation
    status: int
    media_type: str | None
    body: Json
    body_state: BodyState
    acquired_at: str | None
    secrets: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScanCase:
    case: str
    operation: Operation
    source: Literal["live_http", "imported_fixture"]
    state: Verdict
    reason: str
    status: int | None = None
    media_type: str | None = None
    assertion: Assertion | None = None
    assertions: tuple[Assertion, ...] = ()
    auth_profile: str | None = None
    acquired_at: str | None = None


@dataclass(frozen=True)
class ScanMeasurement:
    case: str
    observation: ClientObservation


@dataclass(frozen=True)
class ScanRun:
    request_budget: int
    requests_attempted: int
    requests_sent: int
    cases: tuple[ScanCase, ...]
    measurement: ScanMeasurement | None = None

    @property
    def exit_code(self) -> int:
        states = {case.state for case in self.cases}
        if (
            not self.requests_attempted
            or states.intersection({"ERROR", "INCONCLUSIVE"})
            or any(
                case.auth_profile is not None and case.state == "SKIPPED"
                for case in self.cases
            )
        ):
            return 2
        return int("FAIL" in states)


def scan(
    contract: Contract,
    config: PlanConfig,
    *,
    proxy_run_id: str | None = None,
    bearer_grants: frozenset[tuple[str, str, str]] = frozenset(),
    on_case: Callable[[ScanRun], None] | None = None,
    hold_http: Callable[[Case], str | None] | None = None,
    on_capture: Callable[[CapturedResponse], None] | None = None,
    allow_writes: bool = False,
) -> ScanRun:
    target = Target.load(config.target)
    plan = build_plan(
        contract.inventory(),
        config,
        allows_http=lambda case: target.request(case) is not None,
        hold_http=hold_http,
        allows_writes=allow_writes and target.writes,
    )
    for operation in plan.operations:
        for planned in operation.cases:
            profile = planned.auth_profile
            if planned.reason is None and profile is not None:
                grant = required_grant(
                    profile,
                    config.auth_profiles[profile],
                    str(target.origin).rstrip("/"),
                )
                if grant not in bearer_grants:
                    raise InputError(
                        f"Auth profile {profile} lacks a matching --allow-credential "
                        f"grant. Use --allow-credential {' '.join(grant)} to let "
                        f"{grant[1]} reach {grant[2]}."
                    )
    if proxy_run_id is not None and plan.requests_planned != 1:
        raise InputError(
            "A correlated scan requires exactly one eligible live request."
        )

    measurement = None

    def record(name: str, capture: Acquisition, elapsed_ms: int) -> None:
        nonlocal measurement
        assert proxy_run_id is not None
        status = capture.status
        if capture.problem is not None or status is None or not 200 <= status <= 599:
            status = None
        measurement = ScanMeasurement(
            name, ClientObservation(proxy_run_id, status, elapsed_ms)
        )

    configured = {case.name: case for case in config.cases}
    located = {
        case.name: (entry.operation, case)
        for entry in plan.operations
        for case in entry.cases
    }
    sources = {name for case in config.cases for name in case.dependencies}
    bodies: dict[str, Json] = {}

    def on_response(
        case: Case,
        operation: Operation,
        capture: Acquisition,
        acquired_at: str | None,
        secrets: tuple[str, ...],
    ) -> None:
        if capture.status is None:
            return
        body, body_state = _decode(capture)
        if case.name in sources and body_state == "complete":
            if 200 <= capture.status <= 299:
                bodies[case.name] = body
        if on_capture is not None:
            on_capture(
                CapturedResponse(
                    case,
                    operation,
                    capture.status,
                    capture.media_type,
                    body,
                    body_state,
                    acquired_at,
                    secrets,
                )
            )

    results: dict[str, ScanCase] = {}
    credentials = Credentials(config.auth_profiles)
    transport = LoopbackTransport(target, plan.request_budget)
    try:
        for name in plan.execution_order or tuple(located):
            scanned, planned = located[name]
            results[name] = _scan_case(
                contract,
                transport,
                scanned,
                planned,
                configured[name],
                credentials,
                record if proxy_run_id is not None else None,
                config.deny_statuses,
                bodies=bodies,
                on_response=on_response,
            )
            if on_case is not None:
                on_case(
                    ScanRun(
                        plan.request_budget,
                        transport.attempted,
                        transport.sent,
                        tuple(results.values()),
                    )
                )
    finally:
        transport.close()
    return ScanRun(
        plan.request_budget,
        transport.attempted,
        transport.sent,
        tuple(results[name] for name in located),
        measurement,
    )


def _scan_case(
    contract: Contract,
    transport: LoopbackTransport,
    operation: Operation,
    planned: PlannedCase,
    case: Case,
    credentials: Credentials,
    record: RecordCapture | None,
    deny_statuses: frozenset[int] = frozenset({403}),
    *,
    bodies: dict[str, Json] | None = None,
    on_response: OnResponse | None = None,
) -> ScanCase:
    source: Literal["live_http", "imported_fixture"] = (
        "live_http" if case.source == "http" else "imported_fixture"
    )
    if planned.reason is not None:
        return _skipped(case, operation, source, planned.reason)
    if case.source == "fixture":
        return _skipped(case, operation, source, "offline_fixture")
    if case.dependencies:
        available = bodies or {}
        try:
            case = case.resolved(
                lambda value: (
                    value.resolve(available[value.case])
                    if value.case in available
                    else None
                )
            )
        except LookupError:
            return _skipped(case, operation, source, "parameter_value_unavailable")
    request = transport.target.request(case)
    if request is None:
        return _skipped(case, operation, source, "outside_target_scope")
    headers: dict[str, str] = {}
    secrets: tuple[str, ...] = ()
    if case.auth_profile is not None:
        credential = credentials.resolve(case.auth_profile)
        if isinstance(credential, CredentialProblem):
            if credential.reason == "auth_credential_missing":
                return _skipped(case, operation, source, credential.reason)
            if case.checks_access:
                return _authorization_outcome(
                    case, operation, "ERROR", credential.reason
                )
            assertion = Assertion(
                "case.preconditions",
                "ERROR",
                "A usable test credential.",
                credential.reason,
            )
            return ScanCase(
                case.name,
                operation,
                source,
                "ERROR",
                credential.reason,
                assertion=assertion,
                assertions=(assertion,),
                auth_profile=case.auth_profile,
            )
        headers, secrets = credential.headers, credential.secrets
    started = time.monotonic_ns() if record is not None else 0
    capture = transport.acquire(request, auth_headers=headers)
    acquired_at = (
        datetime.now(UTC).isoformat(timespec="seconds")
        if capture.status is not None
        else None
    )
    if record is not None and transport.sent:
        elapsed_ms = (time.monotonic_ns() - started + 999_999) // 1_000_000
        record(case.name, capture, elapsed_ms)
    if on_response is not None:
        on_response(case, operation, capture, acquired_at, secrets)
    outcome = (
        _check_authorization(case, operation, capture, deny_statuses)
        if case.checks_access
        else _check_capture(contract, operation, case, capture)
    )
    return replace(outcome, acquired_at=acquired_at)


def _skipped(
    case: Case,
    operation: Operation,
    source: Literal["live_http", "imported_fixture"],
    reason: str,
) -> ScanCase:
    if case.checks_access:
        return _authorization_outcome(case, operation, "SKIPPED", reason)
    assertion = Assertion(
        "case.preconditions", "SKIPPED", "An eligible live case.", reason
    )
    return ScanCase(
        case.name,
        operation,
        source,
        "SKIPPED",
        reason,
        assertion=assertion,
        assertions=(assertion,),
        auth_profile=case.auth_profile,
    )


def _authorization_outcome(
    case: Case,
    operation: Operation,
    state: Verdict,
    reason: str,
    status: int | None = None,
) -> ScanCase:
    assertion = Assertion(
        AUTHORIZATION_RULE,
        state,
        f"Authenticated access: {case.expected_access}.",
        reason,
    )
    return ScanCase(
        case.name,
        operation,
        "live_http",
        state,
        reason,
        status=status,
        assertion=assertion,
        assertions=(assertion,),
        auth_profile=case.auth_profile,
    )


def _check_authorization(
    case: Case,
    operation: Operation,
    capture: Acquisition,
    deny_statuses: frozenset[int] = frozenset({403}),
) -> ScanCase:
    # Authenticated responses may reflect a credential in their headers or body.
    status = capture.status
    problem = capture.problem
    state: Verdict
    if problem in _UNSENT:
        state = "SKIPPED"
    elif status is None or problem in _INTERRUPTED:
        state = "ERROR"
    elif problem is not None:
        state = "INCONCLUSIVE"
    elif 200 <= status <= 299 or status in deny_statuses:
        observed = "allow" if 200 <= status <= 299 else "deny"
        state = "PASS" if observed == case.expected_access else "FAIL"
        return _authorization_outcome(
            case,
            operation,
            state,
            f"Expected {case.expected_access}. The service returned HTTP {status}.",
            status,
        )
    else:
        state = "INCONCLUSIVE"
        hint = (
            " If the service hides objects from other users, add 404 to deny_statuses."
            if status == 404
            else ""
        )
        return _authorization_outcome(
            case,
            operation,
            state,
            f"HTTP {status} does not establish an authenticated access outcome.{hint}",
            status,
        )
    return _authorization_outcome(
        case, operation, state, problem or "response_status_missing", status
    )


def _decode(capture: Acquisition) -> tuple[Json, BodyState]:
    if capture.problem is not None:
        return None, "truncated"
    if not capture.body:
        return None, "absent"
    if not is_json_media_type(capture.media_type):
        return None, "complete"
    try:
        body = decode_json_value(capture.body, "response")
        for _ in walk(body, "response"):
            pass
    except InputError:
        return None, "invalid"
    return body, "complete"


def _check_capture(
    contract: Contract,
    operation: Operation,
    case: Case,
    capture: Acquisition,
) -> ScanCase:
    if capture.status is None:
        problem = capture.problem or "response_status_missing"
        state: Verdict = "SKIPPED" if problem in _UNSENT else "ERROR"
        assertion = Assertion(
            "http.acquire", state, "A bounded HTTP observation.", problem
        )
        return ScanCase(
            case.name,
            operation,
            "live_http",
            state,
            problem,
            assertion=assertion,
            assertions=(assertion,),
            auth_profile=case.auth_profile,
        )

    # An authenticated body may echo a credential. It is only decoded and
    # validated here; findings keep declared field names and JSON types only.
    body, body_state = _decode(capture)
    fixture = Fixture(
        case.name,
        operation.method.lower(),
        operation.path_template,
        {name: str(value) for name, value in case.path_parameters.items()},
        capture.status,
        body,
        "",
        capture.media_type,
        body_state,
        case.expected_status,
    )
    try:
        _, assertions = verify(contract, fixture, imported=False)
    except InputError:
        assertions = (
            Assertion(
                "response.body.schema",
                "INCONCLUSIVE",
                "A documented response schema.",
                "response_schema_unavailable",
            ),
        )
    except Exception:
        assertions = (
            Assertion(
                "http.verify",
                "ERROR",
                "A completed verification.",
                "verification_error",
            ),
        )
    if capture.problem in _INTERRUPTED:
        assertions += (
            Assertion(
                "http.acquire", "ERROR", "A bounded HTTP observation.", capture.problem
            ),
        )
    selected = primary(assertions)
    return ScanCase(
        case.name,
        operation,
        "live_http",
        selected.verdict,
        capture.problem or selected.reason,
        capture.status,
        capture.media_type,
        selected,
        assertions,
        auth_profile=case.auth_profile,
    )
