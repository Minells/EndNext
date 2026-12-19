import hashlib
import json
import os
import shutil
import subprocess
from xml.etree import ElementTree

import pytest
import yaml
from test_check import CONTRACT, ENTRY_POINT, EXAMPLES, FAIL, run_cli, write_json
from test_diff import _record, _saved_reports


def test_junit_preserves_all_verdicts_and_xml_escapes_text(tmp_path):
    verdicts = ("PASS", "FAIL", "WARN", "ERROR", "SKIPPED", "INCONCLUSIVE")
    records = [_record(f"case {verdict} <&", verdict) for verdict in verdicts]
    for entry in records:
        entry["assertion"]["reason"] = 'Synthetic <failure> & "detail"\x00'
    _, report = _saved_reports(tmp_path, [], records)
    result = run_cli("report", report, "--format", "junit", offline=True)
    assert result.returncode == 0, result.stderr
    suite = ElementTree.fromstring(result.stdout)
    assert suite.attrib == {
        "name": "EndNext",
        "tests": "6",
        "failures": "1",
        "errors": "1",
        "skipped": "2",
    }
    cases = suite.findall("testcase")
    assert len({case.attrib["name"].split()[-1] for case in cases}) == 6
    for case, verdict in zip(cases, verdicts, strict=True):
        assert f"endnext.verdict={verdict}" in case.findtext("system-out")
        assert "<&" in case.attrib["name"]
    assert cases[1].findtext("failure") == 'Synthetic <failure> & "detail"'
    assert cases[3].find("error").attrib["type"] == "ERROR"
    assert cases[4].find("skipped").attrib["type"] == "SKIPPED"
    assert cases[5].find("skipped").attrib["type"] == "INCONCLUSIVE"


@pytest.mark.parametrize("extension", ["json", "yaml"])
def test_sarif_attaches_only_positions_on_the_verified_revision(tmp_path, extension):
    directory = tmp_path / "with spaces"
    directory.mkdir()
    source = directory / f"openapi.{extension}"
    contract = json.loads(CONTRACT.read_text())
    source.write_text(
        json.dumps(contract, indent=2)
        if extension == "json"
        else yaml.safe_dump(contract)
    )
    report = run_cli("check", source, FAIL, "--format", "json", offline=True)
    assert report.returncode == 1, report.stderr
    raw = json.loads(report.stdout)
    current = write_json(tmp_path / "current.json", raw)
    mapping = write_json(
        tmp_path / "map.json",
        {
            "schema_version": "1",
            "contract_digest": f"sha256:{hashlib.sha256(source.read_bytes()).hexdigest()}",
            "path": source.relative_to(tmp_path).as_posix(),
        },
    )

    def render(*options):
        result = run_cli("report", current, "--format", "sarif", *options, offline=True)
        assert result.returncode == 0, result.stderr
        return next(
            item
            for item in json.loads(result.stdout)["runs"][0]["results"]
            if item["properties"].get("field") == "/quantity"
        )

    options = ("--source-map", mapping, "--repo-root", tmp_path)
    plain = render()
    positioned = render(*options)
    assert plain["fingerprints"] == positioned["fingerprints"]
    location = positioned["locations"][0]["physicalLocation"]
    line = location["region"]["startLine"]
    assert location["artifactLocation"]["uri"] == f"with%20spaces/openapi.{extension}"
    assert (
        source.read_text()
        .splitlines()[line - 1]
        .lstrip()
        .startswith('"get":' if extension == "json" else "get:")
    )

    original = source.read_bytes()
    source.write_bytes(original + b"\n")
    stale = render(*options)
    assert (
        "locations" not in stale
        and stale["properties"]["sourceLocation"] == "source_revision_mismatch"
    )
    source.unlink()
    moved = render(*options)
    assert (
        "locations" not in moved
        and moved["properties"]["sourceLocation"] == "source_unavailable"
    )
    source.write_bytes(original)
    raw["operation"]["path_template"] = "/missing"
    write_json(current, raw)
    logical = render(*options)
    assert logical["properties"]["sourceLocation"] == "operation_position_unknown"
    raw.pop("contract_digest")
    write_json(current, raw)
    assert render(*options)["properties"]["sourceLocation"] == "report_revision_unknown"


@pytest.mark.skipif(
    os.name == "nt" or shutil.which("git") is None, reason="POSIX Git recipe"
)
@pytest.mark.parametrize(
    ("scenario", "expected"),
    [("pass", 0), ("fail", 1), ("incomplete", 2), ("mixed", 1), ("no-base", 2)],
)
def test_pr_recipe_compares_candidate_fixtures_with_the_base(
    tmp_path, scenario, expected
):
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(tmp_path), *args], text=True
        ).strip()

    git("init", "-q")
    git("config", "user.email", "synthetic@example.test")
    git("config", "user.name", "EndNext Synthetic Test")
    evidence = tmp_path / "endnext-evidence"
    evidence.mkdir()
    shutil.copyfile(CONTRACT, evidence / "contract.json")
    shutil.copyfile(EXAMPLES / "items-suite.toml", evidence / "suite.toml")
    shutil.copyfile(EXAMPLES / "item-pass.json", evidence / "primary.json")
    if scenario != "no-base":
        shutil.copyfile(EXAMPLES / "item-pass.json", evidence / "secondary.json")
    git("add", "endnext-evidence")
    git("commit", "-qm", "Synthetic baseline")
    baseline = git("rev-parse", "HEAD")

    if scenario in {"fail", "mixed"}:
        shutil.copyfile(FAIL, evidence / "primary.json")
    if scenario in {"incomplete", "mixed"}:
        (evidence / "secondary.json").unlink()
    git("add", "endnext-evidence")
    git("commit", "--allow-empty", "-qm", "Synthetic PR")
    current = git("rev-parse", "HEAD")
    output = tmp_path / "artifacts"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "endnext").symlink_to(ENTRY_POINT)
    env = os.environ | {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
    }
    recipe = EXAMPLES / "ci" / "compare-fixtures.sh"
    result = subprocess.run(
        [
            "bash",
            str(recipe),
            str(tmp_path),
            str(tmp_path),
            baseline,
            current,
            str(output),
        ],
        capture_output=True,
        timeout=30,
        check=False,
        env=env,
    )
    assert result.returncode == expected, result.stderr
    summary = (tmp_path / "summary.md").read_text()
    assert baseline in summary and current in summary
    if scenario == "no-base":
        assert "Baseline unavailable" in summary
    else:
        delta = json.loads((output / "diff.json").read_text())
        assert delta["exit_code"] == expected
        assert delta["blocking_regressions"] is (scenario in {"fail", "mixed"})
        assert delta["incomplete_verification"] is (scenario in {"incomplete", "mixed"})
