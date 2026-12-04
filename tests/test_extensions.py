import json
from http.server import BaseHTTPRequestHandler

from test_check import EXAMPLES, FAIL, SENTINEL, cli, run_cli
from test_desktop import listening


def test_explanation_previews_exact_safe_facts_and_survives_provider_failures(tmp_path):
    current = tmp_path / "current.json"
    response = cli(fixture=FAIL, offline=True)
    assert response.returncode == 1
    current.write_text(response.stdout)
    disabled = run_cli("explain", current, offline=True)
    plain = json.loads(disabled.stdout)
    assert disabled.returncode == 0 and plain["provider"] == "disabled"
    assert "Field: /quantity" in plain["evidence"]["lines"]
    seen = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == "/api/chat"
            seen.append(
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            )
            self.send_response(503 if len(seen) == 2 else 200)
            self.end_headers()
            outgoing = b'{"message":{"content":"Quantity must be a whole number."}}'
            self.wfile.write(
                outgoing
                if len(seen) < 3
                else b'{"message": {}}'
                if len(seen) == 3
                else b"x" * 65_537
            )

        def log_message(self, *_):
            pass

    with listening(Provider) as origin:
        args = ("explain", current, "--provider", origin, "--model", "synthetic")
        assert (
            run_cli("explain", current, "--case", "absent", offline=True).returncode
            == 2
        )
        assert run_cli("explain", current, "--send", offline=True).returncode == 2
        preview = json.loads(run_cli(*args, offline=True).stdout)
        assert preview["provider"] == "preview" and not seen
        case_name = json.loads(current.read_text())["case"]
        focused = json.loads(run_cli(*args, "--case", case_name, offline=True).stdout)
        assert focused["evidence"] == preview["evidence"]
        assert SENTINEL not in json.dumps(preview["request"])
        result = json.loads(run_cli(*args, "--send").stdout)
        assert result["explanation"] == "Quantity must be a whole number."
        assert result["provider"] == "responded"
        assert seen == [preview["request"]]
        error = json.loads(run_cli(*args, "--send").stdout)
        assert error["provider"] == "error" and error["evidence"] == plain["evidence"]
        for _ in range(2):
            assert json.loads(run_cli(*args, "--send").stdout)["provider"] == "error"
    unavailable = json.loads(run_cli(*args, "--send").stdout)
    assert (
        unavailable["provider"] == "unavailable"
        and unavailable["evidence"] == plain["evidence"]
    )


def test_install_apply_disable_and_reject_invalid_declarative_plugin(tmp_path):
    current = tmp_path / "current.json"
    current.write_text(cli(offline=True).stdout)
    args = ("plugin", "--store", tmp_path / "installed")
    name = "example.item-status"
    installed = run_cli(
        *args, "install", EXAMPLES / "status-rule.endnext.json", offline=True
    )
    assert installed.returncode == 0
    assert (
        run_cli(
            *args, "install", EXAMPLES / "status-rule.endnext.json", offline=True
        ).returncode
        == 2
    )
    assert (
        run_cli(*args, "apply", "../item-status", current, offline=True).returncode == 2
    )
    extended = run_cli(*args, "apply", name, current, offline=True)
    assert extended.returncode == 1
    report = json.loads(extended.stdout)
    (finding,) = [
        item for item in report["cases"][0]["assertions"] if item["verdict"] == "FAIL"
    ]
    assert finding["rule"] == f"plugin.{name}"
    assert finding["provenance"] == "Rule plugin example.item-status 1.0.0"
    output = tmp_path / "derived.json"
    output.write_text(extended.stdout)
    html = tmp_path / "evidence.html"
    assert run_cli("dashboard", output, "--output", html, offline=True).returncode == 0
    assert finding["provenance"] in html.read_text()
    assert run_cli(*args, "disable", name, offline=True).returncode == 0
    assert run_cli(*args, "apply", name, output, offline=True).returncode == 0
    invalid = tmp_path / "invalid.json"
    invalid.write_text('{"interface":"endnext.rule/v2"}')
    assert run_cli(*args, "install", invalid, offline=True).returncode == 2
    (tmp_path / "installed" / f"{name}.json").write_text("{}")
    error = run_cli(*args, "apply", name, current, offline=True)
    assert error.returncode == 2 and not error.stdout
    assert "endnext.rule/v1" in error.stderr
    assert json.loads(current.read_text())["counts"]["FAIL"] == 0


def test_plugin_marks_missing_http_metadata_and_preserves_input_coverage(tmp_path):
    raw = json.loads(cli(offline=True).stdout)
    operation = raw["operation"]
    raw["coverage"] = {
        "operations": [
            {
                "operation": operation,
                "selected": True,
                "executed": True,
                "incomplete": False,
            }
        ]
    }
    raw.pop("observation")
    current = tmp_path / "partial.json"
    current.write_text(json.dumps(raw))
    store = tmp_path / "rules"
    args = ("plugin", "--store", store)
    assert (
        run_cli(
            *args, "install", EXAMPLES / "status-rule.endnext.json", offline=True
        ).returncode
        == 0
    )
    result = run_cli(*args, "apply", "example.item-status", current, offline=True)
    assert result.returncode == 2, result.stderr
    assert json.loads(result.stdout)["coverage"]["operations"][0]["incomplete"]
    invalid = json.loads((EXAMPLES / "status-rule.endnext.json").read_text())
    manifest = tmp_path / "invalid.json"
    manifest.write_text(json.dumps({**invalid, "status": 900}))
    assert (
        "valid HTTP status" in run_cli(*args, "install", manifest, offline=True).stderr
    )
    manifest.write_text(json.dumps({**invalid, "version": "beta"}))
    assert (
        "major.minor.patch" in run_cli(*args, "install", manifest, offline=True).stderr
    )
    (store / "example.item-status.json").write_text(
        json.dumps({**invalid, "id": "different"})
    )
    assert (
        "record is invalid"
        in run_cli(*args, "apply", "example.item-status", current, offline=True).stderr
    )
