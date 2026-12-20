import json

import pytest
from test_check import CONTRACT, FAIL, PASS, SENTINEL, cli, run_cli, write_json


def _record(
    name, verdict, *, field=None, source="imported_fixture", operation_id="getItem"
):
    return {
        "case": name,
        "operation": {
            "method": "GET",
            "path_template": "/items/{id}",
            "operation_id": operation_id,
        },
        "source": {"kind": source, "fixture": f"{operation_id}.json"},
        "assertion": {
            "rule": "response.body.schema",
            "verdict": verdict,
            "field": field,
            "expectation": "A schema",
            "reason": SENTINEL,
        },
    }


def _saved_reports(tmp_path, baseline, current):
    return (
        write_json(
            tmp_path / "baseline.json", {"schema_version": "1", "cases": baseline}
        ),
        write_json(
            tmp_path / "current.json", {"schema_version": "1", "cases": current}
        ),
    )


def _diff(baseline, current, *, output_format="json"):
    return run_cli("diff", baseline, current, "--format", output_format, offline=True)


def test_diff_installed_cli_compares_actual_check_reports_offline(tmp_path):
    good = cli(fixture=PASS, offline=True)
    bad = cli(fixture=FAIL, offline=True)
    assert (good.returncode, bad.returncode) == (0, 1)
    baseline = tmp_path / "baseline.json"
    current = tmp_path / "current.json"
    baseline.write_text(good.stdout)
    current.write_text(bad.stdout)

    result = _diff(baseline, current)
    assert result.returncode == 1 and not result.stderr
    assert SENTINEL not in result.stdout
    data = json.loads(result.stdout)
    assert data["exit_code"] == 1 and data["compared_checks"] == 3
    assert data["counts"]["new_failure"] == 1
    (change,) = data["changes"]
    assert change["check"]["path_template"] == "/items/{id}"
    assert change["check"]["rule"] == "response.body.schema"
    assert change["current"]["field"] == "/quantity"
    assert change["current"]["fingerprint"].startswith("sha256:")

    text_report = _diff(baseline, current, output_format="text")
    assert text_report.returncode == 1
    assert "NEW FAILURE GET /items/{id}" in text_report.stdout
    assert "at /quantity" in text_report.stdout

    resolved = _diff(current, baseline)
    assert resolved.returncode == 0
    assert json.loads(resolved.stdout)["counts"]["resolved_failure"] == 1
    resolved_text = _diff(current, baseline, output_format="text")
    assert resolved_text.returncode == 0
    assert "response.body.schema at /quantity · FAIL → PASS" in resolved_text.stdout

    legacy = json.loads(good.stdout)
    legacy["schema_version"] = "1"
    del legacy["assertions"], legacy["counts"]
    legacy_path = write_json(tmp_path / "legacy.json", legacy)
    against_legacy = _diff(legacy_path, current)
    assert against_legacy.returncode == 1
    assert json.loads(against_legacy.stdout)["compared_checks"] == 1


