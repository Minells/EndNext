"""Install and apply versioned, declarative rules to saved HTTP evidence."""

import json
import os
import re
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from .coverage import Coverage
from .evidence import Assertion, Verdict, counts, report_version
from .inputs import (
    MAX_REPORT_BYTES,
    InputError,
    JsonObject,
    acquisition_time,
    decode_json,
    read_file,
    read_report,
    size_label,
)
from .reporting import SavedReport


def _plugin_name(name: object) -> str:
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[a-z][a-z0-9]*(?:[.-][a-z0-9]+){0,7}", name)
        or len(name) > 80
    ):
        raise InputError(
            "Use a rule name made of lowercase letters, digits, dots and hyphens."
        )
    return name


def _parse(document: JsonObject) -> tuple[str, str, int]:
    if document.get("interface") != "endnext.rule/v1":
        raise InputError("This rule requires the endnext.rule/v1 interface.")
    name = _plugin_name(document.get("id"))
    revision, expected = document.get("version"), document.get("status")
    if (
        document.get("kind") != "http_status"
        or type(expected) is not int
        or not 100 <= expected <= 599
    ):
        raise InputError(
            "This rule interface requires kind http_status and a valid HTTP status."
        )
    if (
        not isinstance(revision, str)
        or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", revision)
        or len(revision) > 20
    ):
        raise InputError("Set the plugin version to major.minor.patch.")
    return name, revision, expected


def install_rule(store: Path, source: Path) -> str:
    document = decode_json(read_file(source, "rule plugin"), "rule plugin")
    name, revision, status = _parse(document)
    stored = {
        "interface": "endnext.rule/v1",
        "id": name,
        "version": revision,
        "kind": "http_status",
        "status": status,
        "enabled": True,
    }
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = store / f"{name}.json"
    pending = None
    try:
        with NamedTemporaryFile(
            dir=store, mode="w", encoding="utf-8", delete=False
        ) as stream:
            pending = Path(stream.name)
            json.dump(stored, stream)
        os.link(pending, path)
    except FileExistsError:
        raise InputError(
            "This rule is already installed in the selected store."
        ) from None
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)
    return name


def _load_rule(store: Path, key: str) -> tuple[Path, JsonObject]:
    name = _plugin_name(key)
    path = store / f"{name}.json"
    document = decode_json(
        read_file(path, "installed rule plugin"), "installed rule plugin"
    )
    if _parse(document)[0] != name or type(document.get("enabled")) is not bool:
        raise InputError(
            "The installed rule record is invalid. Check the selected rule store."
        )
    return path, document


def disable_rule(store: Path, name: str) -> None:
    path, document = _load_rule(store, name)
    document["enabled"] = False
    pending = None
    try:
        with NamedTemporaryFile(
            dir=store, mode="w", encoding="utf-8", delete=False
        ) as stream:
            pending = Path(stream.name)
            json.dump(document, stream)
        os.replace(pending, path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def apply_rule(
    store: Path, name: str, current: Path, engine_version: str
) -> tuple[str, int]:
    _, plugin = _load_rule(store, name)
    raw = decode_json(read_report(current, "report"), "report")
    report = SavedReport.from_document(raw)
    _, revision, expected = _parse(plugin)
    entries = raw.get("cases", [raw])
    assert isinstance(entries, list)
    cases = []
    assertions: list[Assertion] = []
    incomplete = set()
    for case, entry in zip(report.cases, entries, strict=True):
        assert isinstance(entry, dict)
        observation = entry.get("observation")
        observed = observation if isinstance(observation, dict) else entry
        status = observed.get("status")
        if type(status) is not int or not 100 <= status <= 599:
            status = None
        case_rules = tuple(
            assertion
            for assertion in case.assertions
            if assertion.rule != f"plugin.{name}"
        )
        if plugin["enabled"]:
            verdict: Verdict = (
                "INCONCLUSIVE"
                if status is None
                else "PASS"
                if status == expected
                else "FAIL"
            )
            if status is None:
                incomplete.add((case.operation.method, case.operation.path_template))
            case_rules += (
                Assertion(
                    f"plugin.{name}",
                    verdict,
                    f"HTTP {expected}.",
                    f"The observation returned HTTP {status}."
                    if status is not None
                    else "The report has no recorded HTTP status.",
                    provenance=f"Rule plugin {name} {revision}",
                ),
            )
        assertions.extend(case_rules)
        cases.append(
            {
                "case": case.name,
                "operation": asdict(case.operation),
                "source": {"kind": case.source},
                "auth_profile": case.auth_profile,
                "observation": {
                    "status": status,
                    "acquired_at": acquisition_time(observed.get("acquired_at")),
                },
                "assertions": [assertion.to_report() for assertion in case_rules],
            }
        )
    totals = counts(assertions)
    derived = {
        "schema_version": report_version(assertions),
        "run_id": str(uuid4()),
        "engine_version": engine_version,
        "cases": cases,
        "counts": totals,
    }
    if report.coverage is not None:
        from dataclasses import replace

        derived["coverage"] = asdict(
            Coverage(
                tuple(
                    replace(item, incomplete=True)
                    if item.selected
                    and (item.operation.method, item.operation.path_template)
                    in incomplete
                    else item
                    for item in report.coverage.operations
                )
            )
        )
    payload = json.dumps(derived, ensure_ascii=True, indent=2)
    if len(payload) + 1 > MAX_REPORT_BYTES:
        raise InputError(
            f"The rule result exceeds the {size_label(MAX_REPORT_BYTES)} evidence limit."
        )
    return payload, 1 if totals["FAIL"] else 2 if totals["INCONCLUSIVE"] or totals[
        "ERROR"
    ] else 0
