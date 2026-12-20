"""Build deterministic plans from an inventory and local case configuration."""

import ipaddress
import json
import math
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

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
# Methods that change server state. They run only when the plan's target and
# the scan command both allow writes.
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})
MAX_REQUEST_BODY_BYTES = 64 * 1024
_TOKEN = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}")
_FORBIDDEN_HEADERS = frozenset(
    {
        "host",
        "content-length",
        "content-type",
        "transfer-encoding",
        "connection",
        "accept",
        "accept-encoding",
        "authorization",
        "cookie",
        "proxy-authorization",
    }
)


_POINTER = re.compile(r"(?:/(?:[^~/]|~[01])*){0,32}")
_PLACEHOLDER = "endnext-response-value"


@dataclass(frozen=True)
class ResponseValue:
    """A parameter read at scan time from an earlier case's JSON response."""

    case: str
    pointer: str

    def resolve(self, body: object) -> Scalar | None:
        node = body
        for raw in self.pointer.split("/")[1:]:
            token = raw.replace("~1", "/").replace("~0", "~")
            if isinstance(node, dict) and token in node:
                node = node[token]
            elif isinstance(node, list) and token.isdigit() and int(token) < len(node):
                node = node[int(token)]
            else:
                return None
        if isinstance(node, bool) or not isinstance(node, (str, int, float)):
            return None
        if node == "" or (isinstance(node, float) and not math.isfinite(node)):
            return None
        return node


type Parameter = Scalar | ResponseValue
type BodyValue = (
    None | bool | Scalar | ResponseValue | list["BodyValue"] | dict[str, "BodyValue"]
)


def _body_references(value: BodyValue) -> list[ResponseValue]:
    if isinstance(value, ResponseValue):
        return [value]
    if isinstance(value, list):
        return [item for entry in value for item in _body_references(entry)]
    if isinstance(value, dict):
        return [item for entry in value.values() for item in _body_references(entry)]
    return []


def _resolve_body(
    value: BodyValue, value_of: Callable[[ResponseValue], Scalar | None]
) -> BodyValue:
    if isinstance(value, ResponseValue):
        resolved = value_of(value)
        if resolved is None:
            raise LookupError(value.case)
        return resolved
    if isinstance(value, list):
        return [_resolve_body(item, value_of) for item in value]
    if isinstance(value, dict):
        return {key: _resolve_body(item, value_of) for key, item in value.items()}
    return value


@dataclass(frozen=True)
class AuthProfile:
    """How a profile authenticates. Secrets come from the environment only."""

    kind: Literal["bearer", "header", "cookie", "oauth2_client_credentials"]
    # The variable holding the secret EndNext sends: the token, header or cookie
    # value, or the OAuth client secret.
    env: str
    name: str | None = None
    token_url: str | None = None
    client_id_env: str | None = None
    scope: str | None = None


@dataclass(frozen=True)
class Case:
    name: str
    operation: OperationKey
    source: Source
    expected_status: int | None
    fixture: Path | None
    path_parameters: dict[str, Parameter]
    query_parameters: dict[str, Parameter]
    auth_profile: str | None = None
    expected_access: Access | None = None
    request_body: BodyValue = None
    has_request_body: bool = False
    position: int = 0

    @property
    def checks_access(self) -> bool:
        """An access case; a case with a profile and no access checks the contract."""
        return self.expected_access is not None

    @property
    def writes(self) -> bool:
        return self.operation[0] in WRITE_METHODS

    @property
    def dependencies(self) -> frozenset[str]:
        values = [
            value
            for value in (
                *self.path_parameters.values(),
                *self.query_parameters.values(),
            )
            if isinstance(value, ResponseValue)
        ]
        values += _body_references(self.request_body)
        return frozenset(value.case for value in values)

    def with_placeholders(self) -> "Case":
        """The case with each response value replaced, for offline scope checks."""
        return self.resolved(lambda _value: _PLACEHOLDER)

    def resolved(self, value_of: Callable[[ResponseValue], Scalar | None]) -> "Case":
        def concrete(parameters: dict[str, Parameter]) -> dict[str, Parameter]:
            result: dict[str, Parameter] = {}
            for name, value in parameters.items():
                if isinstance(value, ResponseValue):
                    resolved = value_of(value)
                    if resolved is None:
                        raise LookupError(value.case)
                    result[name] = resolved
                else:
                    result[name] = value
            return result

        return replace(
            self,
            path_parameters=concrete(self.path_parameters),
            query_parameters=concrete(self.query_parameters),
            request_body=_resolve_body(self.request_body, value_of),
        )


