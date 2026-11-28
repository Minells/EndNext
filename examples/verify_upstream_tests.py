"""Capture one existing upstream FastAPI or Litestar test without editing it."""

import argparse
import importlib
import json
import subprocess
import sys
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import httpx

from endnext.api_v1 import FixtureChecker
from endnext.httpx_adapter import capture_response


def _fastapi():
    from docs_src.response_model.tutorial001 import app
    from fastapi.testclient import TestClient
    from tests.test_tutorial.test_response_model import test_tutorial001_tutorial001_01

    with TestClient(app) as client:
        get = client.get
        captured = []

        def record(*args, **kwargs):
            response = get(*args, **kwargs)
            captured.append(response)
            return response

        with patch.object(client, "get", record):
            test_tutorial001_tutorial001_01.test_read_items(client)
    (response,) = captured
    return app.openapi(), "/items/", {}, response, "/0/price"


def _litestar():
    from docs.examples.parameters.path_parameters_1 import app
    from litestar.testing import TestClient
    from tests.examples.test_parameters import test_path_parameters

    get = TestClient.get
    captured = []

    def record(client, *args, **kwargs):
        response = get(client, *args, **kwargs)
        captured.append(response)
        return response

    with patch.object(TestClient, "get", record):
        test_path_parameters.test_path_parameters_1()
    (response,) = captured
    return (
        app.openapi_schema.to_schema(),
        "/user/{user_id}",
        {"user_id": "1"},
        response,
        "/id",
    )


def _run(command, output, expected):
    with output.open("w", encoding="utf-8") as stream:
        result = subprocess.run(
            [sys.executable, "-I", "-m", "endnext", *command],
            stdout=stream,
            check=False,
        )
    if result.returncode != expected:
        raise RuntimeError(
            f"{command[0]} returned {result.returncode}, expected {expected}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", choices=("fastapi", "litestar"))
    parser.add_argument("trusted_checkout", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.trusted_checkout.resolve()))
    importlib.invalidate_caches()
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    started = perf_counter()
    capture = _fastapi if args.project == "fastapi" else _litestar
    document, path, parameters, response, field = capture()
    contract = output / "openapi.json"
    contract.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    checker = FixtureChecker(contract)
    options = {
        "case": "upstream-test",
        "method": "GET",
        "path_template": path,
        "path_parameters": parameters,
        "expected_status": 200,
    }
    baseline = capture_response(response, **options)
    if baseline.check(checker).exit_code != 0:
        raise RuntimeError("The upstream observation did not pass.")
    first_verdict = perf_counter() - started
    fixture = output / "response.json"
    plan = output / "suite.toml"
    operation = json.dumps("GET " + path)
    plan.write_text(
        f'select = [{operation}]\n\n[[cases]]\nname = "upstream-test"\n'
        f'operation = {operation}\nsource = "fixture"\nfixture = "response.json"\n',
        encoding="utf-8",
    )
    suite = ["suite", str(contract), str(plan), "--format", "json"]
    baseline.save_fixture(fixture)
    before, current = output / "baseline.json", output / "current.json"
    _run(suite, before, 0)
    modified = response.json()
    if args.project == "fastapi":
        modified[0]["price"] = "changed"
    else:
        modified["id"] = "changed"
    regression = capture_response(httpx.Response(200, json=modified), **options)
    regression.save_fixture(output / "response-regression.json")
    regression.save_fixture(fixture)
    try:
        _run(suite, current, 1)
    finally:
        baseline.save_fixture(fixture)
    summary, delta = output / "summary.md", output / "diff.json"
    _run(
        [
            "diff",
            str(before),
            str(current),
            "--format",
            "json",
            "--summary-file",
            str(summary),
        ],
        delta,
        1,
    )
    comparison = json.loads(delta.read_text(encoding="utf-8"))
    if {change["current"]["field"] for change in comparison["changes"]} != {field}:
        raise RuntimeError(f"Expected the change at {field}.")
    print(
        f"{args.project}: {first_verdict:.3f}s to first verdict, {field} in {summary}"
    )


if __name__ == "__main__":
    main()
