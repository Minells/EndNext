"""Run the small built-in response example without opening or creating a project."""

import json
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory

from endnext.api_v1 import FixtureChecker
from endnext.inputs import InputError

from .actions import review


def example(work: Path, scenario: str) -> object:
    if scenario not in {"regression", "existing", "incomplete"}:
        raise InputError("Choose an available example.")
    with TemporaryDirectory(dir=work) as temp:
        folder = Path(temp)
        contract = folder / "items.json"
        contract.write_bytes(
            files("endnext_desktop")
            .joinpath("assets/example.openapi.json")
            .read_bytes()
        )
        checker = FixtureChecker(contract)
        sample = {
            "case": "item-detail",
            "method": "GET",
            "path_template": "/items/{id}",
            "path_parameters": {"id": "sample"},
            "status": 200,
            "expected_status": 200,
            "media_type": "application/json",
        }

        def observe(**body: object) -> bytes:
            fixture = folder / "item.json"
            fixture.write_text(json.dumps({**sample, **body}), encoding="utf-8")
            return json.dumps(checker.check(fixture).to_report()).encode()

        before = observe(body={"quantity": "7" if scenario == "existing" else 7})
        current = (
            observe(body_state="truncated")
            if scenario == "incomplete"
            else observe(body={"quantity": "7"})
        )
        return review(work, current, before, "", "reader", None)