def test_schema_findings_keep_separate_identity_across_cli_html_and_exceptions(
    tmp_path,
):
    contract = json.loads(CONTRACT.read_text())
    schema = contract["components"]["schemas"]["Item"]
    fields = ("price", "quantity", "revision")
    schema["properties"] = {field: {"type": "integer"} for field in fields}
    contract_path = write_json(tmp_path / "contract.json", contract)
    fixture = json.loads(PASS.read_text())

    def report(name, body, expected_exit):
        path = write_json(tmp_path / "fixture.json", {**fixture, "body": body})
        check = cli(contract_path, path, offline=True)
        assert check.returncode == expected_exit, check.stderr
        return write_json(tmp_path / name, json.loads(check.stdout))

    good = report("pass.json", dict.fromkeys(fields, 1), 0)
    bad = report("three.json", dict.fromkeys(fields, SENTINEL), 1)
    reordered = report("reordered.json", dict.fromkeys(reversed(fields), SENTINEL), 1)
    repaired = report(
        "repaired.json", {**dict.fromkeys(fields, SENTINEL), "quantity": 1}, 1
    )
    bad_report = json.loads(bad.read_text())
    assert bad_report["schema_version"] == "3"
    assert bad_report["counts"]["FAIL"] == 3
    assert SENTINEL not in bad.read_text()
    changes = json.loads(_diff(good, bad).stdout)["changes"]
    identity = {
        finding["current"]["field"]: finding["current"]["fingerprint"]
        for finding in changes
    }
    assert len(set(identity.values())) == 3
    assert json.loads(_diff(good, reordered).stdout)["changes"] == changes
    delta = json.loads(_diff(bad, repaired).stdout)
    assert delta["compared_checks"] == 3
    assert {
        (c["kind"], (c["baseline"] or c["current"])["field"]) for c in delta["changes"]
    } == {
        ("existing_failure", "/price"),
        ("resolved_failure", "/quantity"),
        ("existing_failure", "/revision"),
    }
    policy = tmp_path / "exceptions.toml"
    policy.write_text(
        f'[exceptions."{identity["/quantity"]}"]\nreason="Synthetic exception"\nexpires_on=9999-12-31\n'
    )
    waived = run_cli(
        "diff", good, bad, "--format", "json", "--exceptions", policy, offline=True
    )
    assert waived.returncode == 1
    findings = json.loads(waived.stdout)["changes"]
    assert [c["current"]["field"] for c in findings if c.get("exception")] == [
        "/quantity"
    ]
    destination = tmp_path / "report.html"
    html = run_cli(
        "dashboard",
        bad,
        "--baseline",
        good,
        "--exceptions",
        policy,
        "--output",
        destination,
        offline=True,
    )
    assert html.returncode == 0, html.stderr
    content = destination.read_text()
    assert all(f"/{name}" in content for name in fields)
    assert "2 other schema problems" in content and "Synthetic exception" in content
    partial = _record("missing-response", "INCONCLUSIVE", field="/quantity")
    partial["assertions"] = [partial.pop("assertion")]
    mixed = write_json(
        tmp_path / "mixed.json",
        {
            "schema_version": "3",
            "cases": [bad_report, partial],
            "counts": {**bad_report["counts"], "INCONCLUSIVE": 1},
        },
    )
    exported = run_cli(
        "report",
        mixed,
        "--format",
        "sarif",
        "--baseline",
        good,
        "--exceptions",
        policy,
        offline=True,
    )
    assert exported.returncode == 0, exported.stderr
    sarif = json.loads(exported.stdout)
    (sarif_run,) = sarif["runs"]
    assert (
        sarif["version"] == "2.1.0"
        and sarif_run["properties"]["incompleteVerification"]
    )
    errors = [item for item in sarif_run["results"] if item["level"] == "error"]
    assert {
        item["properties"]["field"]: item["fingerprints"]["endnext/v1"]
        for item in errors
    } == identity
    assert [
        item["properties"]["field"] for item in errors if "suppressions" in item
    ] == ["/quantity"]
    assert all(
        item["ruleId"] == "response.body.schema" and "locations" not in item
        for item in errors
    )
    assert any(
        item["properties"]["verdict"] == "INCONCLUSIVE" for item in sarif_run["results"]
    )
    historical = json.loads(
        run_cli(
            "report", good, "--format", "sarif", "--baseline", bad, offline=True
        ).stdout
    )
    resolved = [
        item
        for item in historical["runs"][0]["results"]
        if item.get("baselineState") == "absent"
    ]
    assert len(resolved) == 3 and all(
        item["properties"]["evidence"] == "baseline" for item in resolved
    )
    persistent = json.loads(
        run_cli(
            "report", bad, "--format", "sarif", "--baseline", bad, offline=True
        ).stdout
    )
    assert (
        sum(
            item.get("baselineState") == "unchanged"
            for item in persistent["runs"][0]["results"]
        )
        == 3
    )
    older, _ = _saved_reports(
        tmp_path, [_record(fixture["case"], "FAIL", field="/quantity")], []
    )
    legacy_delta = json.loads(_diff(older, bad).stdout)
    assert legacy_delta["counts"]["existing_failure"] == 1
    assert legacy_delta["counts"]["new_failure"] == 2
    stale = json.loads(_diff(bad, older).stdout)
    assert (stale["counts"]["existing_failure"], stale["counts"]["unverified"]) == (
        1,
        4,
    )
    legacy_identity = next(
        c["baseline"]["fingerprint"]
        for c in legacy_delta["changes"]
        if c["kind"] == "existing_failure"
    )
    policy.write_text(
        policy.read_text().replace(identity["/quantity"], legacy_identity)
    )
    legacy_waiver = run_cli(
        "diff", good, bad, "--format", "json", "--exceptions", policy, offline=True
    )
    assert [
        item["current"]["field"]
        for item in json.loads(legacy_waiver.stdout)["changes"]
        if "exception" in item
    ] == ["/quantity"]


