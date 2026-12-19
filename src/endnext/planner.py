"""Build deterministic plans from an inventory and local case configuration."""

import math
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Literal

from .evidence import Inventory, Operation, SecurityRequirements
from .inputs import (
    CASE_NAME,
    MAX_BYTES,
    METHODS,
    PATH_PARAMETER,
    Fixture,
    InputError,
    read_file,
    size_label,
)
from .policy import MAX_REQUESTS

MAX_CASES = 256
# Each fixture is at most 1 MiB; the total keeps a suite's memory bounded.
MAX_FIXTURE_TOTAL_BYTES = 32 * MAX_BYTES

AUTHORIZATION_RULE = "security.authenticated_access"
# Statuses a service may use to refuse an authenticated caller. Services that
# hide objects from other users answer 404 rather than 403.
DENY_STATUS_CHOICES = frozenset({403, 404})
DEFAULT_DENY_STATUSES = frozenset({403})
type OperationKey = tuple[str, str]
type Scalar = str | int | float
type Source = Literal["fixture", "http"]
type Access = Literal["allow", "deny"]
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")


@dataclass(frozen=True)
class Case:
    name: str
    operation: OperationKey
    source: Source
    expected_status: int | None
    fixture: Path | None
    path_parameters: dict[str, Scalar]
    query_parameters: dict[str, Scalar]
    auth_profile: str | None = None
    expected_access: Access | None = None

    @property
    def checks_access(self) -> bool:
        """An access case; a case with a profile and no access checks the contract."""
        return self.expected_access is not None


@dataclass(frozen=True)
class PlanConfig:
    selected: frozenset[OperationKey]
    cases: tuple[Case, ...]
    request_budget: int
    target: object = None
    auth_profiles: dict[str, str] = field(default_factory=dict)
    deny_statuses: frozenset[int] = DEFAULT_DENY_STATUSES

    @classmethod
    def load(cls, path: Path) -> "PlanConfig":
        try:
            data = tomllib.loads(
                read_file(path, "plan configuration").decode("utf-8-sig")
            )
        except (ValueError, RecursionError):
            raise InputError(
                "The plan configuration contains invalid UTF-8 TOML."
            ) from None
        return cls.from_document(data, path.parent)

    @classmethod
    def from_document(cls, data: dict[str, object], directory: Path) -> "PlanConfig":
        """Validate local plan settings from a decoded configuration."""
        budget = data.get("request_budget", 0)
        if type(budget) is not int or not 0 <= budget <= MAX_REQUESTS:
            raise InputError("The plan request budget must be an integer from 0 to 20.")
        select = data.get("select")
        if not isinstance(select, list):
            raise InputError("The plan requires a select array of operation names.")
        selected = frozenset(_parse_operation(value) for value in select)
        if len(selected) != len(select):
            raise InputError("The plan selects the same operation more than once.")
        cases = data.get("cases", [])
        if not isinstance(cases, list):
            raise InputError("The plan cases must be an array of tables.")
        if len(cases) > MAX_CASES:
            raise InputError(
                "The plan exceeds the 256-case limit. Split it into smaller suites, keep case names, and compare each suite with its own baseline."
            )
        parsed = tuple(
            sorted(
                (_parse_case(case, directory) for case in cases),
                key=lambda case: case.name,
            )
        )
        if len({case.name for case in parsed}) != len(parsed):
            raise InputError("The plan uses a case name more than once.")
        profiles = _parse_profiles(data.get("auth_profiles", {}))
        for case in parsed:
            if case.auth_profile is not None and case.auth_profile not in profiles:
                raise InputError(
                    f"Case {case.name} references undefined auth profile {case.auth_profile}. "
                    f"Define [auth_profiles.{case.auth_profile}] with bearer_env set to an environment variable name."
                )
        return cls(
            selected,
            parsed,
            budget,
            data.get("target"),
            profiles,
            _parse_deny_statuses(data.get("deny_statuses")),
        )


def _parse_deny_statuses(raw: object) -> frozenset[int]:
    if raw is None:
        return DEFAULT_DENY_STATUSES
    if (
        not isinstance(raw, list)
        or not raw
        or any(type(item) is not int for item in raw)
        or not set(raw) <= DENY_STATUS_CHOICES
        or len(set(raw)) != len(raw)
    ):
        raise InputError(
            "Set deny_statuses to a list of distinct statuses from 403 and 404, "
            "for example [403, 404] for a service that hides other users' objects."
        )
    return frozenset(raw)


