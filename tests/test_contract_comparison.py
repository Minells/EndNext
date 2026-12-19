import json
from pathlib import Path

import pytest
import yaml
from test_check import CONTRACT, PASS, run_cli, write_json

from endnext_desktop.workspace import Workspace


def _write_contract(path, contract):
    document = json.dumps(contract)
    path.write_text(
        yaml.safe_dump(json.loads(document)) if path.suffix == ".yaml" else document,
        encoding="utf-8",
    )
    return path


def _report(tmp_path, name, contract, plan):
    result = run_cli("suite", contract, plan, "--format", "json", offline=True)
    assert result.returncode == 2 and result.stdout, result.stderr
    return write_json(tmp_path / name, json.loads(result.stdout))


@pytest.mark.parametrize("version", ["3.0.3", "3.1.0"])
def test_inventory_and_response_observations_agree_in_cli_and_desktop(
    tmp_path, version
):
    contract = json.loads(CONTRACT.read_text())
    contract["openapi"] = version
    items = contract["paths"]["/items/{id}"]["get"]
    items["responses"].update(
        {
            "404": {"description": "Missing"},
            "2XX": {"description": "Range", "content": {"application/*": {}}},
            "default": {
                "description": "Fallback",
                "content": {"*/*": {"schema": {"type": "object"}}},
            },
        }
    )
    health = {"get": {"responses": {"204": {"description": "Healthy"}}}}
    contract["paths"].update(
        {"/health": health, "/unselected": health, "/selected-unverified": health}
    )
    before = _write_contract(tmp_path / "before.json", contract)
    del contract["paths"]["/health"]
    contract["paths"]["/added"] = health
    items["operationId"] = "renameItem"
    after = _write_contract(tmp_path / "after.yaml", contract)
    data = json.loads(PASS.read_text())
    for name, updates in [
        ("ok", {}),
        ("range", {"status": 201, "body_state": "truncated"}),
        ("fallback", {"status": 401}),
        (
            "added",
            {
                "status": 204,
                "path_template": "/added",
                "path_parameters": {},
                "body_state": "absent",
            },
        ),
    ]:
        fixture = {**data, **updates}
        if updates.get("body_state"):
            fixture.pop("body")
        write_json(tmp_path / f"{name}.json", fixture)
    plan = tmp_path / "suite.toml"

    def select(include_added):
        paths = {
            "ok": "/items/{id}",
            "range": "/items/{id}",
            "fallback": "/items/{id}",
            "unavailable": "/selected-unverified",
        }
        if include_added:
            paths["added"] = "/added"
        plan.write_text(
            "select = "
            + json.dumps(sorted({f"GET {path}" for path in paths.values()}))
            + "\n"
            + "\n".join(
                f'[[cases]]\nname = "{name}"\noperation = "GET {path}"\nsource = "fixture"\nfixture = "{name}.json"\n'
                for name, path in paths.items()
            )
        )

    select(False)
    baseline = _report(tmp_path, "baseline.json", before, plan)
    select(True)
    current = _report(tmp_path, "current.json", after, plan)

    args = (
        "contract-diff",
        before,
        after,
        "--baseline-report",
        baseline,
        "--current-report",
        current,
    )
    result = run_cli(*args, "--format", "json", offline=True)
    assert result.returncode == 0, result.stderr
    comparison = json.loads(result.stdout)
    assert comparison["baseline_report"] == comparison["current_report"] == "matched"
    operations = {item["path_template"]: item for item in comparison["operations"]}
    removed = operations["/health"]
    assert removed["change"] == "removed" and removed["current"] is None
    assert removed["baseline"]["selected"] is False
    assert removed["baseline"]["observed_responses"] == []
    common = operations["/items/{id}"]
    assert common["change"] == "common" and common["operation_id_changed"] is True
    assert common["current"]["selected"] and common["current"]["executed"]
    observed = {
        item["status"]: item for item in common["current"]["observed_responses"]
    }
    assert observed[200]["body_check"] == "executed"
    assert observed[201]["body_check"] == "incomplete"
    assert observed[401]["body_check"] == "executed"
    declared = {
        item["status"]: item for item in common["current"]["declared_responses"]
    }
    assert declared["404"]["observed"] is False
    assert declared["2XX"]["observed_media_types"] == ["application/*"]
    assert declared["default"]["observed_media_types"] == ["*/*"]
    added = operations["/added"]
    assert added["change"] == "added" and added["baseline"] is None
    assert added["current"]["observed_responses"][0]["body_check"] == "not_applicable"
    unknown = operations["/selected-unverified"]["current"]
    assert unknown["selected"] and unknown["incomplete"] and not unknown["executed"]
    assert unknown["declared_responses"][0]["observed"] is None
    text = run_cli(*args, "--format", "markdown", offline=True)
    assert text.returncode == 0 and "/health" in text.stdout and "404" in text.stdout

    workspace = Workspace(tmp_path / "archive")
    try:
        project = workspace.dispatch("/api/connect", {"document": before.read_text()})

        def call(action, **data):
            return workspace.dispatch(
                f"/api/{action}", {"project": project["id"], **data}
            )

        run_before = call("import-report", document=baseline.read_text())["id"]
        call("settings", baseline=run_before)
        call("refresh", document=after.read_text(), extension="yaml")
        run_after = call("import-report", document=current.read_text())["id"]
        assert call("contract-review", run=run_after) == comparison
    finally:
        workspace.close()


def test_contract_comparison_rejects_association_with_unknown_or_wrong_revision(
    tmp_path,
):
    result = run_cli("check", CONTRACT, PASS, "--format", "json", offline=True)
    assert result.returncode == 0
    data = json.loads(result.stdout)
    actual = write_json(tmp_path / "actual.json", data)
    legacy = {
        key: value
        for key, value in data.items()
        if key not in {"contract_digest", "assertions", "counts"}
    }
    legacy["schema_version"] = "1"
    old = write_json(tmp_path / "legacy.json", legacy)
    different = write_json(
        tmp_path / "mismatch.json", {**data, "contract_digest": f"sha256:{'a' * 64}"}
    )
    contract = Path(CONTRACT)
    for path, state in [
        (old, "unknown"),
        (different, "digest_mismatch"),
        (actual, "matched"),
    ]:
        result = run_cli(
            "contract-diff",
            contract,
            contract,
            "--current-report",
            path,
            "--format",
            "json",
            offline=True,
        )
        assert result.returncode == 0, result.stderr
        comparison = json.loads(result.stdout)
        assert comparison["baseline_report"] == "absent"
        assert comparison["current_report"] == state
        current = comparison["operations"][0]["current"]
        assert (
            current["selected"] is current["executed"] is current["incomplete"] is None
        )
        assert bool(current["observed_responses"]) is (state == "matched")