@dataclass(frozen=True)
class PlanConfig:
    selected: frozenset[OperationKey]
    cases: tuple[Case, ...]
    request_budget: int
    target: object = None
    auth_profiles: dict[str, AuthProfile] = field(default_factory=dict)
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
                (
                    replace(_parse_case(case, directory), position=index)
                    for index, case in enumerate(cases)
                ),
                key=lambda case: case.name,
            )
        )
        if len({case.name for case in parsed}) != len(parsed):
            raise InputError("The plan uses a case name more than once.")
        _check_dependencies(parsed)
        profiles = _parse_profiles(data.get("auth_profiles", {}))
        for case in parsed:
            if case.auth_profile is not None and case.auth_profile not in profiles:
                raise InputError(
                    f"Case {case.name} references undefined auth profile {case.auth_profile}. "
                    f"Define [auth_profiles.{case.auth_profile}]. {_PROFILE_HELP}"
                )
        return cls(
            selected,
            parsed,
            budget,
            data.get("target"),
            profiles,
            _parse_deny_statuses(data.get("deny_statuses")),
        )


def _check_dependencies(cases: tuple[Case, ...]) -> None:
    by_name = {case.name: case for case in cases}
    for case in cases:
        for name in sorted(case.dependencies):
            source = by_name.get(name)
            if source is None or source.source != "http" or name == case.name:
                raise InputError(
                    f"Case {case.name} reads a parameter from {name}. "
                    "Set from_case to the name of another HTTP case in this plan."
                )
    _execution_order(cases)


def _execution_order(cases: tuple[Case, ...] | list[Case]) -> list[Case]:
    """Run cases in plan file order, each after the cases its values read from."""
    cases = sorted(cases, key=lambda case: case.position)
    by_name = {case.name: case for case in cases}
    ordered: list[Case] = []
    state: dict[str, str] = {}
    for start in cases:
        stack = [(start, iter(sorted(start.dependencies)))]
        if state.get(start.name) == "done":
            continue
        state[start.name] = "active"
        while stack:
            case, pending = stack[-1]
            name = next(pending, None)
            if name is None:
                stack.pop()
                state[case.name] = "done"
                ordered.append(case)
            elif name in by_name:
                if state.get(name) == "active":
                    raise InputError(
                        f"Case {case.name} and case {name} read parameters from each "
                        "other. Remove the cycle so one case runs first."
                    )
                if state.get(name) is None:
                    state[name] = "active"
                    dependency = by_name[name]
                    stack.append((dependency, iter(sorted(dependency.dependencies))))
    return ordered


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


_PROFILE_HELP = (
    "Set exactly one of bearer_env, header_env with header, cookie_env with "
    "cookie, or a table oauth2 with token_url, client_id_env and "
    "client_secret_env."
)
_SCOPE = re.compile(r"[\x21\x23-\x5b\x5d-\x7e]+(?: [\x21\x23-\x5b\x5d-\x7e]+)*")


def _env_name(value: object) -> bool:
    return isinstance(value, str) and _ENV_NAME.fullmatch(value) is not None


def _parse_profiles(raw: object) -> dict[str, AuthProfile]:
    if not isinstance(raw, dict):
        raise InputError("Auth profiles must be a table of named profiles.")
    profiles = {}
    for name, profile in raw.items():
        if not CASE_NAME.fullmatch(name) or not isinstance(profile, dict):
            raise InputError("Each auth profile requires a valid name and table.")
        profiles[name] = _parse_profile(name, profile)
    return profiles


