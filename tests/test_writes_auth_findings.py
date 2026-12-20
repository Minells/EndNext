"""Write cases, additional credential kinds and distinct schema findings."""

import base64
import json
import time
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs

import httpx
import pytest
from test_check import run_cli, write_json

from endnext.contract import Contract
from endnext.inputs import InputError
from endnext.planner import PlanConfig, build_plan
from endnext.policy import Target

UUID = "4dee3d63-e057-4b51-894f-d8974451f4cd"
TOKEN = "endnext-write-sentinel.token"
ACCESS = "endnext-oauth-access.token"
SECRET = "endnext-client-secret-value"


def thing_schema():
    return {
        "type": "object",
        "required": ["uuid", "name"],
        "properties": {
            "uuid": {"type": "string", "format": "uuid"},
            "name": {"type": "string"},
            "label": {"type": "string"},
            "echo": {"type": "string"},
        },
    }


def json_response(description, schema):
    return {
        "description": description,
        "content": {"application/json": {"schema": schema}},
    }


def contract_document():
    thing = {"$ref": "#/components/schemas/Thing"}
    path_id = [
        {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}
    ]
    return {
        "openapi": "3.1.0",
        "info": {"title": "Things", "version": "1"},
        "security": [{"bearer": []}, {"key": []}, {"session": []}],
        "paths": {
            "/things": {
                "get": {
                    "responses": {
                        "200": json_response("List.", {"type": "array", "items": thing})
                    }
                },
                "post": {
                    "requestBody": {"content": {"application/json": {"schema": thing}}},
                    "responses": {"201": json_response("Created.", thing)},
                },
            },
            "/things/{id}": {
                "parameters": path_id,
                "get": {"responses": {"200": json_response("A thing.", thing)}},
                "patch": {"responses": {"200": json_response("Updated.", thing)}},
                "delete": {"responses": {"204": {"description": "Deleted."}}},
                "head": {"responses": {"200": {"description": "Exists."}}},
            },
        },
        "components": {
            "schemas": {"Thing": thing_schema()},
            "securitySchemes": {
                "bearer": {"type": "http", "scheme": "bearer"},
                "key": {"type": "apiKey", "in": "header", "name": "X-Api-Key"},
                "session": {"type": "apiKey", "in": "cookie", "name": "sessionid"},
            },
        },
    }


@pytest.fixture
def contract(tmp_path):
    return write_json(tmp_path / "things.openapi.json", contract_document())