def test_schema_collection_is_bounded_and_truncation_reaches_comparison(tmp_path):
    contract = json.loads(CONTRACT.read_text())
    contract["components"]["schemas"]["Item"] = {
        "type": "array",
        "items": {"type": "integer"},
    }
    contract_path = write_json(tmp_path / "contract.json", contract)
    fixture = json.loads(PASS.read_text())
    bad = write_json(tmp_path / "fixture.json", {**fixture, "body": [SENTINEL] * 40})
    current_check = cli(contract_path, bad, offline=True)
    data = json.loads(current_check.stdout)
    assert data["counts"]["FAIL"] == 32
    assert sum(item.get("truncated", False) for item in data["assertions"]) == 1
    current = write_json(tmp_path / "truncated.json", data)
    comparison = json.loads(_diff(current, current).stdout)
    assert comparison["counts"]["existing_failure"] == 32
    assert comparison["truncated_checks"] == 1
    assert comparison["exit_code"] == 2


def test_schema_collection_bounds_redacted_dynamic_paths_and_names_missing_fields(
    tmp_path,
):
    contract = json.loads(CONTRACT.read_text())
    contract["components"]["schemas"]["Item"] = {
        "type": "object",
        "required": ["quantity", "revision"],
        "properties": {
            "quantity": {"type": "integer"},
            "revision": {"type": "integer"},
        },
        "additionalProperties": {"type": "integer"},
    }
    contract_path = write_json(tmp_path / "contract.json", contract)
    fixture = json.loads(PASS.read_text())
    body = {f"private-key-{i}": SENTINEL for i in range(140)}
    bad = write_json(tmp_path / "fixture.json", {**fixture, "body": body})
    result = cli(contract_path, bad, offline=True)
    assert result.returncode == 1, result.stderr
    assertions = json.loads(result.stdout)["assertions"]
    failed = [value for value in assertions if value["verdict"] == "FAIL"]
    assert {q["field"] for q in failed} == {"/[redacted]", "/quantity", "/revision"}
    # Every error was examined, and the 140 repeats collapse into one finding.
    assert sum(q.get("truncated", False) for q in failed) == 0
    assert "private-key" not in result.stdout and SENTINEL not in result.stdout
    body = {f"private-key-{i}": SENTINEL for i in range(4200)}
    huge = write_json(tmp_path / "huge.json", {**fixture, "body": body})
    result = cli(contract_path, huge, offline=True)
    failed = [
        value
        for value in json.loads(result.stdout)["assertions"]
        if value["verdict"] == "FAIL"
    ]
    assert sum(q.get("truncated", False) for q in failed) == 1


