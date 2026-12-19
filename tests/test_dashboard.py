import json
import os
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_check import CONTRACT, EXAMPLES, run_cli, write_json

import endnext
from endnext.answer import summarize
from endnext.dashboard import load_dashboard, publish_dashboard
from endnext.dashboard_html import render_dashboard
from endnext.inputs import InputError


def _output(tmp_path, current, *options):
    output = tmp_path / "local review.html"
    result = run_cli("dashboard", current, *options, "--output", output, offline=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    return output.read_text(encoding="utf-8")


def _legacy(**overrides):
    return {
        "schema_version": "1",
        "case": "item-detail",
        "operation": {
            "method": "GET",
            "path_template": "/items/{id}",
            "operation_id": "getItem",
        },
        "source": {"kind": "imported_fixture", "fixture": "item-pass.json"},
        "rule": "response.body.schema",
        "verdict": "PASS",
        "field": None,
        "expectation": "integer",
        "reason": "Matches schema",
        **overrides,
    }


def _save_command(path, *args, status):
    result = run_cli(*args, "--format", "json", offline=True)
    assert result.returncode == status, result.stderr
    path.write_text(result.stdout, encoding="utf-8")
    return path


def test_dashboard_legacy_and_v2_match_diff(tmp_path):
    baseline = write_json(tmp_path / "legacy baseline.json", _legacy())
    current = _save_command(
        tmp_path / "current fixture.json",
        "check",
        CONTRACT,
        EXAMPLES / "item-fail.json",
        status=1,
    )
    result = run_cli("diff", baseline, current, "--format", "json", offline=True)
    delta = json.loads(result.stdout)
    assert result.returncode == 1
    assert delta["compared_checks"] == 1
    assert delta["counts"]["new_failure"] == 1
    review = _output(tmp_path, current, "--baseline", baseline)

    for text in (
        "legacy baseline.json",
        "current fixture.json",
        "<b>1</b> checks compared",
        "Blocking regressions <b>Yes</b>",
        "Incomplete verification <b>No</b>",
        "New failure</dt><dd>1",
        '<code class="observed-type">string</code>',
        "The schema expects integer. The observed JSON type is string.",
        "item-fail.json",
        "item-pass.json",
        "/quantity",
        'href="#comparison-detail-0"',
    ):
        assert text in review
    assert 'data-status="resolved_failure"' not in review


def test_dashboard_mixed_suite_matches_diff_with_baseline_only_checks(tmp_path):
    plan = tmp_path / "plan.toml"
    shutil.copyfile(EXAMPLES / "items-suite.toml", plan)
    for name in ("primary.json", "secondary.json"):
        shutil.copyfile(EXAMPLES / "item-pass.json", tmp_path / name)
    baseline = _save_command(
        tmp_path / "baseline.json", "suite", CONTRACT, plan, status=0
    )
    (tmp_path / "secondary.json").unlink()
    shutil.copyfile(EXAMPLES / "item-fail.json", tmp_path / "primary.json")
    current = _save_command(tmp_path / "mixed.json", "suite", CONTRACT, plan, status=1)
    result = run_cli("diff", baseline, current, "--format", "json", offline=True)
    delta = json.loads(result.stdout)
    assert result.returncode == 1
    assert delta["compared_checks"] == 4
    assert delta["counts"]["new_failure"] == 1
    assert delta["counts"]["unverified"] == 5
    review = _output(tmp_path, current, "--baseline", baseline)

    for text in (
        "Request count unavailable",
        "1/1</b> selected operations with executed checks",
        "1/1</b> incomplete",
        "Blocking regressions <b>Yes</b>",
        "Incomplete verification <b>Yes</b>",
        "Unverified</dt><dd>5",
        "This check is missing from the current report.",
        "secondary.json",
    ):
        assert text in review


def test_dashboard_empty_suite_and_zero_comparable_checks(tmp_path):
    empty = tmp_path / "empty.toml"
    empty.write_text("select = []\n", encoding="utf-8")
    current = _save_command(tmp_path / "empty.json", "suite", CONTRACT, empty, status=2)
    review = _output(tmp_path, current, "--baseline", current)
    assert "No cases in this report." in review
    assert "0/0</b> selected operations with executed checks" in review
    assert "No selected operations." in review
    assert "No checks have executed verdicts in both reports." in review
    assert "No changes classified by diff." in review


def test_dashboard_preserves_text_without_forwarding_raw_data(tmp_path):
    payload = '<script>window.endnextSentinel="marker"</script>'
    current = write_json(
        tmp_path / "legacy.json",
        _legacy(
            reason=payload + "\nsecond line",
            case='legacy "with quotes"',
            field="",
            auth_profile="test-admin",
            raw_body="UNPROJECTED_SENTINEL",
            observed_type={"invalid": "UNPROJECTED_TYPE"},
        ),
    )
    review = _output(tmp_path, current)
    assert payload not in review
    assert (
        "&lt;script&gt;window.endnextSentinel=&quot;marker&quot;&lt;/script&gt;"
        in review
    )
    assert "\nsecond line" in review
    assert "legacy &quot;with quotes&quot;" in review
    assert "(root)" in review
    assert "test-admin" in review
    assert "UNPROJECTED_SENTINEL" not in review
    assert "UNPROJECTED_TYPE" not in review
    assert "Request count unavailable" in review
    assert "Coverage unavailable" in review
    assert 'href="#comparison"' not in review


def test_dashboard_distinguishes_unavailable_and_empty_projections(tmp_path):
    source = {
        "schema_version": "1",
        "cases": [{**_legacy(), "assertions": []}],
    }
    report = write_json(tmp_path / "empty case.json", source)
    assert "No assertions were recorded." in _output(tmp_path, report)


def test_dashboard_reads_resilience_common_evidence(tmp_path):
    evidence = _save_command(
        tmp_path / "resilience.json",
        "resilience",
        EXAMPLES / "resilience-retry.toml",
        "--client",
        "single",
        status=1,
    )
    report = json.loads(evidence.read_text(encoding="utf-8"))
    assert report["events"]
    report["events"][0]["sentinel"] = "UNPROJECTED_ATTEMPT"
    write_json(evidence, report)
    review = _output(tmp_path, evidence)
    assert "simulated_http" in review
    assert "resilience.final_status" in review
    assert "UNPROJECTED_ATTEMPT" not in review


@pytest.mark.parametrize("requests", [0, 3])
def test_dashboard_reads_projected_scan_metadata(tmp_path, requests):
    report = write_json(
        tmp_path / "scan.json",
        {
            "schema_version": "2",
            "requests_sent": requests,
            "requests_attempted": 99,
            "proxy_observation": {"raw": "UNPROJECTED_SCAN"},
            "counts": dict.fromkeys(
                ("PASS", "FAIL", "WARN", "SKIPPED", "INCONCLUSIVE", "ERROR"), 1
            ),
            "cases": [
                {
                    **_legacy(),
                    "source": {"kind": "live_http"},
                    "auth_profile": "read-only",
                    "assertions": [
                        {**_legacy(rule=f"test.{verdict.lower()}"), "verdict": verdict}
                        for verdict in (
                            "PASS",
                            "FAIL",
                            "WARN",
                            "SKIPPED",
                            "INCONCLUSIVE",
                            "ERROR",
                        )
                    ],
                }
            ],
        },
    )
    review = _output(tmp_path, report)
    assert f"{requests} requests sent" in review
    assert "live_http" in review
    assert "read-only" in review
    assert "UNPROJECTED_SCAN" not in review


@pytest.mark.parametrize("offset,active", [(2, True), (-2, False), (0, False)])
def test_dashboard_exceptions_follow_diff_utc_policy(tmp_path, offset, active):
    baseline = write_json(tmp_path / "baseline.json", _legacy())
    current = write_json(
        tmp_path / "current.json", _legacy(verdict="FAIL", field="/quantity")
    )
    raw_diff = run_cli("diff", baseline, current, "--format", "json", offline=True)
    fingerprint = json.loads(raw_diff.stdout)["changes"][0]["current"]["fingerprint"]
    expiry = datetime.now(UTC).date() + timedelta(days=offset)
    policy = tmp_path / "exceptions.toml"
    policy.write_text(
        f'[exceptions."{fingerprint}"]\nreason = "Approved review"\nexpires_on = {expiry}\n',
        encoding="utf-8",
    )
    delta = run_cli(
        "diff",
        baseline,
        current,
        "--exceptions",
        policy,
        "--format",
        "json",
        offline=True,
    )
    assert delta.returncode == (0 if active else 1)
    review = _output(tmp_path, current, "--baseline", baseline, "--exceptions", policy)
    assert f"Exception {'active' if active else 'expired'}" in review
    assert f"<time>{expiry}</time> UTC" in review
    assert "Approved review" in review
    assert f"Blocking regressions <b>{'No' if active else 'Yes'}</b>" in review


def test_dashboard_shows_new_check_without_baseline_state(tmp_path):
    baseline = write_json(tmp_path / "empty.json", {"schema_version": "1", "cases": []})
    current = write_json(
        tmp_path / "current.json", _legacy(verdict="WARN", field="/quantity")
    )
    review = _output(tmp_path, current, "--baseline", baseline)
    assert "This check is missing from the baseline." in review
    assert "New warning</dt><dd>1" in review


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ({"schema_version": "1", "kind": "baseline_diff"}, "diff artifact"),
        (
            {"schema_version": "1", "kind": "scan_resilience_correlation"},
            "correlation artifact",
        ),
        ({"schema_version": "9"}, "Unsupported EndNext report schema"),
    ],
)
def test_dashboard_identifies_invalid_inputs(tmp_path, document, message):
    source = write_json(tmp_path / "input.json", document)
    output = tmp_path / "review.html"
    result = run_cli("dashboard", source, "--output", output, offline=True)
    assert result.returncode == 2
    assert message in result.stderr
    assert not output.exists()


