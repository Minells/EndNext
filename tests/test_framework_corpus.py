import json
import shutil

import pytest
from test_check import EXAMPLES, run_cli


@pytest.mark.parametrize(
    ("framework", "fixture", "field", "operations"),
    [
        ("fastapi", "item", "/quantity", 2),
        ("litestar", "user", "/user_id", 2),
        ("django-ninja", None, None, 1),
        ("fastapi-upstream", "response", "/0/price", 2),
        ("litestar-upstream", "response", "/id", 1),
    ],
)
def test_framework_corpus_offline(tmp_path, framework, fixture, field, operations):
    corpus = tmp_path / framework
    shutil.copytree(EXAMPLES / "framework_corpus" / framework, corpus)
    args = ("suite", corpus / "openapi.json", corpus / "suite.toml", "--format", "json")
    baseline = run_cli(*args, offline=True)
    assert baseline.returncode == 0, baseline.stderr
    coverage = json.loads(baseline.stdout)["coverage"]["operations"]
    assert len(coverage) == operations
    selected = [item for item in coverage if item["selected"]]
    assert selected
    assert all(item["executed"] and not item["incomplete"] for item in selected)
    if fixture is None:
        return
    before = tmp_path / "baseline.json"
    before.write_text(baseline.stdout, encoding="utf-8")
    shutil.copyfile(corpus / f"{fixture}-regression.json", corpus / f"{fixture}.json")
    result = run_cli(*args, offline=True)
    assert result.returncode == 1, result.stderr
    current = tmp_path / "current.json"
    current.write_text(result.stdout, encoding="utf-8")
    summary = tmp_path / "summary.md"
    delta = run_cli(
        "diff",
        before,
        current,
        "--format",
        "json",
        "--summary-file",
        summary,
        offline=True,
    )
    assert delta.returncode == 1
    (change,) = json.loads(delta.stdout)["changes"]
    assert change["current"]["field"] == field
    assert field.replace("_", "\\_") in summary.read_text(encoding="utf-8")
