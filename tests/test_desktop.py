"""Local GUI service, case planning, evidence and process boundary regression tests."""

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import httpx
import pytest

from endnext.httpx_adapter import capture_response
from endnext.inputs import InputError
from endnext_desktop.server import Server
from endnext_desktop.workspace import Workspace

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX desktop transport")


@contextmanager
def listening(handler):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def until(predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.04)
    pytest.fail("The local operation did not complete in time.")


@pytest.fixture
def desk(tmp_path):
    workspace = Workspace(tmp_path)
    try:
        yield workspace
    finally:
        workspace.close()


@pytest.fixture
def demo():
    contract = json.loads((EXAMPLES / "items.openapi.json").read_text())
    base_operation = contract["paths"]["/items/{id}"]["get"]
    normal = {"responses": base_operation["responses"]}
    contract["paths"].update(
        {
            "/ready": {"get": normal},
            "/slow": {"get": normal},
            "/capture": {"post": normal},
            "/dependency": {"get": normal},
            "/verify-dependency": {"get": normal},
            "/protected": {
                "get": {
                    **normal,
                    "security": [{"bearer": []}],
                }
            },
            "/search": {
                "get": {
                    **normal,
                    "parameters": [
                        {
                            "in": "query",
                            "name": "query",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ],
                }
            },
        }
    )
    contract["components"]["securitySchemes"] = {
        "bearer": {"type": "http", "scheme": "bearer"}
    }
    state = {"proxy": "", "requests": []}

    class Demo(BaseHTTPRequestHandler):
        def do_GET(self):
            state["requests"].append(self.path)
            code, media, content = 200, "application/json", ""
            if self.path == "/openapi.json":
                content = json.dumps(contract)
            elif self.path == "/docs":
                media, content = (
                    "text/html",
                    "<html><script>SwaggerUIBundle({url: '/openapi.json'})</script></html>",
                )
            elif self.path == "/slow":
                time.sleep(2)
                content = '{"quantity":1}'
            elif self.path == "/protected":
                if (
                    self.headers.get("Authorization")
                    != "Bearer desktop-synthetic-secret"
                ):
                    code = 401
                content = '{"quantity":1}'
            elif self.path == "/verify-dependency":
                from endnext.resilience import demo_client

                with httpx.Client(base_url=state["proxy"], trust_env=False) as client:
                    code = demo_client(client, attempts=3) or 502
                content = '{"quantity":1}'
            elif self.path in {"/ready", "/dependency", "/items/sample"}:
                content = '{"quantity":1}'
            else:
                code = 404
            try:
                self.send_response(code)
                self.send_header("Content-Type", media)
                self.end_headers()
                self.wfile.write(content.encode())
            except OSError:
                pass

        def log_message(self, *_):
            pass

    with listening(Demo) as origin:
        yield origin, state


def project_actions(desk, project):
    return lambda action, **data: desk.dispatch(
        f"/api/{action}", {"project": project, **data}
    )


def live(call, cases, **kwargs):
    plan = call("plan", kind="scan", cases=cases)
    run = call(
        "run",
        kind="scan",
        cases=cases,
        authorized=True,
        ticket=plan["ticket"],
        **kwargs,
    )
    return plan, run


def finish(call, run):
    def ready():
        current = next(item for item in call("history") if item["id"] == run["id"])
        return current if current["state"] not in {"running", "cancelling"} else None

    return until(ready)


def test_launcher_reuses_instance_and_can_quit(tmp_path):
    args = [sys.executable, "-I", "-m", "endnext_desktop"]
    env = os.environ | {"ENDNEXT_DATA_DIR": str(tmp_path), "ENDNEXT_NO_BROWSER": "1"}
    marker = tmp_path / "instance.lock"
    with subprocess.Popen(args, env=env, cwd=tmp_path) as desktop:

        def started():
            exit_code = desktop.poll()
            if exit_code is not None:
                pytest.fail(f"Desktop exited before publishing its port ({exit_code}).")
            return marker.is_file() and marker.read_text()

        try:
            port = until(started, timeout=30)
            assert (
                subprocess.run(args, env=env, check=False, timeout=15).returncode == 0
            )
            assert marker.read_text() == port
            assert (
                subprocess.run(
                    [*args, "--quit"], env=env, check=False, timeout=15
                ).returncode
                == 0
            )
            assert desktop.wait(timeout=5) == 0
            assert marker.read_text() == ""
        finally:
            if desktop.poll() is None:
                desktop.terminate()


def test_loopback_session_host_origin_and_closed_asset_paths(desk, monkeypatch):
    def reject_lookup(host):
        pytest.fail(f"The desktop listener tried to resolve {host}.")

    with monkeypatch.context() as startup:
        startup.setattr(socket, "getfqdn", reject_lookup)
        server = Server(desk)
    with server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            with httpx.Client(base_url=server.origin, trust_env=False) as client:
                root = client.get("/")
                assert root.status_code == 200 and server.token in root.text
                assert (
                    "frame-ancestors 'none'" in root.headers["content-security-policy"]
                )
                assert (
                    client.get("/", headers={"Host": "example.test"}).status_code == 403
                )
                assert client.get("/api/projects").status_code == 404
                headers = {"Origin": server.origin, "X-EndNext-Session": server.token}
                assert client.post("/api/projects", json={}).status_code == 403
                assert (
                    client.post(
                        "/api/projects",
                        json={},
                        headers={**headers, "Origin": "https://example.test"},
                    ).status_code
                    == 403
                )
                assert (
                    client.post(
                        "/api/projects",
                        json={},
                        headers={**headers, "Sec-Fetch-Site": "cross-site"},
                    ).status_code
                    == 403
                )
                assert (
                    client.post("/api/projects", json={}, headers=headers).json() == []
                )
        finally:
            server.shutdown()
            thread.join()


def test_live_preflight_budget_cancel_and_scoped_credentials(desk, demo):
    origin, observations = demo
    project = desk.dispatch("/api/connect", {"address": origin + "/docs"})
    call = project_actions(desk, project["id"])
    names = {
        entry["operation"]: name for name, entry in call("project")["cases"].items()
    }
    ready, protected, slow, search = (
        names[f"GET /{name}"] for name in ["ready", "protected", "slow", "search"]
    )
    with pytest.raises(InputError, match="Review the live plan"):
        call("run", kind="scan", cases=[ready], authorized=True)
    plan = call("plan", kind="scan", cases=[ready])
    call("settings", budget=0)
    with pytest.raises(InputError, match="plan changed"):
        call("run", kind="scan", cases=[ready], authorized=True, ticket=plan["ticket"])
    plan, run = live(call, [ready, search])
    assert plan["requests_planned"] == 0
    assert finish(call, run)["exit_code"] == 2
    report = call("review", run=run["id"])["raw"]
    assert {item["reason"] for item in report["cases"]} == {
        "request_budget_exhausted",
        "required_query_parameters_missing",
    }

    call("settings", budget=20, profile="test", credential="")
    call(
        "case",
        case={
            "name": protected,
            "operation": "GET /protected",
            "source": "http",
            "auth_profile": "test",
            "expected_access": "allow",
        },
    )
    _, absent = live(call, [protected])
    assert finish(call, absent)["exit_code"] == 2
    assert call("review", run=absent["id"])["raw"]["requests_sent"] == 0
    assert "/protected" not in observations["requests"]
    call("settings", profile="test", credential="desktop-synthetic-secret")
    assert call("project")["session_profiles"] == ["test"]
    plan, granted = live(call, [protected])
    assert finish(call, granted)["exit_code"] == 0
    repeated = call(
        "run", kind="scan", cases=[protected], authorized=True, ticket=plan["ticket"]
    )
    assert repeated["id"] == granted["id"]
    serialized = json.dumps(call("review", run=granted["id"]))
    assert "desktop-synthetic-secret" not in serialized
    assert observations["requests"].count("/protected") == 1
    for path in desk.root.glob("projects.sqlite3*"):
        assert b"desktop-synthetic-secret" not in path.read_bytes()

    _, cancelled = live(call, [ready, slow])
    progress = desk.work / cancelled["id"] / "progress.json"
    until(progress.exists)
    call("cancel", run=cancelled["id"])
    assert finish(call, cancelled)["state"] == "cancelled"
    partial = call("review", run=cancelled["id"])["raw"]
    assert [item["case"] for item in partial["cases"]] == [ready]


def test_offline_post_capture_mixed_export_baseline_and_expiration(
    desk, demo, tmp_path
):
    origin, observations = demo
    project = desk.dispatch("/api/connect", {"address": origin + "/openapi.json"})
    call = project_actions(desk, project["id"])
    target = tmp_path / "captured.json"
    capture_response(
        httpx.Response(
            200, json={"quantity": 8}, headers={"Set-Cookie": "secret-value"}
        ),
        case="captured-post",
        method="POST",
        path_template="/capture",
        expected_status=200,
    ).save_fixture(target)
    content = target.read_text()
    assert "secret-value" not in content
    with pytest.raises(InputError, match="Confirm saving"):
        call("capture", document=content, consent=False)
    call("capture", document=content, consent=True)
    assert "/capture" not in observations["requests"]
    call(
        "case",
        case={"name": "missing", "operation": "POST /capture", "source": "fixture"},
    )
    scan = call("run", kind="suite", cases=["captured-post", "missing"])
    assert finish(call, scan)["exit_code"] == 2
    evidence = call("review", run=scan["id"])["raw"]
    assert evidence["counts"]["PASS"] == 4
    assert evidence["counts"]["INCONCLUSIVE"] == 1
    assert any(item["incomplete"] for item in evidence["coverage"]["operations"])
    call(
        "capture",
        document=content.replace('"captured-post"', '"second-post"'),
        consent=True,
    )
    full = call("run", kind="suite", cases=["captured-post", "second-post"])
    assert finish(call, full)["exit_code"] == 0
    call("settings", baseline=full["id"])
    changed = json.loads(content)
    changed["body"]["quantity"] = "eight"
    call("capture", document=json.dumps(changed), consent=True)
    current = call("run", kind="suite", cases=["captured-post"])
    assert finish(call, current)["exit_code"] == 1
    comparison = call("review", run=current["id"])["model"]["comparison"]
    failure = next(
        entry
        for entry in comparison["changes"]
        if entry["change"]["kind"] == "new_failure"
    )
    assert failure["current"]["assertion"]["field"] == "/quantity"
    assert comparison["diff"]["counts"]["unverified"] > 0
    fingerprint = failure["change"]["current"]["fingerprint"]
    for expiry, status in [("2090-01-01", "active"), ("2000-01-01", "expired")]:
        call(
            "exception",
            fingerprint=fingerprint,
            reason="Synthetic test exception",
            expires_on=expiry,
        )
        changes = call("review", run=current["id"])["model"]["comparison"]["changes"]
        assert (
            next(
                item["change"]["exception"]["status"]
                for item in changes
                if item["change"]["exception"]
            )
            == status
        )
    exported = call("offline-export")["text"]
    assert call("offline-import", document=exported, format="json")["imported"] == 3
    assert (
        "baseline" in call("export", run=current["id"], format="html")["text"].lower()
    )


def test_reference_search_skips_incompatible_case_identity(desk, demo):
    origin, _ = demo
    project = desk.dispatch("/api/connect", {"address": origin + "/openapi.json"})
    call = project_actions(desk, project["id"])

    def run_capture(method, path):
        name = "same-selection"
        call(
            "capture",
            consent=True,
            document=json.dumps(
                {
                    "case": name,
                    "method": method,
                    "path_template": path,
                    "status": 200,
                    "expected_status": 200,
                    "media_type": "application/json",
                    "body": {"quantity": 8},
                }
            ),
        )
        run = call("run", kind="suite", cases=[name])
        assert finish(call, run)["exit_code"] == 0
        return run["id"]

    reference = run_capture("POST", "/capture")
    incompatible = run_capture("GET", "/ready")
    assert call("reference-suggestion", run=incompatible) == {"compared": 0}
    current = run_capture("POST", "/capture")
    suggestion = call("reference-suggestion", run=current)
    assert suggestion["candidate"]["id"] == reference
    assert suggestion["compared"] == 4
    assert call("project")["project"]["baseline"] == ""
    call("settings", baseline=reference)
    assert (
        call("review", run=current)["model"]["comparison"]["diff"]["compared_checks"]
        == 4
    )


def test_recent_retains_failure_until_the_same_check_passes(desk, demo):
    origin, _ = demo
    project = desk.dispatch("/api/connect", {"address": origin + "/openapi.json"})
    call = project_actions(desk, project["id"])

    def run_capture(path, quantity, exit_code):
        name = path.removeprefix("/")
        call(
            "capture",
            consent=True,
            document=json.dumps(
                {
                    "case": name,
                    "method": "GET",
                    "path_template": path,
                    "status": 200,
                    "expected_status": 200,
                    "media_type": "application/json",
                    "body": {"quantity": quantity},
                }
            ),
        )
        run = call("run", kind="suite", cases=[name])
        assert finish(call, run)["exit_code"] == exit_code
        return run["id"]

    def home():
        return desk.dispatch("/api/projects", {})[0]

    run_capture("/ready", 1, 0)
    assert home()["change"] is None
    failure = run_capture("/ready", "broken", 1)
    change = home()["change"]
    assert (
        change["run"],
        change["field"],
        change["verdict"],
        change["unverified"],
    ) == (
        failure,
        "/quantity",
        "FAIL",
        False,
    )
    different = run_capture("/dependency", 2, 0)
    assert home()["recent"]["id"] == different
    assert home()["change"] == {**change, "unverified": True}
    assert call("review", run=home()["change"]["run"])["answer"]["outcome"] == "FAIL"
    unrelated_failure = run_capture("/dependency", "broken separately", 1)
    assert home()["change"]["run"] == unrelated_failure
    assert [entry["run"] for entry in home()["previous_unverified"]] == [failure]
    resolved = run_capture("/ready", 3, 0)
    change = home()["change"]
    assert (
        change["run"],
        change["field"],
        change["verdict"],
        change["unverified"],
    ) == (
        resolved,
        "/quantity",
        "PASS",
        False,
    )
    assert [entry["run"] for entry in home()["previous_unverified"]] == [
        unrelated_failure
    ]

    with desk.db:
        desk.db.execute("DROP TABLE recent_findings")
        desk.db.execute("PRAGMA user_version=1")
    reopened = Workspace(desk.root)
    try:
        assert reopened.dispatch("/api/projects", {})[0]["change"] == change
    finally:
        reopened.close()


def test_har_preview_resolves_ambiguity_and_keeps_private_data_out(desk):
    contract = json.loads((EXAMPLES / "items.openapi.json").read_text())
    response = contract["paths"]["/items/{id}"]["get"]["responses"]
    for template, name in [
        ("/records/{id}/details", "id"),
        ("/records/archive/{kind}", "kind"),
    ]:
        contract["paths"][template] = {
            "get": {
                "responses": response,
                "parameters": [
                    {
                        "name": name,
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
            }
        }
    project = desk.dispatch("/api/connect", {"document": json.dumps(contract)})
    call = project_actions(desk, project["id"])
    archive = json.loads((EXAMPLES / "items.har").read_text())
    entries = archive["log"]["entries"]
    entries[0]["request"].update(
        url="https://alice:private-credential@example.test/items/private-item?access_token=secret-query"
    )
    entries[0]["response"]["headers"] = [
        {"name": "Set-Cookie", "value": "private-cookie"}
    ]
    entries.append(
        {
            "request": {
                "method": "GET",
                "url": "https://example.test/records/archive/details",
            },
            "response": {
                "status": 200,
                "content": {
                    "mimeType": "application/json",
                    "text": '{"quantity":7,"password":"private-body"}',
                },
            },
        }
    )
    document = json.dumps(archive)
    with pytest.raises(InputError, match="HAR file"):
        call("har-preview", document="{")
    preview = call("har-preview", document=document)
    assert [item["status"] for item in preview["exchanges"]] == [200, None, 200]
    assert preview["exchanges"][2]["withheld"]
    assert preview["exchanges"][2]["operations"] == [
        "GET /records/archive/{kind}",
        "GET /records/{id}/details",
    ]
    assert call("project")["cases"] == {}
    with pytest.raises(InputError, match="confirm"):
        call("har-import", document=document, ticket=preview["ticket"])
    with pytest.raises(InputError, match="proposed operations"):
        call(
            "har-import",
            document=document,
            ticket=preview["ticket"],
            consent=True,
            choices={"3": "GET /missing"},
        )
    assert call("project")["cases"] == {}
    choice = {"3": "GET /records/{id}/details"}
    saved = call(
        "har-import",
        document=document,
        ticket=preview["ticket"],
        consent=True,
        choices=choice,
    )
    assert saved == {"imported": 3}
    assert call(
        "har-import",
        document=document,
        ticket=preview["ticket"],
        consent=True,
        choices=choice,
    ) == {"imported": 0}
    cases = sorted(call("project")["cases"])
    run = call("run", kind="suite", cases=cases)
    assert finish(call, run)["exit_code"] == 2
    result = call("review", run=run["id"])
    assert result["raw"]["counts"]["PASS"] == 5
    assert result["raw"]["counts"]["INCONCLUSIVE"] == 2
    assert (
        result["raw"]["cases"][0]["observation"]["acquired_at"]
        == "2026-03-10T09:30:00.025000+00:00"
    )
    bundle = call("offline-export")["text"]
    assert not any(
        secret in bundle
        for secret in [
            "private-credential",
            "private-item",
            "secret-query",
            "private-cookie",
            "private-body",
        ]
    )
    reopened = Workspace(desk.root)
    try:
        reopened_call = project_actions(reopened, project["id"])
        assert sorted(reopened_call("project")["cases"]) == cases
        assert reopened_call("review", run=run["id"])["raw"] == result["raw"]
    finally:
        reopened.close()


def test_postman_import_uses_saved_examples_and_leaves_request_only_cases_incomplete(
    desk,
):
    project = desk.dispatch(
        "/api/connect", {"document": (EXAMPLES / "items.openapi.json").read_text()}
    )
    call = project_actions(desk, project["id"])
    example = json.loads((EXAMPLES / "items.postman_collection.json").read_text())
    item = example["item"][0]["item"][0]
    item["event"] = [
        {"listen": "prerequest", "script": {"exec": ["throw Error('script-marker')"]}}
    ]
    item["request"]["auth"] = {
        "type": "bearer",
        "bearer": [{"key": "token", "value": "private-credential"}],
    }
    item["response"][0]["originalRequest"] = {
        "method": "GET",
        "url": "https://example.test/items/from-example",
    }
    item["request"]["method"] = "POST"
    document = json.dumps(example)
    with pytest.raises(InputError, match="collection"):
        call("postman-preview", document='{"item": []}')
    preview = call("postman-preview", document=document)
    assert [row["status"] for row in preview["exchanges"]] == [200, None]
    assert all(row["operations"] == ["GET /items/{id}"] for row in preview["exchanges"])
    assert not call("project")["cases"]
    assert call(
        "postman-import", document=document, ticket=preview["ticket"], consent=True
    ) == {"imported": 2}
    cases = sorted(call("project")["cases"])
    run = call("run", kind="suite", cases=cases)
    assert finish(call, run)["exit_code"] == 2
    counts = call("review", run=run["id"])["raw"]["counts"]
    assert (counts["PASS"], counts["INCONCLUSIVE"]) == (3, 1)
    exported = call("offline-export")["text"]
    assert not any(
        private in exported
        for private in ["script-marker", "private-credential", "from-example"]
    )
    reopened = Workspace(desk.root)
    try:
        assert (
            sorted(project_actions(reopened, project["id"])("project")["cases"])
            == cases
        )
    finally:
        reopened.close()


@pytest.mark.parametrize("kind", ["har", "postman"])
def test_traffic_reimport_updates_the_same_case(desk, kind, monkeypatch):
    contract = (EXAMPLES / "items.openapi.json").read_text()
    project = desk.dispatch("/api/connect", {"document": contract})
    call = project_actions(desk, project["id"])
    filename = "items.har" if kind == "har" else "items.postman_collection.json"
    original = (EXAMPLES / filename).read_text()
    data = json.loads(original)
    rows = data["log"]["entries"] if kind == "har" else data["item"][0]["item"]

    def preview(document):
        return call(f"{kind}-preview", document=document)

    def save(document, assignments=None, **options):
        return call(
            f"{kind}-import",
            document=document,
            consent=True,
            ticket=preview(document)["ticket"],
            assignments=assignments or {},
            **options,
        )

    token = preview(original)["ticket"]
    with monkeypatch.context() as limited:
        limited.setattr("endnext_desktop.workspace.MAX_CASES", 1)
        with pytest.raises(InputError, match="256-case limit"):
            call(f"{kind}-import", document=original, consent=True, ticket=token)
    assert call("project")["cases"] == {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: call(
                    f"{kind}-import", document=original, consent=True, ticket=token
                ),
                range(2),
            )
        )
    assert sorted(result["imported"] for result in results) == [0, 2]
    names = sorted(call("project")["cases"])
    assert names == [f"{kind}-case-1", f"{kind}-case-2"]
    assert save(original)["imported"] == 0
    assert save(json.dumps(data, sort_keys=True))["imported"] == 0
    rows.reverse()
    modified = json.dumps(data)
    assert save(modified)["imported"] == 0
    with pytest.raises(InputError, match="confirm"):
        call(f"{kind}-import", document=modified, ticket=token, consent=True)
    assert sorted(call("project")["cases"]) == names

    def suite(expected):
        run = call("run", kind="suite", cases=names)
        assert finish(call, run)["exit_code"] == expected
        return run["id"]

    baseline = suite(2)
    call("settings", baseline=baseline)
    if kind == "har":
        rows[1]["response"]["content"]["text"] = '{"quantity":"bad"}'
    else:
        rows[1]["response"][0]["body"] = '{"quantity":"bad"}'
    changed = json.dumps(data)
    option = preview(changed)["exchanges"][1]["cases"]["GET /items/{id}"]
    assert option == {"candidates": names, "unchanged": ""}
    with pytest.raises(InputError, match="different proposed case"):
        save(changed, {"1": "new", "2": "update:unavailable"})
    assert sorted(call("project")["cases"]) == names
    with pytest.raises(InputError, match="before assigning"):
        save(changed, {"1": "new"}, choices={"1": ""})
    assert save(changed, {"2": f"update:{names[0]}"})["imported"] == 1
    assert sorted(call("project")["cases"]) == names
    failed = suite(1)
    comparison = call("review", run=failed)["model"]["comparison"]["diff"]
    (failure,) = [
        item for item in comparison["changes"] if item["kind"] == "new_failure"
    ]
    assert failure["check"]["case"] == names[0]
    assert failure["current"]["field"] == "/quantity"
    assert call("project")["project"]["baseline"] == baseline
    call("settings", baseline=failed)
    assert save(original, {"1": f"update:{names[0]}", "2": "skip"})["imported"] == 1
    resolved = call("review", run=suite(2))["model"]["comparison"]["diff"]
    assert resolved["counts"]["resolved_failure"] == 1
    assert sorted(call("project")["cases"]) == names
    assert "traffic_sources" not in call("project")["project"]
    assert "original_digest" not in call("offline-export")["text"]


def test_reformatted_legacy_captures_need_an_explicit_choice(desk):
    project = desk.dispatch(
        "/api/connect", {"document": (EXAMPLES / "items.openapi.json").read_text()}
    )
    call = project_actions(desk, project["id"])
    original = (EXAMPLES / "items.har").read_text()
    digest = hashlib.sha256(original.encode()).hexdigest()[:12]
    fixture = json.loads((EXAMPLES / "item-pass.json").read_text())
    names = [f"har-{digest}-1", "har-000000000000-1"]
    for name in names:
        call("capture", document=json.dumps({**fixture, "case": name}), consent=True)
    data = json.loads(original)
    data["log"]["entries"].pop()
    reformatted = json.dumps(data)
    preview = call("har-preview", document=reformatted)
    proposed = preview["exchanges"][0]["cases"]["GET /items/{id}"]
    assert proposed == {"candidates": names, "unchanged": ""}
    args = {"ticket": preview["ticket"], "document": reformatted, "consent": True}
    assert (
        call("har-import", **args, assignments={"1": f"update:{names[0]}"})["imported"]
        == 1
    )
    assert sorted(call("project")["cases"]) == sorted(names)
    assert call("har-import", **args, assignments={"1": "new"})["imported"] == 0


def test_resilience_editor_seed_measurement_assessment_correlation(desk, demo):
    origin, observations = demo
    project = desk.dispatch("/api/connect", {"address": origin + "/openapi.json"})
    call = project_actions(desk, project["id"])
    template = (EXAMPLES / "resilience-template.toml").read_text()
    first = call(
        "resilience/generate", scenario=template, seed="9007199254740993", save=True
    )
    assert first == call(
        "resilience/generate", scenario=template, seed="9007199254740993"
    )
    inspected = call("resilience/inspect", scenario=template)
    assert inspected["template"] is True
    assert len(inspected["editor"]["steps"][0]["alternatives"]) == 2
    with pytest.raises(InputError, match="scenario name already exists"):
        call("resilience/scenario", scenario=first["text"], save=True, create=True)
    simulated = json.loads(
        call("resilience/simulate", scenario=first["text"], client="retry")["text"]
    )
    assert simulated["cases"][0]["source"] == "simulated_http"
    proxy = (EXAMPLES / "resilience-proxy.toml").read_text()
    call(
        "resilience/proxy-start",
        scenario=proxy,
        upstream=origin,
        authorized=True,
        port=0,
    )

    def ready():
        status = call("resilience/proxy-status")
        return status["events"][0] if status["events"] else None

    event = until(ready)
    observations["proxy"] = event["origin"]
    case = next(
        name
        for name, value in call("project")["cases"].items()
        if value["operation"] == "GET /verify-dependency"
    )
    _, run = live(call, [case], use_proxy=True)
    assert finish(call, run)["exit_code"] == 0
    with pytest.raises(InputError, match="different proxy run"):
        call(
            "resilience/proxy-link",
            observation='{"run_id":"00000000-0000-0000-0000-000000000000","status":200,"elapsed_ms":1}',
        )
    call("resilience/proxy-link", run=run["id"])
    until(lambda: not call("resilience/proxy-status")["running"])
    assessed = call("resilience/assess", scenario=proxy, run=run["id"])["text"]
    evidence = json.loads(assessed)
    assert evidence["dependency_attempts"] == 3 and evidence["final_status"] == 200
    with pytest.raises(InputError):
        call("resilience/assess", scenario=first["text"], run=run["id"])
    correlated = json.loads(
        call("resilience/correlate", run=run["id"], assessment=assessed)["text"]
    )
    assert correlated["kind"] == "scan_resilience_correlation"
    call("resilience/proxy-stop")
    port = int(event["origin"].rsplit(":", 1)[1])
    with socket.socket() as client:
        assert client.connect_ex(("127.0.0.1", port)) != 0

    failed_scenario = proxy.replace('outcome = "forward"', "outcome = 503")
    call(
        "resilience/proxy-start",
        scenario=failed_scenario,
        upstream=origin,
        authorized=True,
    )
    event = until(ready)
    observations["proxy"] = event["origin"]
    _, failed = live(call, [case], use_proxy=True)
    assert finish(call, failed)["exit_code"] == 1
    call("resilience/proxy-link", run=failed["id"])
    until(lambda: not call("resilience/proxy-status")["running"])
    result = call("resilience/assess", scenario=failed_scenario, run=failed["id"])
    assert json.loads(result["text"])["final_status"] == 503
    assert json.loads(result["text"])["counts"]["FAIL"]

    call("resilience/proxy-start", scenario=proxy, upstream=origin, authorized=True)
    event = until(ready)
    slow = next(
        name
        for name, value in call("project")["cases"].items()
        if value["operation"] == "GET /slow"
    )
    _, interrupted = live(call, [slow], use_proxy=True)
    until(lambda: "/slow" in observations["requests"])
    assert call("cancel", run=interrupted["id"]) == {"cancelled": True}
    call("resilience/proxy-stop")
    assert finish(call, interrupted)["state"] == "cancelled"
    with socket.socket() as client:
        assert (
            client.connect_ex(("127.0.0.1", int(event["origin"].rsplit(":", 1)[1])))
            != 0
        )


def test_discovery_prefixed_docs_refresh_offline_import_and_v1(desk):
    contract = json.loads((EXAMPLES / "items.openapi.json").read_text())
    contract["paths"] = {
        "/prefix" + path: item for path, item in contract["paths"].items()
    }
    status = {"version": "1.0"}

    class Service(BaseHTTPRequestHandler):
        def do_GET(self):
            response_type = "application/json"
            if self.path == "/prefix/guide":
                response_type = "text/html"
                data = (
                    "<html><script>SwaggerUIBundle({url:'schema.json'})</script></html>"
                )
            elif self.path == "/prefix/schema.json":
                contract["info"]["version"] = status["version"]
                data = json.dumps(contract)
            elif self.path == "/incompatible.json":
                data = json.dumps({**contract, "openapi": "3.2.0"})
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", response_type)
            self.end_headers()
            self.wfile.write(data.encode())

        def log_message(self, *_):
            pass

    with listening(Service) as origin:
        with pytest.raises(InputError, match="Only OpenAPI 3.0.x and 3.1.x"):
            desk.dispatch("/api/connect", {"address": origin + "/incompatible.json"})
        project = desk.dispatch("/api/connect", {"address": origin + "/prefix/guide"})
        assert project["schema_url"] == origin + "/prefix/schema.json"
        assert project["prefix"] == "/prefix"
        call = project_actions(desk, project["id"])
        with pytest.raises(InputError, match="Select between"):
            call("plan", kind="scan", cases=[])
        status["version"] = "2.0"
        fresh = call("refresh")
        assert fresh["review_digest"] == project["digest"]
        assert fresh["digest"] != project["digest"]
        call("settings", acknowledge=True)
        assert "review_digest" not in call("project")["project"]

    with pytest.raises(InputError, match="unreachable"):
        desk.dispatch("/api/connect", {"address": origin + "/prefix/schema.json"})

    corpus = EXAMPLES / "framework_corpus" / "fastapi"
    offline = desk.dispatch(
        "/api/connect", {"document": (corpus / "openapi.json").read_text()}
    )
    call = project_actions(desk, offline["id"])
    result = call(
        "offline-import",
        document=(corpus / "suite.toml").read_text(),
        format="toml",
        files={"item.json": (corpus / "item.json").read_text()},
    )
    cases = call("project")["cases"]
    assert result["imported"] == len(cases)
    attached = next(name for name, item in cases.items() if "fixture" in item)
    checked = call("run", kind="check", cases=[attached])
    assert finish(call, checked)["exit_code"] == 0
    assert call("review", run=checked["id"])["raw"]["schema_version"] == "2"
    v1 = {
        "schema_version": "1",
        "case": "legacy",
        "operation": {"method": "GET", "path_template": "/legacy"},
        "source": "imported_fixture",
        "assertions": [
            {
                "verdict": "PASS",
                "rule": "legacy",
                "expectation": "Observed",
                "reason": "Valid",
            }
        ],
    }
    baseline = call("import-report", document=json.dumps(v1))
    call("settings", baseline=baseline["id"])
    model = call("review", run=checked["id"])["model"]
    assert model["comparison"]["diff"]["compared_checks"] == 0
    assert model["comparison"]["baseline"]["coverage"] is None


def test_readonly_examples_and_report_do_not_create_projects_or_expose_raw_input(desk):
    for scenario, title in (
        ("regression", "New failure"),
        ("existing", "Existing failure"),
        ("incomplete", "Some checks still need evidence"),
    ):
        result = desk.dispatch("/api/example", {"scenario": scenario})
        assert result["answer"]["title"].startswith(title)
        assert result["cases"][0]["source"] == "imported_fixture"
    with pytest.raises(InputError, match="available example"):
        desk.dispatch("/api/example", {"scenario": "unknown"})
    document = {
        "schema_version": "1",
        "case": "one",
        "operation": {"method": "GET", "path_template": "/item"},
        "source": "imported_fixture",
        "verdict": "PASS",
        "rule": "response.body.schema",
        "reason": "Good.",
        "expectation": "integer",
        "raw_body": "private-value",
    }
    opened = desk.dispatch("/api/read-report", {"document": json.dumps(document)})
    assert opened["answer"]["title"] == "The recorded checks passed"
    assert "private-value" not in json.dumps(opened)
    assert desk.dispatch("/api/projects", {}) == []


@pytest.mark.parametrize(
    "verdict", ["PASS", "FAIL", "WARN", "SKIPPED", "INCONCLUSIVE", "ERROR"]
)
def test_share_summary_uses_typed_facts_for_each_outcome(desk, verdict):
    raw = {
        "schema_version": "1",
        "case": "synthetic",
        "operation": {"method": "GET", "path_template": "/items/{id}"},
        "source": "imported_fixture",
        "verdict": verdict,
        "rule": "response.body.schema",
        "expectation": "integer",
        "reason": "Bearer supplied-secret reflected-private-body",
        "field": "/quantity",
        "observed_type": "string",
        "observation": {"status": 200, "acquired_at": "2026-03-10T09:30:00Z"},
    }
    opened = desk.dispatch("/api/read-report", {"document": json.dumps(raw)})
    lines = opened["share"]["lines"]
    assert "Operation: GET /items/{id}" in lines
    assert "Field: /quantity" in lines
    assert "Expected: integer" in lines
    assert any(line.startswith("Observed: HTTP 200, JSON string") for line in lines)
    assert "Source: saved response" in lines
    assert opened["share"]["acquired_at"] == "2026-03-10T09:30:00+00:00"
    assert "supplied-secret" not in "\n".join(lines)
    assert "reflected-private-body" not in "\n".join(lines)