def _parse_profiles(raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise InputError("Auth profiles must be a table of named profiles.")
    profiles = {}
    for name, profile in raw.items():
        if not CASE_NAME.fullmatch(name) or not isinstance(profile, dict):
            raise InputError("Each auth profile requires a valid name and table.")
        env = profile.get("bearer_env")
        if (
            set(profile) != {"bearer_env"}
            or not isinstance(env, str)
            or not _ENV_NAME.fullmatch(env)
        ):
            raise InputError(
                f"Set auth_profiles.{name}.bearer_env to an environment variable name. "
                "Use only the bearer_env field in this profile."
            )
        profiles[name] = env
    return profiles


def _parse_operation(value: object) -> OperationKey:
    if isinstance(value, str):
        method, _, template = value.partition(" ")
        if method.lower() in METHODS and template.startswith("/"):
            return method.upper(), template
    raise InputError(
        "Each plan operation must have an HTTP method and an exact path template."
    )


def _parse_case(raw: object, directory: Path) -> Case:
    if not isinstance(raw, dict):
        raise InputError("Each plan case must be a table.")
    name = raw.get("name")
    source = raw.get("source")
    status = raw.get("expected_status")
    fixture = raw.get("fixture")
    profile = raw.get("auth_profile")
    access = raw.get("expected_access")
    if not isinstance(name, str) or not CASE_NAME.fullmatch(name):
        raise InputError("Each plan case requires a valid name.")
    if source not in ("fixture", "http"):
        raise InputError(f"Set source in case {name} to fixture or http.")
    if status is not None and (type(status) is not int or not 100 <= status <= 599):
        raise InputError(
            f"Set expected_status in case {name} to an integer from 100 to 599."
        )
    if access is not None:
        if (
            source != "http"
            or not isinstance(profile, str)
            or not CASE_NAME.fullmatch(profile)
            or access not in ("allow", "deny")
            or status is not None
        ):
            raise InputError(
                "An authorization case requires an HTTP source, auth_profile and "
                "expected_access (allow or deny) in place of expected_status."
            )
    elif profile is not None and (
        source != "http"
        or not isinstance(profile, str)
        or not CASE_NAME.fullmatch(profile)
        or status is None
    ):
        raise InputError(
            f"Case {name} uses auth_profile. Add expected_access (allow or deny) "
            "to check access, or expected_status to check the authenticated "
            "response against the contract."
        )
    if fixture is not None:
        if (
            source != "fixture"
            or not isinstance(fixture, str)
            or not fixture
            or "\x00" in fixture
        ):
            raise InputError("Only fixture cases may specify a local fixture filename.")
        if "://" in fixture or fixture.startswith(("//", "\\")):
            raise InputError("Plan fixtures must use local filesystem paths.")
    path_parameters = _parameters(raw.get("path_parameters", {}))
    query_parameters = _parameters(raw.get("query_parameters", {}))
    if source == "fixture" and (path_parameters or query_parameters):
        raise InputError("Imported parameters belong in the fixture.")
    return Case(
        name,
        _parse_operation(raw.get("operation")),
        source,
        status,
        directory / fixture if fixture is not None else None,
        path_parameters,
        query_parameters,
        profile,
        access,
    )


def _parameters(raw: object) -> dict[str, Scalar]:
    if not isinstance(raw, dict):
        raise InputError("Plan parameters must be a table of scalars.")
    result: dict[str, Scalar] = {}
    for name, value in raw.items():
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise InputError("Plan parameters must be strings or finite numbers.")
        if isinstance(value, float) and not math.isfinite(value):
            raise InputError("Plan parameters must be strings or finite numbers.")
        result[name] = value
    return result


@dataclass(frozen=True)
class CandidateRule:
    rule: str
    condition: str


_STATUS = CandidateRule(
    "response.status.documented", "An observed status is available."
)
_MEDIA = CandidateRule(
    "response.media_type.documented",
    "A documented response and its observed media type are available.",
)
_SCHEMA = CandidateRule(
    "response.body.schema",
    "A complete response and its documented body schema are available.",
)
_EXPECTED = CandidateRule(
    "response.status.expected", "The owner supplied an expected status."
)
_ACCESS = CandidateRule(
    AUTHORIZATION_RULE,
    "The test credential is available and the response establishes an access outcome.",
)


@dataclass(frozen=True)
class PlannedCase:
    name: str
    source: Source
    state: Literal["PLANNED", "SKIPPED"]
    reason: str | None
    requires_request: bool
    request_cost: int
    candidate_rules: tuple[CandidateRule, ...]
    auth_profile: str | None = None
    expected_access: Access | None = None
    expected_status: int | None = None


@dataclass(frozen=True)
class PlannedOperation:
    operation: Operation
    selected: bool
    effective_security: SecurityRequirements
    security_source: Literal["operation", "document", "none"]
    allows_anonymous: bool
    cases: tuple[PlannedCase, ...]


@dataclass(frozen=True)
class Plan:
    operations: tuple[PlannedOperation, ...]
    request_budget: int
    requests_planned: int
    cases_planned: int
    cases_skipped: int
    candidate_assertions: int
    deny_statuses: tuple[int, ...] = (403,)


def load_plan_fixture(path: Path) -> Fixture | str:
    try:
        if not path.exists():
            return "fixture_missing"
        return Fixture.load(path)
    except (InputError, OSError):
        return "fixture_invalid"


def build_plan(
    inventory: Inventory,
    config: PlanConfig,
    *,
    allows_http: Callable[[Case], bool] | None = None,
    offline_only: bool = False,
    load_fixture: Callable[[Path], Fixture | str] = load_plan_fixture,
    hold_http: Callable[[Case], str | None] | None = None,
) -> Plan:
    known = {
        (item.operation.method, item.operation.path_template): item
        for item in inventory.operations
    }
    if config.selected.difference(known):
        raise InputError("A selected operation is absent from the contract.")
    by_operation: dict[OperationKey, list[Case]] = {}
    for case in config.cases:
        if case.operation not in known:
            raise InputError("A case operation is absent from the contract.")
        by_operation.setdefault(case.operation, []).append(case)

    @cache
    def fixture_operation(path: Path) -> OperationKey | str:
        fixture = load_fixture(path)
        if isinstance(fixture, str):
            return fixture
        return fixture.method.upper(), fixture.path_template

    fixture_paths = {
        case.fixture
        for case in config.cases
        if case.fixture is not None and case.operation in config.selected
    }
    if _total_size(fixture_paths) > MAX_FIXTURE_TOTAL_BYTES:
        raise InputError(
            f"The plan fixtures exceed {size_label(MAX_FIXTURE_TOTAL_BYTES)} in total. Split it into smaller suites, keep case names, and compare each suite with its own baseline."
        )

    operations = []
    used = 0
    for key, item in known.items():
        inherited = inventory.declared_security
        security = item.declared_security
        source: Literal["operation", "document", "none"] = "operation"
        if security is None:
            security = inherited if inherited is not None else []
            source = "document" if inherited is not None else "none"
        anonymous = not security or {} in security
        selected = key in config.selected
        cases = []
        for case in by_operation.get(key, []):
            reason = _skip_reason(
                case,
                selected,
                anonymous,
                used < config.request_budget,
                allows_http,
                fixture_operation,
                offline_only=offline_only,
                hold_http=hold_http,
                required_query=item.required_query_parameters,
            )
            cost = int(case.source == "http" and reason is None)
            rules: tuple[CandidateRule, ...] = (_STATUS, _MEDIA, _SCHEMA)
            if case.checks_access:
                rules = (_ACCESS,)
            elif case.expected_status is not None:
                rules += (_EXPECTED,)
            cases.append(
                PlannedCase(
                    case.name,
                    case.source,
                    "PLANNED" if reason is None else "SKIPPED",
                    reason,
                    case.source == "http",
                    cost,
                    rules if reason is None else (),
                    case.auth_profile,
                    case.expected_access,
                    case.expected_status,
                )
            )
            used += cost
        operations.append(
            PlannedOperation(
                item.operation, selected, security, source, anonymous, tuple(cases)
            )
        )

    outcomes = [case for operation in operations for case in operation.cases]
    planned = sum(case.state == "PLANNED" for case in outcomes)
    return Plan(
        tuple(operations),
        config.request_budget,
        used,
        planned,
        len(outcomes) - planned,
        sum(len(case.candidate_rules) for case in outcomes),
        tuple(sorted(config.deny_statuses)),
    )


def _total_size(paths: set[Path]) -> int:
    total = 0
    for path in paths:
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            continue
    return total


def _skip_reason(
    case: Case,
    selected: bool,
    anonymous: bool,
    has_budget: bool,
    allows_http: Callable[[Case], bool] | None,
    fixture_operation: Callable[[Path], OperationKey | str],
    *,
    offline_only: bool,
    hold_http: Callable[[Case], str | None] | None,
    required_query: list[str] | None = None,
) -> str | None:
    if not selected:
        return "operation_not_selected"
    if case.source == "fixture":
        if case.fixture is None:
            return "fixture_missing"
        actual = fixture_operation(case.fixture)
        if isinstance(actual, str):
            return actual
        if actual != case.operation:
            return "fixture_operation_mismatch"
        return None

    if offline_only:
        return "suite_http_skipped"

    method, template = case.operation
    if case.checks_access:
        if method != "GET":
            return "authorization_requires_get"
    else:
        if (
            method != "GET"
            or case.expected_status is None
            or not 200 <= case.expected_status <= 299
        ):
            return "http_requires_positive_get"
        if case.auth_profile is None and not anonymous:
            return "authentication_required"
    if (
        set(case.path_parameters) != set(PATH_PARAMETER.findall(template))
        or "" in case.path_parameters.values()
    ):
        return "path_parameters_missing_or_invalid"
    if set(required_query or ()).difference(case.query_parameters):
        return "required_query_parameters_missing"
    if allows_http is not None and not allows_http(case):
        return "outside_target_scope"
    if hold_http is not None and (reason := hold_http(case)) is not None:
        return reason
    if not has_budget:
        return "request_budget_exhausted"
    return None