def test_dashboard_requires_baseline_for_exceptions(tmp_path):
    policy = tmp_path / "exceptions.toml"
    result = run_cli(
        "dashboard",
        tmp_path / "missing.json",
        "--exceptions",
        policy,
        "--output",
        tmp_path / "review.html",
        offline=True,
    )
    assert result.returncode == 2
    assert "--exceptions requires --baseline" in result.stderr


def test_dashboard_refuses_existing_output_and_input_aliases(tmp_path):
    source = write_json(tmp_path / "current.json", _legacy())
    baseline = write_json(tmp_path / "baseline.json", _legacy())
    alias = tmp_path / "alias.html"
    os.link(baseline, alias)
    original = source.read_bytes(), baseline.read_bytes()
    for output in (source, baseline, alias):
        result = run_cli(
            "dashboard",
            source,
            "--baseline",
            baseline,
            "--output",
            output,
            offline=True,
        )
        assert result.returncode == 2
        assert "already exists" in result.stderr
    assert (source.read_bytes(), baseline.read_bytes()) == original
    assert alias.read_bytes() == original[1]
    assert set(tmp_path.iterdir()) == {source, baseline, alias}


def test_dashboard_cleans_up_after_a_write_failure(tmp_path, monkeypatch):
    def failed_link(source, destination):
        raise PermissionError("simulated failure")

    monkeypatch.setattr("endnext.dashboard.link", failed_link)
    with pytest.raises(InputError, match="Could not write"):
        publish_dashboard(tmp_path / "review.html", "complete HTML")
    assert not list(tmp_path.iterdir())