def test_fingerprint_ignores_operation_id_fixture_name_and_record_order(tmp_path):
    old = [_record("known", "FAIL", field="/quantity"), _record("ok", "PASS")]
    new = [
        _record("ok", "PASS", operation_id="otherId"),
        _record("known", "FAIL", field="/quantity", operation_id="newId"),
    ]
    paths = _saved_reports(tmp_path, old, new)
    result = _diff(*paths)
    assert result.returncode == 0 and not result.stderr
    data = json.loads(result.stdout)
    (finding,) = data["changes"]
    assert finding["kind"] == "existing_failure"
    assert finding["baseline"]["fingerprint"] == finding["current"]["fingerprint"]
    assert SENTINEL not in result.stdout and "newId" not in result.stdout
    assert (
        _diff(*_saved_reports(tmp_path, old[::-1], new[::-1])).stdout == result.stdout
    )


@pytest.mark.parametrize(
    ("field", "profile", "digest"),
    [
        (
            "/quantità",
            None,
            "faec54074514056e8280d9e353e0f4feb26b9311bdfb954b6928702be6734224",
        ),
        (
            "/quantità",
            "demo",
            "8b99e6d84baa69b1edd283e0f9eb877d6d48b47f5ea13e7af2014f1f184cff94",
        ),
        (
            None,
            None,
            "81a302edf423fb3f64b279ef7abb5a5f83af03927fab09b9f7708a031898d086",
        ),
        ("", None, "d4e45cd101678721f25ce9bcc3291009dde9562fd3ae1ba6493a744ae60c0fc6"),
    ],
)
def test_legacy_and_current_reports_keep_the_same_fingerprint(
    tmp_path, field, profile, digest
):
    legacy = _record("caffè", "FAIL", field=field)
    if profile:
        legacy["auth_profile"] = profile
    baseline = write_json(tmp_path / "v1.json", {"schema_version": "1", **legacy})

    updated = _record("caffè", "FAIL", field=field, operation_id="renamed")
    updated["operation"]["method"] = "get"
    updated["assertions"] = [updated.pop("assertion")]
    updated["auth_profile"] = profile
    current = write_json(
        tmp_path / "v2.json",
        {
            "schema_version": "2",
            "cases": [updated],
            "counts": {
                "ERROR": 0,
                "INCONCLUSIVE": 0,
                "FAIL": 1,
                "WARN": 0,
                "PASS": 0,
                "SKIPPED": 0,
            },
        },
    )

    for path in (baseline, current):
        report = run_cli("report", path, "--format", "markdown", offline=True)
        assert report.returncode == 0 and not report.stderr
        assert "FAIL 1" in report.stdout and "caffè" in report.stdout

    result = _diff(baseline, current)
    assert result.returncode == 0 and not result.stderr
    data = json.loads(result.stdout)
    assert data["schema_version"] == "1" and data["kind"] == "baseline_diff"
    assert data["exit_code"] == 0 and data["compared_checks"] == 1
    (change,) = data["changes"]
    assert change["kind"] == "existing_failure"
    expected = {"verdict": "FAIL", "field": field, "fingerprint": f"sha256:{digest}"}
    assert change["baseline"] == change["current"] == expected


def test_relocated_failure_has_a_new_fingerprint(tmp_path):
    paths = _saved_reports(
        tmp_path,
        [_record("example", "FAIL", field="/quantity")],
        [_record("example", "FAIL", field="/unit")],
    )
    result = _diff(*paths)
    assert result.returncode == 1
    (change,) = json.loads(result.stdout)["changes"]
    assert change["kind"] == "new_failure"
    assert change["baseline"]["fingerprint"] != change["current"]["fingerprint"]


def test_diff_does_not_match_a_case_across_auth_profiles(tmp_path):
    first = _record("same", "FAIL", source="live_http") | {"auth_profile": "alice"}
    second = first | {"auth_profile": "bob"}
    result = _diff(*_saved_reports(tmp_path, [first], [second]))
    assert result.returncode == 1
    data = json.loads(result.stdout)
    assert data["compared_checks"] == 0
    unverified, introduced = data["changes"]
    assert unverified["kind"] == "unverified"
    assert introduced["kind"] == "new_failure"
    assert unverified["baseline"]["fingerprint"] != introduced["current"]["fingerprint"]