@contextmanager
def server(handler):
    """A loopback server for every method, recording what each request carried."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def _serve(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            seen.append(
                {
                    "method": self.command,
                    "path": self.path,
                    "headers": dict(self.headers),
                    "body": body,
                    "at": time.monotonic(),
                }
            )
            status, payload = handler(self.command, self.path, body, self.headers)
            data = b"" if payload is None else json.dumps(payload).encode()
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_response(status)
                if payload is not None:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = do_HEAD = _serve

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
        thread = Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            yield f"http://127.0.0.1:{httpd.server_port}", seen
        finally:
            httpd.shutdown()
            thread.join()


def plan_text(origin, cases, *, writes=True, profiles=None, budget=6):
    profile_text = (
        profiles or '[auth_profiles.member]\nbearer_env = "ENDNEXT_W_TOKEN"\n'
    )
    return (
        f"request_budget = {budget}\ndeny_statuses = [403, 404]\n"
        'select = ["GET /things", "POST /things", "GET /things/{id}", '
        '"PATCH /things/{id}", "DELETE /things/{id}", "HEAD /things/{id}"]\n'
        f'[target]\nauthorized = true\norigin = "{origin}"\npath_prefix = "/things"\n'
        f"allow_writes = {str(writes).lower()}\n" + profile_text + cases
    )


def case(name, operation, *, status=None, access=None, profile="member", extra=""):
    text = f'[[cases]]\nname = "{name}"\noperation = "{operation}"\nsource = "http"\n'
    if profile:
        text += f'auth_profile = "{profile}"\n'
    if status is not None:
        text += f"expected_status = {status}\n"
    if access is not None:
        text += f'expected_access = "{access}"\n'
    return text + extra


CREATE = case(
    "create",
    "POST /things",
    status=201,
    extra='request_body = { name = "box", tags = ["a", 1, true] }\n',
)
READ = case(
    "read",
    "GET /things/{id}",
    status=200,
    extra='path_parameters = { id = { from_case = "create", pointer = "/uuid" } }\n',
)
RENAME = case(
    "rename",
    "PATCH /things/{id}",
    status=200,
    extra=(
        'path_parameters = { id = { from_case = "create", pointer = "/uuid" } }\n'
        'request_body = { name = { from_case = "read", pointer = "/name" } }\n'
    ),
)
DELETE = case(
    "delete",
    "DELETE /things/{id}",
    status=204,
    extra='path_parameters = { id = { from_case = "create", pointer = "/uuid" } }\n',
)


def write(tmp_path, text, name="plan.toml"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def scan(contract, plan, *extra, env_profiles=(("member", "ENDNEXT_W_TOKEN"),)):
    grants = []
    origin = PlanConfig.load(plan).target["origin"]
    for profile, env in env_profiles:
        grants += ["--allow-credential", profile, env, origin]
    return run_cli("scan", contract, plan, "--format", "json", *grants, *extra)


def outcomes(result):
    return {item["case"]: item for item in json.loads(result.stdout)["cases"]}


def store(method, path, body, headers):
    if method == "POST":
        return 201, {"uuid": UUID, **json.loads(body)}
    if method == "PATCH":
        return 200, {"uuid": UUID, **json.loads(body)}
    if method == "DELETE":
        return 204, None
    return 200, {"uuid": UUID, "name": "box"}


def test_create_read_update_delete_run_in_plan_order(tmp_path, contract, monkeypatch):
    monkeypatch.setenv("ENDNEXT_W_TOKEN", TOKEN)
    with server(store) as (origin, seen):
        # Cases run in plan file order, after the cases their values read from.
        plan = write(tmp_path, plan_text(origin, CREATE + READ + RENAME + DELETE))
        result = scan(contract, plan, "--allow-writes")
    assert result.returncode == 0, result.stdout + result.stderr
    assert [(item["method"], item["path"]) for item in seen] == [
        ("POST", "/things"),
        ("GET", f"/things/{UUID}"),
        ("PATCH", f"/things/{UUID}"),
        ("DELETE", f"/things/{UUID}"),
    ]
    assert json.loads(seen[0]["body"]) == {"name": "box", "tags": ["a", 1, True]}
    assert seen[0]["headers"]["Content-Type"] == "application/json"
    assert json.loads(seen[2]["body"]) == {"name": "box"}
    assert seen[3]["body"] == b"" and "Content-Type" not in seen[3]["headers"]
    assert all(
        b - a >= 0.9
        for a, b in zip(
            [item["at"] for item in seen],
            [item["at"] for item in seen[1:]],
            strict=False,
        )
    )
    assert {name: item["state"] for name, item in outcomes(result).items()} == {
        "create": "PASS",
        "delete": "PASS",
        "read": "PASS",
        "rename": "PASS",
    }
    assert TOKEN not in result.stdout + result.stderr


def test_writes_need_the_plan_and_the_command(tmp_path, contract, monkeypatch):
    monkeypatch.setenv("ENDNEXT_W_TOKEN", TOKEN)
    with server(store) as (origin, seen):
        without_flag = scan(contract, write(tmp_path, plan_text(origin, CREATE + READ)))
        no_target = scan(
            contract,
            write(tmp_path, plan_text(origin, CREATE, writes=False), "closed.toml"),
            "--allow-writes",
        )
    assert seen == []
    assert outcomes(without_flag)["create"]["reason"] == "writes_not_allowed"
    assert outcomes(without_flag)["read"]["reason"] == "parameter_source_skipped"
    assert outcomes(no_target)["create"]["reason"] == "writes_not_allowed"
    text = run_cli("plan", contract, tmp_path / "closed.toml", offline=True).stdout
    assert "pass --allow-writes to scan" in text


def test_write_access_cases_check_denial(tmp_path, contract, monkeypatch):
    monkeypatch.setenv("ENDNEXT_W_TOKEN", TOKEN)

    def hidden(method, path, body, headers):
        return (404, {"detail": "Not found."}) if method == "DELETE" else (200, {})

    foreign = case(
        "delete-foreign",
        "DELETE /things/{id}",
        access="deny",
        extra=f'path_parameters = {{ id = "{UUID}" }}\n',
    )
    with server(hidden) as (origin, seen):
        result = scan(
            contract, write(tmp_path, plan_text(origin, foreign)), "--allow-writes"
        )
    assert seen[0]["method"] == "DELETE"
    assert outcomes(result)["delete-foreign"]["state"] == "PASS"


@pytest.mark.parametrize(
    ("cases", "message"),
    [
        (
            case("x", "GET /things", status=200, extra="request_body = {}\n"),
            "Only HTTP cases for POST",
        ),
        (
            case(
                "x",
                "DELETE /things/{id}",
                status=204,
                extra='path_parameters = { id = "1" }\nrequest_body = 1\n',
            ),
            "Only HTTP cases for POST",
        ),
        (
            case(
                "x",
                "POST /things",
                status=201,
                extra="request_body = { when = 1979-05-27 }\n",
            ),
            "finite numbers only",
        ),
        (
            case(
                "x",
                "POST /things",
                status=201,
                extra=f'request_body = {{ blob = "{"x" * 70000}" }}\n',
            ),
            "exceeds 64 KiB",
        ),
        (
            case(
                "x",
                "POST /things",
                status=201,
                extra='request_body = { a = { from_case = "x" } }\n',
            ),
            "JSON pointer",
        ),
    ],
)
def test_invalid_request_bodies_are_rejected(tmp_path, cases, message):
    with pytest.raises(InputError, match=message):
        PlanConfig.load(write(tmp_path, plan_text("http://127.0.0.1:9", cases)))


def test_unsupported_methods_and_statuses_are_skipped(tmp_path, contract):
    cases = case(
        "head",
        "HEAD /things/{id}",
        status=200,
        extra='path_parameters = { id = "1" }\n',
    ) + case("negative", "POST /things", status=400, extra="request_body = {}\n")
    config = PlanConfig.load(write(tmp_path, plan_text("http://127.0.0.1:9", cases)))
    plan = build_plan(Contract.load(contract).inventory(), config, allows_writes=True)
    reasons = {c.name: c.reason for op in plan.operations for c in op.cases}
    assert reasons == {
        "head": "http_method_unsupported",
        "negative": "http_requires_positive_status",
    }


def test_target_admits_bodies_only_for_allowed_writes():
    open_target = Target.load(
        {
            "authorized": True,
            "origin": "http://127.0.0.1:9",
            "path_prefix": "/things",
            "allow_writes": True,
        }
    )
    closed = Target.load(
        {"authorized": True, "origin": "http://127.0.0.1:9", "path_prefix": "/things"}
    )
    url = "http://127.0.0.1:9/things"
    body = b'{"a":1}'
    json_headers = {"Content-Type": "application/json"}
    assert open_target.permits_request(
        httpx.Request("POST", url, content=body, headers=json_headers)
    )
    assert not closed.permits_request(
        httpx.Request("POST", url, content=body, headers=json_headers)
    )
    assert not open_target.permits_request(
        httpx.Request("GET", url, content=body, headers=json_headers)
    )
    assert not open_target.permits_request(
        httpx.Request("DELETE", url, content=body, headers=json_headers)
    )
    assert not open_target.permits_request(
        httpx.Request("POST", url, content=body, headers={"Content-Type": "text/plain"})
    )
    assert not open_target.permits_request(
        httpx.Request("POST", url, content=b"x" * 70000, headers=json_headers)
    )
    assert not open_target.permits_request(httpx.Request("OPTIONS", url))
    with pytest.raises(InputError, match="allow_writes"):
        Target.load(
            {
                "authorized": True,
                "origin": "http://127.0.0.1:9",
                "path_prefix": "/",
                "allow_writes": "yes",
            }
        )


HEADER_PROFILE = (
    '[auth_profiles.member]\nheader = "X-Api-Key"\nheader_env = "ENDNEXT_W_TOKEN"\n'
)
COOKIE_PROFILE = (
    '[auth_profiles.member]\ncookie = "sessionid"\ncookie_env = "ENDNEXT_W_TOKEN"\n'
)


@pytest.mark.parametrize(
    ("profile", "header", "expected"),
    [
        (HEADER_PROFILE, "X-Api-Key", TOKEN),
        (COOKIE_PROFILE, "Cookie", f"sessionid={TOKEN}"),
    ],
)
def test_header_and_cookie_profiles_send_their_secret(
    tmp_path, contract, monkeypatch, profile, header, expected
):
    monkeypatch.setenv("ENDNEXT_W_TOKEN", TOKEN)
    with server(store) as (origin, seen):
        plan = write(
            tmp_path,
            plan_text(
                origin, case("list", "GET /things", status=200), profiles=profile
            ),
        )
        result = scan(contract, plan)
    assert seen[0]["headers"][header] == expected
    assert "Authorization" not in seen[0]["headers"]
    assert outcomes(result)["list"]["auth_profile"] == "member"
    assert TOKEN not in result.stdout + result.stderr


def test_unsafe_header_values_are_not_sent(tmp_path, contract, monkeypatch):
    monkeypatch.setenv("ENDNEXT_W_TOKEN", "bad value;\r\nX-Injected: 1")
    with server(store) as (origin, seen):
        plan = write(
            tmp_path,
            plan_text(
                origin, case("list", "GET /things", status=200), profiles=HEADER_PROFILE
            ),
        )
        result = scan(contract, plan)
    assert seen == []
    assert outcomes(result)["list"]["reason"] == "auth_credential_invalid"


@pytest.mark.parametrize(
    ("profile", "message"),
    [
        (
            '[auth_profiles.member]\nheader = "Authorization"\nheader_env = "X"\n',
            "does not set itself",
        ),
        (
            '[auth_profiles.member]\nheader = "bad header"\nheader_env = "X"\n',
            "valid header name",
        ),
        (
            '[auth_profiles.member]\nbearer_env = "X"\nheader = "X-Key"\n',
            "is incomplete",
        ),
        (
            '[auth_profiles.member.oauth2]\ntoken_url = "http://auth.example.test/token"\nclient_id_env = "A"\nclient_secret_env = "B"\n',
            "HTTP on a loopback address",
        ),
        (
            '[auth_profiles.member.oauth2]\ntoken_url = "https://auth.example.test/token"\nclient_id_env = "A"\n',
            "client_secret_env",
        ),
    ],
)
def test_invalid_profiles_are_rejected(tmp_path, profile, message):
    with pytest.raises(InputError, match=message):
        PlanConfig.load(
            write(
                tmp_path,
                plan_text(
                    "http://127.0.0.1:9",
                    case("list", "GET /things", status=200),
                    profiles=profile,
                ),
            )
        )


def oauth_profile(token_origin):
    return (
        "[auth_profiles.service.oauth2]\n"
        f'token_url = "{token_origin}/realms/test/token"\n'
        'client_id_env = "ENDNEXT_W_CLIENT"\nclient_secret_env = "ENDNEXT_W_SECRET"\n'
        'scope = "things:read things:write"\n'
    )


def token_endpoint(status=200, payload=None):
    calls = []

    def handler(method, path, body, headers):
        calls.append(
            (method, path, parse_qs(body.decode()), headers.get("Authorization"))
        )
        return status, payload if payload is not None else {
            "access_token": ACCESS,
            "token_type": "Bearer",
        }

    return handler, calls


def test_oauth_client_credentials_fetch_one_token_per_run(
    tmp_path, contract, monkeypatch
):
    monkeypatch.setenv("ENDNEXT_W_CLIENT", "endnext-client")
    monkeypatch.setenv("ENDNEXT_W_SECRET", SECRET)
    handler, calls = token_endpoint()

    def echoing(method, path, body, headers):
        return 200, [
            {"uuid": UUID, "name": "box", "echo": headers.get("Authorization")}
        ]

    directory = tmp_path / "captured"
    with server(handler) as (token_origin, _), server(echoing) as (origin, seen):
        cases = case("one", "GET /things", status=200, profile="service")
        cases += case("two", "GET /things", status=200, profile="service")
        plan = write(
            tmp_path, plan_text(origin, cases, profiles=oauth_profile(token_origin))
        )
        result = run_cli(
            "scan",
            contract,
            plan,
            "--format",
            "json",
            "--allow-credential",
            "service",
            "ENDNEXT_W_SECRET",
            token_origin,
            "--save-fixtures",
            directory,
        )
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(calls) == 1
    method, path, form, authorization = calls[0]
    assert (method, path) == ("POST", "/realms/test/token")
    assert form == {
        "grant_type": ["client_credentials"],
        "scope": ["things:read things:write"],
    }
    assert (
        base64.b64decode(authorization.split()[1]).decode()
        == f"endnext-client:{SECRET}"
    )
    assert [item["headers"]["Authorization"] for item in seen] == [
        f"Bearer {ACCESS}"
    ] * 2
    for text in (
        result.stdout,
        result.stderr,
        *(p.read_text() for p in directory.iterdir()),
    ):
        assert ACCESS not in text and SECRET not in text
    assert "[redacted-credential]" in (directory / "one.json").read_text()


@pytest.mark.parametrize(
    ("status", "payload"),
    [
        (401, {"error": "invalid_client"}),
        (200, {"access_token": ACCESS, "token_type": "mac"}),
        (200, {"token_type": "Bearer"}),
        (200, {"access_token": "bad token", "token_type": "Bearer"}),
    ],
)
def test_failed_token_requests_are_errors(
    tmp_path, contract, monkeypatch, status, payload
):
    monkeypatch.setenv("ENDNEXT_W_CLIENT", "endnext-client")
    monkeypatch.setenv("ENDNEXT_W_SECRET", SECRET)
    handler, _calls = token_endpoint(status, payload)
    with server(handler) as (token_origin, _), server(store) as (origin, seen):
        plan = write(
            tmp_path,
            plan_text(
                origin,
                case("one", "GET /things", status=200, profile="service"),
                profiles=oauth_profile(token_origin),
            ),
        )
        result = run_cli(
            "scan",
            contract,
            plan,
            "--format",
            "json",
            "--allow-credential",
            "service",
            "ENDNEXT_W_SECRET",
            token_origin,
        )
    assert seen == []
    assert result.returncode == 2
    assert outcomes(result)["one"]["reason"] == "auth_token_request_failed"


def test_oauth_grant_names_the_token_origin(tmp_path, contract, monkeypatch):
    monkeypatch.setenv("ENDNEXT_W_SECRET", SECRET)
    plan = write(
        tmp_path,
        plan_text(
            "http://127.0.0.1:9",
            case("one", "GET /things", status=200, profile="service"),
            profiles=oauth_profile("http://127.0.0.1:7"),
        ),
    )
    result = run_cli(
        "scan",
        contract,
        plan,
        "--allow-credential",
        "service",
        "ENDNEXT_W_SECRET",
        "http://127.0.0.1:9",
    )
    assert result.returncode == 2
    assert (
        "--allow-credential service ENDNEXT_W_SECRET http://127.0.0.1:7"
        in result.stderr
    )


def test_distinct_causes_survive_long_lists(tmp_path, contract):
    items = [{"uuid": UUID.replace("-", ""), "name": "box"} for _ in range(120)]
    items[110]["label"] = None
    fixture = write_json(
        tmp_path / "list.json",
        {
            "case": "list",
            "method": "GET",
            "path_template": "/things",
            "status": 200,
            "media_type": "application/json",
            "body": items,
        },
    )
    result = run_cli("check", contract, fixture, "--format", "json", offline=True)
    failed = [
        item
        for item in json.loads(result.stdout)["assertions"]
        if item["verdict"] == "FAIL"
    ]
    assert len(failed) == 32
    assert "/110/label" in {item["field"] for item in failed}
    assert sum(item.get("truncated", False) for item in failed) == 1