def test_dashboard_embeds_unmodified_official_assets():
    root = Path(__file__).resolve().parents[1]
    package = Path(endnext.__file__).parent
    for name in ("tokens.css", "logo-light.svg", "logo-dark.svg", "symbol.svg"):
        assert (package / "_dashboard_assets" / name).read_bytes() == (
            root / "assets" / "branding" / name
        ).read_bytes()


def test_answer_separates_first_observation_partial_checks_and_resolution(tmp_path):
    baseline = write_json(tmp_path / "before.json", _legacy())
    current = write_json(
        tmp_path / "current.json",
        _legacy(
            verdict="FAIL",
            field="/quantity",
            observed_type="string",
            expectation="integer",
        ),
    )
    answer = summarize(load_dashboard(current, None, None))
    assert (
        answer.title == "Failed check: /quantity contains text, expected a whole number"
    )
    assert answer.title in render_dashboard(load_dashboard(current, None, None))
    assert summarize(load_dashboard(current, baseline, None)).title.startswith(
        "New failure"
    )
    assert summarize(load_dashboard(current, current, None)).title.startswith(
        "Existing failure"
    )
    assert "now pass" in summarize(load_dashboard(baseline, current, None)).title
    different = write_json(
        tmp_path / "different.json", _legacy(case="other", verdict="PASS")
    )
    answer = summarize(load_dashboard(current, different, None))
    assert answer.title.startswith("First observed failure")
    assert "No checks have executed results in both reports." in answer.limits
    missing = _legacy(
        case="missing", verdict="INCONCLUSIVE", reason="The fixture is missing."
    )
    mixed = write_json(
        tmp_path / "mixed.json",
        {
            "schema_version": "1",
            "cases": [_legacy(verdict="FAIL", reason="Unexpected response."), missing],
        },
    )
    answer = summarize(load_dashboard(mixed, None, None))
    assert answer.title.startswith("Failed check")
    assert "Inconclusive checks: 1." in answer.limits
    assert "fixture is missing" in answer.limits
    assert "Contract coverage is unavailable" in answer.scope
