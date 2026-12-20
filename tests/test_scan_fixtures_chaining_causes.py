"""Chained parameters, saved scan fixtures and findings grouped by cause."""

import json
import stat

import pytest
from test_check import run_cli, write_json
from test_real_api_usability import SECRET, THING, contract_document, thing
from test_scan import listener

from endnext.causes import describe, group_causes, worth_grouping
from endnext.contract import Contract
from endnext.evidence import Assertion, Operation
from endnext.inputs import InputError
from endnext.planner import PlanConfig, ResponseValue, build_plan
from endnext.reporting import ReportCase, SavedReport, render

TOKEN = "endnext-chain-sentinel.token"
ENV = "ENDNEXT_CHAIN_TOKEN"
LIST = "GET /things"


def list_document():
    document = contract_document()
    # A list endpoint without required query parameters, to chain from.
    document["paths"]["/things"]["get"]["parameters"] = []
    del document["paths"]["/things"]["parameters"]
    return document


@pytest.fixture
def contract(tmp_path):
    return write_json(tmp_path / "things.openapi.json", list_document())


def settings(origin, cases, budget=4):
    return (
        f"request_budget = {budget}\n"
        f'select = ["{LIST}", "GET {THING}"]\n'
        "[target]\nauthorized = true\n"
        f'origin = "{origin}"\npath_prefix = "/things"\n'
        f'[auth_profiles.member]\nbearer_env = "{ENV}"\n' + cases
    )


LIST_CASE = (
    '[[cases]]\nname = "things"\noperation = "GET /things"\nsource = "http"\n'
    'auth_profile = "member"\nexpected_status = 200\n'
)


def detail_case(name="thing", pointer="/0/uuid", source="things"):
    return (
        f'[[cases]]\nname = "{name}"\noperation = "GET {THING}"\nsource = "http"\n'
        'auth_profile = "member"\nexpected_status = 200\n'
        f'path_parameters = {{ id = {{ from_case = "{source}", pointer = "{pointer}" }} }}\n'
    )


def write_plan(tmp_path, body, name="plan.toml"):
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("pointer", "body", "value"),
    [
        ("/0/uuid", [{"uuid": "a"}], "a"),
        ("/items/1", {"items": [1, 2]}, 2),
        ("/a~1b/c~0d", {"a/b": {"c~d": "x"}}, "x"),
        ("", "whole", "whole"),
        ("/0/uuid", [], None),
        ("/missing", {}, None),
        ("/flag", {"flag": True}, None),
        ("/empty", {"empty": ""}, None),
        ("/nested", {"nested": {"a": 1}}, None),
        ("/x", "scalar", None),
        ("/-1", [1], None),
    ],
)
def test_response_values_follow_json_pointers(pointer, body, value):
    assert ResponseValue("source", pointer).resolve(body) == value


@pytest.mark.parametrize(
    ("cases", "message"),
    [
        (detail_case(source="unknown"), "Set from_case"),
        (LIST_CASE + detail_case(name="things2", source="things2"), "Set from_case"),
        (
            LIST_CASE.replace('source = "http"', 'source = "fixture"')
            .replace('auth_profile = "member"\n', "")
            .replace("expected_status = 200\n", 'fixture = "x.json"\n')
            + detail_case(),
            "Set from_case",
        ),
        (
            detail_case(name="a", source="b") + detail_case(name="b", source="a"),
            "Remove the cycle",
        ),
        (
            LIST_CASE
            + '[[cases]]\nname = "x"\noperation = "GET /things/{id}"\nsource = "http"\n'
            'expected_status = 200\npath_parameters = { id = { from_case = "things" } }\n',
            "JSON pointer",
        ),
        (
            LIST_CASE
            + '[[cases]]\nname = "x"\noperation = "GET /things/{id}"\nsource = "http"\n'
            'expected_status = 200\npath_parameters = { id = { from_case = "things", pointer = "no-slash" } }\n',
            "JSON pointer",
        ),
    ],
)
def test_invalid_response_values_are_rejected(tmp_path, cases, message):
    with pytest.raises(InputError, match=message):
        PlanConfig.load(write_plan(tmp_path, settings("http://127.0.0.1:9", cases)))


def test_plan_runs_sources_first_and_skips_dependents_of_skipped_cases(
    tmp_path, contract
):
    inventory = Contract.load(contract).inventory()
    config = PlanConfig.load(
        write_plan(
            tmp_path,
            settings("http://127.0.0.1:9", detail_case(name="a-detail") + LIST_CASE),
        )
    )
    plan = build_plan(inventory, config)
    assert plan.execution_order.index("things") < plan.execution_order.index("a-detail")
    assert plan.requests_planned == 2
    unselected = PlanConfig.load(
        write_plan(
            tmp_path,
            settings("http://127.0.0.1:9", detail_case() + LIST_CASE).replace(
                f'select = ["{LIST}", ', "select = ["
            ),
            "unselected.toml",
        )
    )
    reasons = {
        case.name: case.reason
        for entry in build_plan(inventory, unselected).operations
        for case in entry.cases
    }
    assert reasons == {
        "things": "operation_not_selected",
        "thing": "parameter_source_skipped",
    }
    text = run_cli("plan", contract, tmp_path / "unselected.toml", offline=True)
    assert "plan that case first" in text.stdout


