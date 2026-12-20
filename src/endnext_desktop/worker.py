"""Process boundary for isolated engine actions."""

import contextlib
import json
import sys
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from typing import cast

from endnext.cli import _show_scan
from endnext.cli import main as cli
from endnext.contract import Contract
from endnext.inputs import PATH_PARAMETER, InputError, Json, JsonObject, decode_json
from endnext.planner import Case, PlanConfig, build_plan
from endnext.policy import Target
from endnext.scan import ScanRun, scan
from endnext.suite import run_suite

from .discovery import discover


def _parameters(document: JsonObject, method: str, template: str) -> list[Json]:
    def dereference(value: Json) -> Json:
        # Same-document references only; Contract.load already rejected external references.
        for _ in range(8):
            ref = value.get("$ref") if isinstance(value, dict) else None
            if not isinstance(ref, str) or not ref.startswith("#/"):
                break
            value = document
            for segment in ref[2:].split("/"):
                value = (
                    value.get(segment.replace("~1", "/").replace("~0", "~"))
                    if isinstance(value, dict)
                    else None
                )
        return value

    paths = document.get("paths")
    entry = dereference(paths.get(template)) if isinstance(paths, dict) else None
    operation = entry.get(method.lower()) if isinstance(entry, dict) else None
    combined: dict[tuple[str, str], Json] = {}
    for layer in (entry, operation):
        parameters = layer.get("parameters") if isinstance(layer, dict) else None
        for item in parameters if isinstance(parameters, list) else []:
            parameter = dereference(item)
            if not isinstance(parameter, dict):
                continue
            where, name = parameter.get("in"), parameter.get("name")
            if (
                not isinstance(name, str)
                or where not in ("path", "query")
                or not isinstance(where, str)
            ):
                continue
            schema = dereference(parameter.get("schema"))
            example = parameter.get("example")
            examples = parameter.get("examples")
            if example is None and isinstance(examples, dict) and len(examples) == 1:
                candidate = dereference(next(iter(examples.values())))
                example = (
                    candidate.get("value") if isinstance(candidate, dict) else None
                )
            if example is None and isinstance(schema, dict):
                example = schema.get("example")
                samples = schema.get("examples")
                if example is None and isinstance(samples, list) and len(samples) == 1:
                    example = samples[0]
            combined[(where, name)] = {
                "location": where,
                "name": name,
                "required": where == "path" or parameter.get("required") is True,
                "example": example if type(example) in (str, int, float) else None,
                "type": schema.get("type") if isinstance(schema, dict) else None,
            }
    for name in PATH_PARAMETER.findall(template):
        combined.setdefault(
            ("path", name),
            {"location": "path", "name": name, "required": True, "example": None},
        )
    return list(combined.values())


def _inspect(
    directory: Path, contract_path: Path, origin: str, source: str
) -> JsonObject:
    from endnext.yaml_input import decode_contract

    contract = Contract.load(contract_path)
    document = decode_contract(contract_path, contract_path.read_bytes())
    info = document.get("info")
    inventory = contract.inventory()
    operations = []
    for entry in inventory.operations:
        operation = entry.operation
        operations.append(
            {
                **asdict(entry),
                "key": f"{operation.method} {operation.path_template}",
                "parameters": _parameters(
                    document, operation.method, operation.path_template
                ),
            }
        )
    if contract_path.parent != directory:
        raise InputError("Invalid contract workspace.")
    return cast(
        JsonObject,
        {
            "title": info.get("title", "API project")
            if isinstance(info, dict)
            else "API project",
            "version": info.get("version") if isinstance(info, dict) else None,
            "openapi": document["openapi"],
            "digest": contract.digest,
            "origin": origin,
            "schema_url": source,
            "prefix": str(Path(source.removeprefix(origin)).parent) if source else "/",
            "security": inventory.declared_security,
            "operations": operations,
        },
    )


def main(args: list[str]) -> int:
    if not args:
        return 2
    if args[0] == "cli":
        return cli(args[1:])
    try:
        action, name = args
        folder = Path(name)
        data = decode_json((folder / "request.json").read_bytes(), "worker request")
        if action == "connect":
            raw = data.get("address")
            source = ""
            origin = ""
            if isinstance(raw, str) and raw:
                origin, source, extension, content = discover(
                    raw, schema_only=data.get("schema_only") is True
                )
                path = folder / f"contract.{extension}"
                path.write_bytes(content)
            else:
                path = folder / (
                    "contract.yaml"
                    if data.get("extension") == "yaml"
                    else "contract.json"
                )
            result = _inspect(folder, path, origin, source)
            result["extension"] = path.suffix[1:]
            print(json.dumps(result))
            return 0

        config_data = data.get("config")
        extension = "yaml" if data.get("extension") == "yaml" else "json"
        contract = Contract.load(folder / f"contract.{extension}")
        if not isinstance(config_data, dict):
            raise InputError("The run requires a plan.")
        config = PlanConfig.from_document(cast(dict[str, object], config_data), folder)
        held = config_data.get("hold_http", [])
        names = (
            {name for name in held if isinstance(name, str)}
            if isinstance(held, list)
            else set()
        )
        if action == "plan":
            target = Target.load(config.target) if config.target is not None else None
            plan = build_plan(
                contract.inventory(),
                config,
                offline_only=config_data.get("offline_only") is True,
                hold_http=lambda case: (
                    "required_query_parameters_missing" if case.name in names else None
                ),
                allows_http=(
                    lambda case: target is not None and target.request(case) is not None
                )
                if target is not None
                else None,
            )
            print(json.dumps(asdict(plan)))
            return 0
        if action == "check":
            if len(config.cases) != 1 or config.cases[0].fixture is None:
                raise InputError("Choose one case with an attached response fixture.")
            return cli(
                [
                    "check",
                    str(folder / f"contract.{extension}"),
                    str(config.cases[0].fixture),
                    "--format",
                    "json",
                ]
            )
        if action == "suite":
            return run_suite(contract, config, version("endnext"), "json")
        if action != "scan":
            return 2

        target = Target.load(config.target)
        grants = frozenset(
            (name, profile.env, str(target.origin).rstrip("/"))
            for name, profile in config.auth_profiles.items()
        )
        return _finish_scan(folder, contract, config, grants, names)
    except InputError as error:
        print(str(error), file=sys.stderr)
        return 2
    except Exception:
        print("EndNext could not complete this action.", file=sys.stderr)
        return 2


def _finish_scan(
    folder: Path,
    contract: Contract,
    config: PlanConfig,
    grants: frozenset[tuple[str, str, str]],
    held: set[str],
) -> int:
    from endnext.resilience_evidence import ProxyReference

    path = folder / "trace.jsonl"
    proxy = ProxyReference.load(path) if path.exists() else None

    def checkpoint(partial: ScanRun) -> None:
        path = folder / "progress.tmp"
        with (
            path.open("w", encoding="utf-8") as output,
            contextlib.redirect_stdout(output),
        ):
            _show_scan(partial, contract.digest, version("endnext"), "json")
        path.replace(folder / "progress.json")

    def hold(case: Case) -> str | None:
        return "required_query_parameters_missing" if case.name in held else None

    run = scan(
        contract,
        config,
        bearer_grants=grants,
        proxy_run_id=proxy.run_id if proxy else None,
        on_case=checkpoint,
        hold_http=hold,
    )
    if run.measurement is not None:
        run.measurement.observation.save(folder / "observation.json")
    _show_scan(run, contract.digest, version("endnext"), "json", proxy=proxy)
    return run.exit_code