def test_missing_and_partial_checks_do_not_resolve_baseline_findings(tmp_path):
    paths = _saved_reports(
        tmp_path,
        [
            _record("missing", "FAIL"),
            _record("skipped", "PASS"),
            _record("partial", "FAIL"),
            _record("common", "PASS"),
        ],
        [
            _record("skipped", "SKIPPED"),
            _record("partial", "INCONCLUSIVE"),
            _record("common", "PASS"),
            _record("error", "ERROR"),
        ],
    )
    result = _diff(*paths)
    assert result.returncode == 2 and not result.stderr
    data = json.loads(result.stdout)
    assert data["compared_checks"] == 1
    assert data["counts"]["resolved_failure"] == 0
    assert data["counts"]["unverified"] == 4
    missing = next(
        change for change in data["changes"] if change["check"]["case"] == "missing"
    )
    assert missing["current"] is None

    current = json.loads(paths[1].read_text())
    current["cases"].append(_record("new", "FAIL"))
    write_json(paths[1], current)
    with_regression = _diff(*paths)
    assert with_regression.returncode == 1
    assert json.loads(with_regression.stdout)["counts"]["unverified"] == 4


def test_warning_and_provenance_changes_remain_visible(tmp_path):
    paths = _saved_reports(
        tmp_path,
        [
            _record("known", "WARN"),
            _record("resolved", "WARN"),
            _record("new", "PASS"),
            _record("live", "PASS", source="live_http"),
        ],
        [
            _record("known", "WARN"),
            _record("resolved", "PASS"),
            _record("new", "WARN"),
            _record("live", "PASS"),
        ],
    )
    result = _diff(*paths)
    assert result.returncode == 2
    data = json.loads(result.stdout)
    assert data["counts"]["existing_warning"] == 1
    assert data["counts"]["resolved_warning"] == 1
    assert data["counts"]["new_warning"] == 1
    assert data["counts"]["unverified"] == 1
    assert data["compared_checks"] == 3


@pytest.mark.parametrize("verdict", ["PASS", "SKIPPED"])
def test_diff_without_comparable_checks_is_incomplete(tmp_path, verdict):
    paths = _saved_reports(
        tmp_path, [_record("old", verdict)], [_record("new", verdict)]
    )
    result = _diff(*paths)
    assert result.returncode == 2
    assert json.loads(result.stdout)["compared_checks"] == 0


def test_diff_rejects_ambiguous_duplicate_checks(tmp_path):
    paths = _saved_reports(
        tmp_path,
        [_record("same", "PASS"), _record("same", "FAIL")],
        [_record("same", "FAIL")],
    )
    result = _diff(*paths)
    assert result.returncode == 2
    assert not result.stdout
    assert "ERROR [input]" in result.stderr and "duplicate assertions" in result.stderr
    assert SENTINEL not in result.stderr


def _exception_policy(path, fingerprint, expiry):
    path.write_text(
        f'[exceptions."{fingerprint}"]\n'
        'reason = "Track the correction in issue #42"\n'
        f"expires_on = {expiry}\n"
    )
    return path


@pytest.mark.parametrize("known", [False, True])
@pytest.mark.parametrize(
    ("expiry", "state", "exit_code"),
    [("9999-12-31", "active", 0), ("2000-01-01", "expired", 1)],
)
def test_cli_exception_changes_the_gate_but_preserves_the_finding(
    tmp_path, known, expiry, state, exit_code
):
    pass_record = _record("item", "PASS")
    fail_record = _record("item", "FAIL", field="/quantity")
    baseline, current = _saved_reports(
        tmp_path, [fail_record if known else pass_record], [fail_record]
    )
    original = json.loads(_diff(baseline, current).stdout)
    (finding,) = original["changes"]
    assert "exception" not in finding
    policy = _exception_policy(
        tmp_path / "exceptions.toml", finding["current"]["fingerprint"], expiry
    )
    result = run_cli(
        "diff",
        baseline,
        current,
        "--exceptions",
        policy,
        "--format",
        "json",
        offline=True,
    )
    assert result.returncode == exit_code and not result.stderr
    data = json.loads(result.stdout)
    assert data["exit_code"] == exit_code
    assert data["counts"] == original["counts"]
    (annotated,) = data["changes"]
    assert annotated.pop("exception") == {
        "reason": "Track the correction in issue #42",
        "expires_on": expiry,
        "status": state,
    }
    assert annotated == finding
    rendered = run_cli("diff", baseline, current, "--exceptions", policy, offline=True)
    assert rendered.returncode == exit_code
    assert f"EXCEPTION {state.upper()} (expiry {expiry} UTC)" in rendered.stdout
    assert "Track the correction in issue #42" in rendered.stdout