def _parse_profile(name: str, profile: dict[str, object]) -> AuthProfile:
    keys = set(profile)
    if keys == {"bearer_env"} and _env_name(profile["bearer_env"]):
        return AuthProfile("bearer", str(profile["bearer_env"]))
    kinds: tuple[Literal["header"], Literal["cookie"]] = ("header", "cookie")
    for kind in kinds:
        if keys != {kind, f"{kind}_env"}:
            continue
        label = profile[kind]
        if (
            not _env_name(profile[f"{kind}_env"])
            or not isinstance(label, str)
            or not _TOKEN.fullmatch(label)
            or (kind == "header" and label.lower() in _FORBIDDEN_HEADERS)
        ):
            raise InputError(
                f"Set auth_profiles.{name}.{kind} to a valid {kind} name that "
                f"EndNext does not set itself, and {kind}_env to an environment "
                "variable name."
            )
        return AuthProfile(
            kind,
            str(profile[f"{kind}_env"]),
            label,
        )
    if keys == {"oauth2"} and isinstance(profile["oauth2"], dict):
        settings = profile["oauth2"]
        token_url = settings.get("token_url")
        scope = settings.get("scope")
        if (
            set(settings) - {"scope"}
            == {"token_url", "client_id_env", "client_secret_env"}
            and isinstance(token_url, str)
            and token_url_allowed(token_url)
            and _env_name(settings["client_id_env"])
            and _env_name(settings["client_secret_env"])
            and (
                scope is None
                or (
                    isinstance(scope, str)
                    and len(scope) <= 512
                    and _SCOPE.fullmatch(scope)
                )
            )
        ):
            return AuthProfile(
                "oauth2_client_credentials",
                str(settings["client_secret_env"]),
                token_url=token_url,
                client_id_env=str(settings["client_id_env"]),
                scope=scope,
            )
        raise InputError(
            f"Set auth_profiles.{name}.oauth2 to a table with token_url (HTTPS, or "
            "HTTP on a loopback address), client_id_env, client_secret_env and an "
            "optional scope."
        )
    raise InputError(f"Auth profile {name} is incomplete. {_PROFILE_HELP}")


def token_url_allowed(value: str) -> bool:
    """HTTPS anywhere, or plain HTTP only on a literal loopback address."""
    if len(value) > 2048 or any(not c.isprintable() or c.isspace() for c in value):
        return False
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        _ = parts.port
    except ValueError:
        return False
    if parts.username or parts.password or parts.fragment or not host:
        return False
    if parts.scheme == "https":
        return True
    try:
        return parts.scheme == "http" and ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}".lower()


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
    operation = _parse_operation(raw.get("operation"))
    has_body = "request_body" in raw
    body: BodyValue = None
    if has_body:
        if source != "http" or operation[0] not in BODY_METHODS:
            raise InputError(
                f"Case {name} sets request_body. Only HTTP cases for POST, PUT or "
                "PATCH send a body."
            )
        body = _request_body(name, raw["request_body"])
    return Case(
        name,
        operation,
        source,
        status,
        directory / fixture if fixture is not None else None,
        path_parameters,
        query_parameters,
        profile,
        access,
        body,
        has_body,
    )


def _request_body(name: str, raw: object) -> BodyValue:
    nodes = 0

    def convert(value: object, depth: int) -> BodyValue:
        nonlocal nodes
        nodes += 1
        if nodes > 10_000 or depth > 32:
            raise InputError(f"The request_body of case {name} is too large.")
        if isinstance(value, dict):
            if "from_case" in value:
                # A table naming from_case is always a reference, never data.
                return _response_value("request_body", value)
            return {str(key): convert(item, depth + 1) for key, item in value.items()}
        if isinstance(value, list):
            return [convert(item, depth + 1) for item in value]
        if isinstance(value, bool) or isinstance(value, (str, int)):
            return value
        if isinstance(value, float) and math.isfinite(value):
            return value
        raise InputError(
            f"The request_body of case {name} may contain tables, arrays, strings, "
            "booleans and finite numbers only."
        )

    body = convert(raw, 0)
    size = len(json.dumps(_resolve_body(body, lambda _value: _PLACEHOLDER)))
    if size > MAX_REQUEST_BODY_BYTES:
        raise InputError(
            f"The request_body of case {name} exceeds 64 KiB once encoded as JSON."
        )
    return body