def serve(responses):
    def handler(path):
        status, body = responses.get(path, (404, {"detail": "Not found."}))
        payload = body if isinstance(body, bytes) else json.dumps(body).encode()
        return status, {"Content-Type": "application/json"}, payload

    return listener(handler)


def scan(contract, plan, origin, *extra):
    return run_cli(
        "scan",
        contract,
        plan,
        "--format",
        "json",
        "--allow-bearer",
        "member",
        ENV,
        origin,
        *extra,
    )


def test_scan_reads_detail_parameters_from_the_list_response(
    tmp_path, contract, monkeypatch
):
    monkeypatch.setenv(ENV, TOKEN)
    uuid = "4dee3d63-e057-4b51-894f-d8974451f4cd"
    responses = {"/things": (200, [thing()]), f"/things/{uuid}": (200, thing())}
    with serve(responses) as (origin, requests):
        cases = LIST_CASE + detail_case() + detail_case("gone", "/5/uuid")
        cases += detail_case("unsafe", "/0/kind").replace(
            'pointer = "/0/kind"', 'pointer = "/0/path"'
        )
        responses["/things"] = (200, [{**thing(), "path": "a/b"}])
        result = scan(contract, write_plan(tmp_path, settings(origin, cases)), origin)
    assert [path for path, _cookie, _time in requests] == ["/things", f"/things/{uuid}"]
    assert TOKEN not in result.stdout + result.stderr
    assert SECRET not in result.stdout + result.stderr
    outcomes = {case["case"]: case for case in json.loads(result.stdout)["cases"]}
    assert outcomes["thing"]["state"] == "PASS"
    assert outcomes["gone"]["reason"] == "parameter_value_unavailable"
    assert outcomes["unsafe"]["reason"] == "outside_target_scope"
    assert list(outcomes) == ["things", "gone", "thing", "unsafe"]


def test_source_that_fails_leaves_dependents_without_values(
    tmp_path, contract, monkeypatch
):
    monkeypatch.setenv(ENV, TOKEN)
    with serve({"/things": (500, {"detail": "boom"})}) as (origin, requests):
        result = scan(
            contract,
            write_plan(tmp_path, settings(origin, LIST_CASE + detail_case())),
            origin,
        )
    assert len(requests) == 1
    outcomes = {case["case"]: case for case in json.loads(result.stdout)["cases"]}
    assert outcomes["thing"]["reason"] == "parameter_value_unavailable"


def test_saved_fixtures_replay_offline_with_the_same_verdicts(
    tmp_path, contract, monkeypatch
):
    monkeypatch.setenv(ENV, TOKEN)
    uuid = "4dee3d63-e057-4b51-894f-d8974451f4cd"
    echoed = thing(token=f"Bearer {TOKEN}", uuid=uuid)
    responses = {
        "/things": (200, [echoed, thing(uuid="4dee3d63e0574b51894fd8974451f4cd")]),
        f"/things/{uuid}": (200, echoed),
    }
    directory = tmp_path / "captured"
    with serve(responses) as (origin, _requests):
        live = scan(
            contract,
            write_plan(tmp_path, settings(origin, LIST_CASE + detail_case())),
            origin,
            "--save-fixtures",
            directory,
        )
    assert live.returncode == 1, live.stderr
    assert "Saved 2 fixtures and suite.toml" in live.stderr
    for path in directory.iterdir():
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert TOKEN not in path.read_text()
    saved = json.loads((directory / "thing.json").read_text())
    assert saved["path_parameters"] == {"id": uuid}
    assert saved["body"]["token"] == "Bearer [redacted-credential]"
    assert "acquired_at" in saved
    offline = run_cli(
        "suite", contract, directory / "suite.toml", "--format", "json", offline=True
    )
    assert offline.returncode == live.returncode, offline.stderr

    def verdicts(result):
        return {
            case["case"]: sorted(
                (item["rule"], item["verdict"], item.get("field") or "")
                for item in case["assertions"]
            )
            for case in json.loads(result.stdout)["cases"]
        }

    assert verdicts(offline) == verdicts(live)


def test_non_json_and_empty_bodies_are_saved_with_their_state(
    tmp_path, contract, monkeypatch
):
    monkeypatch.setenv(ENV, TOKEN)

    def handler(path):
        if path == "/things":
            return 200, {"Content-Type": "text/html"}, b"<html></html>"
        return 204, {}, b""

    directory = tmp_path / "captured"
    cases = LIST_CASE + detail_case().replace(
        'path_parameters = { id = { from_case = "things", pointer = "/0/uuid" } }',
        'path_parameters = { id = "1" }',
    )
    with listener(handler) as (origin, _requests):
        scan(
            contract,
            write_plan(tmp_path, settings(origin, cases)),
            origin,
            "--save-fixtures",
            directory,
        )
    listed = json.loads((directory / "things.json").read_text())
    assert (listed["body_state"], listed["media_type"]) == ("invalid", "text/html")
    detail = json.loads((directory / "thing.json").read_text())
    assert detail["body_state"] == "absent" and "media_type" not in detail