def test_exception_does_not_waive_incomplete_or_a_different_field(tmp_path):
    fail = _record("item", "FAIL", field="/quantity")
    baseline, current = _saved_reports(tmp_path, [_record("item", "PASS")], [fail])
    (finding,) = json.loads(_diff(baseline, current).stdout)["changes"]
    policy = _exception_policy(
        tmp_path / "exceptions.toml", finding["current"]["fingerprint"], "9999-12-31"
    )

    common = _record("common", "PASS")
    baseline, current = _saved_reports(
        tmp_path,
        [_record("item", "PASS"), common, _record("other", "PASS")],
        [fail, common, _record("other", "SKIPPED")],
    )
    result = run_cli(
        "diff",
        baseline,
        current,
        "--exceptions",
        policy,
        "--format",
        "json",
        offline=True,
    )
    assert result.returncode == 2
    assert json.loads(result.stdout)["counts"]["unverified"] == 1

    baseline, current = _saved_reports(
        tmp_path, [_record("item", "PASS")], [_record("item", "FAIL", field="/unit")]
    )
    result = run_cli(
        "diff",
        baseline,
        current,
        "--exceptions",
        policy,
        "--format",
        "json",
        offline=True,
    )
    assert result.returncode == 1
    (changed,) = json.loads(result.stdout)["changes"]
    assert "exception" not in changed


def test_diff_rejects_malformed_exception_policy_without_echoing_input(tmp_path):
    baseline, current = _saved_reports(
        tmp_path, [_record("item", "PASS")], [_record("item", "FAIL")]
    )
    policy = tmp_path / "exceptions.toml"
    policy.write_text(f"{SENTINEL} = [")
    result = run_cli("diff", baseline, current, "--exceptions", policy, offline=True)
    assert result.returncode == 2 and not result.stdout
    assert (
        "ERROR [input] The exceptions policy contains invalid UTF-8 TOML."
        in result.stderr
    )
    assert SENTINEL not in result.stderr


def test_step_summary_is_bounded_and_escapes_report_values(tmp_path):
    malicious = "/<img src=x>|@someone\n" + "a" * 200
    baseline = [_record(str(index), "PASS") for index in range(14)]
    findings = [_record(str(index), "FAIL", field=malicious) for index in range(14)]
    left, right = _saved_reports(tmp_path, baseline, findings)
    summary = tmp_path / "step summary.md"
    summary.write_text("Earlier step\n", encoding="utf-8")
    result = run_cli(
        "diff", left, right, "--format", "json", "--summary-file", summary, offline=True
    )
    assert result.returncode == 1, result.stderr
    text = summary.read_text(encoding="utf-8")
    assert text.startswith("Earlier step\n")
    assert "<img" not in text and "@someone" not in text
    assert "&lt;img" in text and "&#64;someone" in text
    assert text.count("/&lt;img") == 10
    assert "4 more in the comparison artifact." in text
    assert "a" * 120 not in text
    assert len(json.loads(result.stdout)["changes"]) == 14

    original = left.read_bytes()
    alias = tmp_path / "alias"
    alias.hardlink_to(left)
    rejected = run_cli("diff", left, right, "--summary-file", alias, offline=True)
    assert rejected.returncode == 2
    assert left.read_bytes() == original