def _parameters(raw: object) -> dict[str, Parameter]:
    if not isinstance(raw, dict):
        raise InputError("Plan parameters must be a table of scalars.")
    result: dict[str, Parameter] = {}
    for name, value in raw.items():
        if isinstance(value, dict):
            result[name] = _response_value(name, value)
            continue
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise InputError("Plan parameters must be strings or finite numbers.")
        if isinstance(value, float) and not math.isfinite(value):
            raise InputError("Plan parameters must be strings or finite numbers.")
        result[name] = value
    return result


def _response_value(name: str, raw: dict[str, object]) -> ResponseValue:
    case = raw.get("from_case")
    pointer = raw.get("pointer")
    if (
        set(raw) != {"from_case", "pointer"}
        or not isinstance(case, str)
        or not CASE_NAME.fullmatch(case)
        or not isinstance(pointer, str)
        or len(pointer) > 256
        or not _POINTER.fullmatch(pointer)
    ):
        raise InputError(
            f"Set parameter {name} to a scalar or to a table with from_case naming "
            'another case and pointer set to a JSON pointer such as "/0/uuid".'
        )
    return ResponseValue(case, pointer)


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
    execution_order: tuple[str, ...] = ()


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
    allows_writes: bool = False,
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

    # Decide each case in execution order so a case that reads a parameter from
    # another sees that case's outcome, then report them by operation.
    entries: dict[
        OperationKey,
        tuple[SecurityRequirements, Literal["operation", "document", "none"], bool],
    ] = {}
    for key, item in known.items():
        inherited = inventory.declared_security
        security = item.declared_security
        source: Literal["operation", "document", "none"] = "operation"
        if security is None:
            security = inherited if inherited is not None else []
            source = "document" if inherited is not None else "none"
        entries[key] = (security, source, not security or {} in security)
    listed = [case for key in known for case in by_operation.get(key, [])]
    decided: dict[str, PlannedCase] = {}
    used = 0
    for case in _execution_order(listed):
        item = known[case.operation]
        selected = case.operation in config.selected
        reason = _skip_reason(
            case,
            selected,
            entries[case.operation][2],
            used < config.request_budget,
            allows_http,
            fixture_operation,
            offline_only=offline_only,
            hold_http=hold_http,
            required_query=item.required_query_parameters,
            allows_writes=allows_writes,
        )
        if reason is None and any(
            decided[name].state != "PLANNED" for name in case.dependencies
        ):
            reason = "parameter_source_skipped"
        cost = int(case.source == "http" and reason is None)
        rules: tuple[CandidateRule, ...] = (_STATUS, _MEDIA, _SCHEMA)
        if case.checks_access:
            rules = (_ACCESS,)
        elif case.expected_status is not None:
            rules += (_EXPECTED,)
        decided[case.name] = PlannedCase(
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
        used += cost
    operations = [
        PlannedOperation(
            item.operation,
            key in config.selected,
            entries[key][0],
            entries[key][1],
            entries[key][2],
            tuple(decided[case.name] for case in by_operation.get(key, [])),
        )
        for key, item in known.items()
    ]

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
        tuple(case.name for case in _execution_order(listed)),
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
    allows_writes: bool = False,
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
    if method not in WRITE_METHODS | {"GET"}:
        return "http_method_unsupported"
    if not case.checks_access:
        if case.expected_status is None or not 200 <= case.expected_status <= 299:
            return "http_requires_positive_status"
        if case.auth_profile is None and not anonymous:
            return "authentication_required"
    if case.writes and not allows_writes:
        return "writes_not_allowed"
    if (
        set(case.path_parameters) != set(PATH_PARAMETER.findall(template))
        or "" in case.path_parameters.values()
    ):
        return "path_parameters_missing_or_invalid"
    case = case.with_placeholders()
    if set(required_query or ()).difference(case.query_parameters):
        return "required_query_parameters_missing"
    if allows_http is not None and not allows_http(case):
        return "outside_target_scope"
    if hold_http is not None and (reason := hold_http(case)) is not None:
        return reason
    if not has_budget:
        return "request_budget_exhausted"
    return None