def test_access_cases_are_not_saved(tmp_path, contract, monkeypatch):
    monkeypatch.setenv(ENV, TOKEN)
    access = (
        '[[cases]]\nname = "foreign"\noperation = "GET /things/{id}"\nsource = "http"\n'
        'auth_profile = "member"\nexpected_access = "deny"\npath_parameters = { id = "x" }\n'
    )
    directory = tmp_path / "captured"
    directory.mkdir()
    # An existing file named after an access case does not block saving.
    (directory / "foreign.json").write_text("keep")
    with serve({"/things": (200, [thing()])}) as (origin, requests):
        result = scan(
            contract,
            write_plan(tmp_path, settings(origin, LIST_CASE + access)),
            origin,
            "--save-fixtures",
            directory,
        )
    assert len(requests) == 2
    assert "Saved 1 fixtures and suite.toml" in result.stderr
    assert "1 access cases are checked only live" in result.stderr
    assert (directory / "foreign.json").read_text() == "keep"
    assert "foreign" not in (directory / "suite.toml").read_text()


def test_save_fixtures_never_replaces_files(tmp_path, contract, monkeypatch):
    monkeypatch.setenv(ENV, TOKEN)
    directory = tmp_path / "captured"
    directory.mkdir()
    (directory / "suite.toml").write_text("keep")
    plan = write_plan(tmp_path, settings("http://127.0.0.1:9", LIST_CASE))
    result = scan(contract, plan, "http://127.0.0.1:9", "--save-fixtures", directory)
    assert result.returncode == 2
    assert "already exists" in result.stderr
    assert (directory / "suite.toml").read_text() == "keep"
    file_path = tmp_path / "not-a-directory"
    file_path.write_text("x")
    result = scan(contract, plan, "http://127.0.0.1:9", "--save-fixtures", file_path)
    assert "requires a directory" in result.stderr


def test_nothing_saved_writes_no_suite(tmp_path, contract, monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    directory = tmp_path / "captured"
    plan = write_plan(tmp_path, settings("http://127.0.0.1:9", LIST_CASE))
    result = scan(contract, plan, "http://127.0.0.1:9", "--save-fixtures", directory)
    assert "Saved 0 fixtures to" in result.stderr
    assert not any(directory.iterdir())


def report_with(findings):
    cases = []
    for index, (field, reason) in enumerate(findings):
        operation = Operation("GET", f"/op/{index % 2}", None)
        assertion = Assertion("response.body.schema", "FAIL", "x", reason, field)
        cases.append(ReportCase(f"case-{index}", operation, "live_http", (assertion,)))
    passing = Assertion("response.status.documented", "PASS", "x", "ok")
    cases.append(
        ReportCase("ok", Operation("GET", "/ok", None), "live_http", (passing,))
    )
    return SavedReport(tuple(cases), {}, None)


def test_findings_with_one_cause_are_grouped():
    uuid = "The value does not match the documented format uuid."
    null = "The schema expects string. The observed JSON type is null."
    report = report_with(
        [
            ("/0/uuid", uuid),
            ("/1/uuid", uuid),
            ("/customer_uuid", uuid),
            ("/label", null),
            ("", "The observation returned HTTP 400."),
        ]
    )
    causes = group_causes(report)
    assert worth_grouping(causes)
    first = causes[0]
    assert (first.occurrences, first.fields, len(first.operations)) == (
        3,
        ("customer_uuid", "uuid"),
        2,
    )
    assert first.examples == ("/0/uuid", "/1/uuid", "/customer_uuid")
    assert describe(first).startswith("3× FAIL response.body.schema · " + uuid)
    status = next(cause for cause in causes if not cause.fields)
    assert "fields" not in describe(status) and "e.g." not in describe(status)
    assert not worth_grouping(group_causes(report_with([("/a", uuid)])))


def test_report_and_dashboard_lead_with_causes(tmp_path, contract, monkeypatch):
    monkeypatch.setenv(ENV, TOKEN)
    bad = thing(uuid="4dee3d63e0574b51894fd8974451f4cd")
    with serve({"/things": (200, [bad] * 5)}) as (origin, _requests):
        result = scan(
            contract, write_plan(tmp_path, settings(origin, LIST_CASE)), origin
        )
    evidence = tmp_path / "evidence.json"
    evidence.write_text(result.stdout)
    text = run_cli("report", evidence, offline=True).stdout
    assert "5 findings share 1 causes." in text
    assert "fields uuid · 1 case, 1 operation" in text
    markdown = run_cli("report", evidence, "--format", "markdown", offline=True)
    assert "| 5 | FAIL | response.body.schema |" in markdown.stdout
    output = tmp_path / "dashboard.html"
    run_cli("dashboard", evidence, "--output", output, offline=True)
    assert "findings share <b>1</b> causes" in output.read_text()
    single = SavedReport.load(evidence)
    assert "share" not in render(
        SavedReport(single.cases[:0], single.counts, None), markdown=False
    )
