import json
import os
import subprocess

import pytest
import yaml
from test_check import ENTRY_POINT, EXAMPLES
from test_diff import _diff, _exception_policy, _record, _saved_reports

METADATA = EXAMPLES.parent / "action.yml"


@pytest.mark.parametrize(
    ("scenario", "code", "kind"),
    [
        ("regression", 1, "new_failure"),
        ("existing", 0, "existing_failure"),
        ("incomplete", 2, "unverified"),
        ("mixed", 1, "new_failure"),
        ("invalid", 2, None),
        ("excepted", 0, "new_failure"),
        ("multiple", 1, "new_failure"),
    ],
)
def test_composite_action_collects_evidence_before_applying_gate(
    tmp_path, scenario, code, kind
):
    action = yaml.safe_load(METADATA.read_text())
    steps = action["runs"]["steps"]
    comparison = next(step for step in steps if step.get("id") == "compare")
    upload = next(step for step in steps if step.get("id") == "artifact")
    assert steps.index(comparison) < steps.index(upload) < len(steps) - 1

    report = _record("document", "FAIL", field="/quantity")
    before = report if scenario == "existing" else _record("document", "PASS")
    current_record = (
        _record("document", "INCONCLUSIVE") if scenario == "incomplete" else report
    )
    baseline_cases, current_records = [before], [current_record]
    if scenario == "mixed":
        baseline_cases.append(_record("missing", "PASS", field="/other"))
    baseline, current = _saved_reports(tmp_path, baseline_cases, current_records)
    if scenario == "multiple":
        findings = [
            {**report["assertion"], "field": field, "constraint": str(index) * 64}
            for index, field in enumerate(("/quantity", "/price", "/revision"))
        ]
        current.write_text(
            json.dumps(
                {
                    "schema_version": "3",
                    "cases": [{**report, "assertions": findings}],
                    "counts": {
                        "ERROR": 0,
                        "INCONCLUSIVE": 0,
                        "FAIL": 3,
                        "WARN": 0,
                        "PASS": 0,
                        "SKIPPED": 0,
                    },
                }
            )
        )
    if scenario == "invalid":
        current.write_text("invalid JSON")
    policy_path = ""
    if scenario == "excepted":
        (finding,) = json.loads(_diff(baseline, current).stdout)["changes"]
        policy_path = str(
            _exception_policy(
                tmp_path / "exceptions with spaces.toml",
                finding["current"]["fingerprint"],
                "9999-12-31",
            )
        )

    baseline = baseline.rename(tmp_path / "baseline $(touch injected).json")
    work = tmp_path / "runner temp"
    evidence = work / "evidence"
    evidence.mkdir(parents=True)
    executable = work / "venv" / "bin" / "endnext"
    executable.parent.mkdir(parents=True)
    executable.symlink_to(ENTRY_POINT)
    output = tmp_path / "output.txt"
    summary = tmp_path / "step summary.md"
    environment = os.environ | {
        "ENDNEXT_BASELINE": baseline.name,
        "ENDNEXT_CURRENT": current.name,
        "ENDNEXT_EXCEPTIONS": policy_path,
        "ENDNEXT_WORK_DIR": str(work),
        "GITHUB_OUTPUT": str(output),
        "GITHUB_STEP_SUMMARY": str(summary),
    }

    def run_bash(step, env):
        return subprocess.run(
            [
                "bash",
                "--noprofile",
                "--norc",
                "-e",
                "-o",
                "pipefail",
                "-c",
                step["run"],
            ],
            cwd=tmp_path,
            env=env,
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )

    collected = run_bash(comparison, environment)
    assert collected.returncode == 0, collected.stderr
    assert not (tmp_path / "injected").exists()
    assert output.read_text() == f"exit-code={code}\n"
    markdown = summary.read_text(encoding="utf-8")
    if kind is None:
        assert "could not compare the reports" in markdown
        assert [file.name for file in evidence.iterdir()] == ["diagnostics.txt"]
        assert "ERROR [input]" in (evidence / "diagnostics.txt").read_text()
    else:
        assert [file.name for file in evidence.iterdir()] == ["diff.json"]
        result = json.loads((evidence / "diff.json").read_text())
        assert result["exit_code"] == code
        assert result["counts"][kind] == (3 if scenario == "multiple" else 1)
        blocked = scenario in {"mixed", "regression", "multiple"}
        incomplete = scenario in {"mixed", "incomplete"}
        assert result["blocking_regressions"] is blocked
        assert result["incomplete_verification"] is incomplete
        assert f"Blocking regressions: **{'yes' if blocked else 'no'}**" in markdown
        assert (
            f"Incomplete verification: **{'yes' if incomplete else 'no'}**" in markdown
        )
        if blocked:
            assert "response.body.schema" in markdown and "/quantity" in markdown
        if scenario == "mixed":
            assert "| missing |" in markdown and "/other" in markdown
    applied = run_bash(steps[-1], environment | {"ENDNEXT_EXIT_CODE": str(code)})
    assert applied.returncode == code


@pytest.mark.parametrize("audit", ["success", "failure", "skipped", "cancelled"])
def test_merge_gate_requires_dependency_audit(audit):
    workflow = yaml.safe_load(
        (METADATA.parent / ".github/workflows/main-ci.yml").read_text()
    )
    gate = workflow["jobs"]["merge-gate"]
    assert "dependency-audit" in gate["needs"]
    (step,) = gate["steps"]
    assert step["env"]["AUDIT_RESULT"] == "${{ needs.dependency-audit.result }}"
    result = subprocess.run(
        ["bash", "-ec", step["run"]],
        env=os.environ
        | {
            "AUDIT_RESULT": audit,
            "VERIFY_RESULT": "success",
            "WINDOWS_RESULT": "success",
            "BROWSER_RESULT": "success",
        },
        check=False,
    )
    assert (result.returncode == 0) == (audit == "success")


def test_bootstrap_isolated_from_consumer_checkout(tmp_path):
    import sys
    from pathlib import Path

    action = yaml.safe_load(METADATA.read_text())
    install = next(
        step for step in action["runs"]["steps"] if step.get("id") == "install"
    )
    checkout = tmp_path / "consumer"
    checkout.mkdir()
    marker = tmp_path / "module-paths"
    # Exercise the actual bootstrap launcher up to the first package download.
    bootstrap, suffix = install["run"].split('"$py" -I -m pip install', 1)
    assert "--require-hashes" in suffix and "--no-build-isolation" in suffix
    subprocess.run(
        [
            "bash",
            "-ec",
            bootstrap
            + '"$py" -I -c \'import json,sys; print(json.dumps(sys.path))\' > "$MARKER"',
        ],
        cwd=checkout,
        env=os.environ
        | {
            "RUNNER_TEMP": str(tmp_path),
            "MARKER": str(marker),
            "PYTHONPATH": str(checkout),
            "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
        },
        check=True,
    )
    assert str(checkout) not in json.loads(marker.read_text())


def test_action_metadata_is_ready_for_the_marketplace():
    action = yaml.safe_load(METADATA.read_text())
    assert action["name"] == "EndNext API regression gate"
    assert 0 < len(action["description"]) <= 125
    assert action["branding"] == {"icon": "check-square", "color": "yellow"}
