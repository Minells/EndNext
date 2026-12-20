"""Terminal entry point."""

import argparse
import json
import os
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from functools import partial
from importlib.metadata import version
from pathlib import Path
from typing import NoReturn, Protocol
from uuid import uuid4

from .api_v1 import CheckResult, FixtureChecker
from .baseline import compare, render_diff, render_summary
from .branding import help_heading
from .capture_store import FixtureStore
from .collaboration import publish as publish_shared
from .collaboration import read_publication, revoke, serve
from .contract import Contract
from .contract_comparison import compare_contracts, describe_contract_comparison
from .correlation import correlate, render_correlation
from .dashboard import load_dashboard, publish_dashboard
from .dashboard_html import render_dashboard
from .evidence import Assertion, Inventory, Operation, counts, report_version
from .exceptions import load_exceptions
from .explain import explain
from .inputs import InputError
from .junit import render_junit
from .planner import Plan, PlanConfig, build_plan
from .policy import Target
from .protocols import check_protocol
from .reporting import SavedReport, format_counts, render
from .reporting import safe_terminal as _terminal
from .resilience import OPERATION as DEPENDENCY_OPERATION
from .resilience import Scenario, demo_client, resilience_exit_code, run_scenario
from .resilience_evidence import (
    ClientObservation,
    ProxyReference,
    ProxyTrace,
    assess_client,
)
from .resilience_proxy import serve_proxy
from .resilience_scenario import materialize_scenario
from .rule_plugin import apply_rule, disable_rule, install_rule
from .sarif import render_sarif
from .scan import ScanRun, scan
from .source_locations import SourceLocations
from .suite import run_suite
from .telemetry import link_telemetry


class _Writable(Protocol):
    def write(self, value: str, /) -> object: ...


class _Parser(argparse.ArgumentParser):
    def print_help(self, file: _Writable | None = None) -> None:
        output = sys.stdout if file is None else file
        output.write(f"{help_heading(output)}\n\n")
        super().print_help(output)

    def error(self, message: str) -> NoReturn:
        # argparse's default error message echoes user-supplied arguments.
        self.print_usage(sys.stderr)
        self.exit(2, "ERROR [input] Invalid arguments. See --help.\n")


def main(argv: list[str] | None = None) -> int:
    engine_version = version("endnext")
    parser = _Parser(
        prog="endnext", description="Verify imported API responses offline."
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {engine_version}"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="Check one local JSON response fixture.")
    inspect = commands.add_parser(
        "inspect", help="List the operations in a local contract."
    )
    plan = commands.add_parser(
        "plan", help="Plan local cases and estimate their request cost."
    )
    suite = commands.add_parser(
        "suite", help="Check a plan of local response fixtures offline."
    )
    scan_command = commands.add_parser(
        "scan", help="Check explicitly authorized loopback GET cases."
    )
    scan_command.add_argument(
        "--allow-credential",
        "--allow-bearer",
        dest="allow_credential",
        nargs=3,
        action="append",
        default=[],
        metavar=("PROFILE", "ENV", "ORIGIN"),
        help="Let a profile send this environment variable's secret to this exact origin",
    )
    scan_command.add_argument(
        "--allow-writes",
        action="store_true",
        help="Send POST, PUT, PATCH and DELETE cases when the plan target allows writes",
    )
    scan_command.add_argument(
        "--save-fixtures",
        type=Path,
        metavar="DIR",
        help="Save each live response as a fixture plus a suite.toml for endnext suite",
    )
    scan_command.add_argument(
        "--proxy-trace", type=Path, help="A proxy trace containing its ready event"
    )
    scan_command.add_argument(
        "--proxy-observation",
        type=Path,
        help="Write the measured client observation for the proxy",
    )
    correlate_command = commands.add_parser(
        "correlate",
        help="Join scan findings with a completed proxy assessment offline.",
    )
    correlate_command.add_argument("scan_report", type=Path)
    correlate_command.add_argument("resilience_report", type=Path)
    correlate_command.add_argument("--format", choices=("text", "json"), default="text")
    resilience = commands.add_parser(
        "resilience", help="Exercise a demo client with a local dependency scenario."
    )
    resilience.add_argument(
        "scenario", type=Path, help="Local TOML resilience scenario"
    )
    resilience.add_argument("--client", choices=("retry", "single"), default="retry")
    resilience.add_argument("--format", choices=("text", "json"), default="text")
    generate = commands.add_parser(
        "resilience-generate", help="Materialize a seeded resilience template as TOML."
    )
    generate.add_argument("template", type=Path, help="Local TOML resilience template")
    generate.add_argument(
        "--seed", type=int, required=True, help="Seed from 0 to 2^63 - 1"
    )
    proxy = commands.add_parser(
        "resilience-proxy", help="Serve a bounded HTTP/1.1 scenario on loopback."
    )
    proxy.add_argument("scenario", type=Path, help="Local TOML resilience scenario")
    proxy.add_argument(
        "--upstream",
        required=True,
        help="Authorized loopback origin with explicit port",
    )
    proxy.add_argument(
        "--authorized",
        action="store_true",
        help="Declare authorization for the upstream dependency",
    )
    proxy.add_argument(
        "--port",
        type=int,
        default=8766,
        help="Local listener port, or 0 for a free port",
    )
    proxy.add_argument(
        "--observation", type=Path, help="Close after observing completion for this run"
    )
    live_check = commands.add_parser(
        "resilience-check",
        help="Verify a saved proxy trace and real client observation offline.",
    )
    live_check.add_argument(
        "scenario", type=Path, help="Local TOML resilience scenario"
    )
    live_check.add_argument("trace", type=Path, help="Saved proxy JSON Lines trace")
    live_check.add_argument(
        "observation", type=Path, help="Saved client measurement JSON"
    )
    live_check.add_argument("--format", choices=("text", "json"), default="text")
    report_command = commands.add_parser(
        "report", help="Render a saved JSON evidence report."
    )
    report_command.add_argument(
        "input_report", type=Path, help="Saved EndNext evidence JSON"
    )
    report_command.add_argument(
        "--format", choices=("text", "markdown", "sarif", "junit"), default="text"
    )
    report_command.add_argument(
        "--baseline", type=Path, help="Baseline evidence for SARIF"
    )
    report_command.add_argument(
        "--exceptions", type=Path, help="Finding exceptions for SARIF"
    )
    report_command.add_argument(
        "--source-map", type=Path, help="Local revision-bound SARIF source map"
    )
    report_command.add_argument(
        "--repo-root", type=Path, help="Repository root for the SARIF source map"
    )
    explanation = commands.add_parser(
        "explain", help="Preview a sanitized explanation or ask a local model."
    )
    explanation.add_argument("current", type=Path, help="Saved evidence report")
    explanation.add_argument("--baseline", type=Path, help="Optional saved reference")
    explanation.add_argument(
        "--case", default="", help="Select a case instead of the leading problem"
    )
    explanation.add_argument("--provider", default="", help="Local Ollama HTTP origin")
    explanation.add_argument("--model", default="", help="Installed provider model")
    explanation.add_argument(
        "--send", action="store_true", help="Send the previewed, sanitized facts"
    )
    plugin = commands.add_parser(
        "plugin", help="Install and apply optional offline rules."
    )
    plugin.add_argument(
        "--store",
        type=Path,
        default=Path.home() / ".endnext" / "rules",
        help="Directory for installed declarative rules",
    )
    plugin_actions = plugin.add_subparsers(dest="plugin_action", required=True)
    plugin_actions.add_parser("install").add_argument("file", type=Path)
    plugin_actions.add_parser("disable").add_argument("name")
    apply_plugin = plugin_actions.add_parser("apply")
    apply_plugin.add_argument("name")
    apply_plugin.add_argument("current", type=Path)
    for name in ("graphql", "grpc"):
        protocol = commands.add_parser(
            name, help=f"Check a saved {name} response offline."
        )
        protocol.add_argument(
            "description",
            type=Path,
            help="Introspection result or protobuf descriptor JSON",
        )
        protocol.add_argument("response", type=Path, help="Saved response JSON")
        protocol.add_argument(
            "--operation",
            required=True,
            help="Root query field or qualified unary service method",
        )
    telemetry = commands.add_parser(
        "telemetry", help="Link saved OpenTelemetry spans to a run."
    )
    telemetry.add_argument("current", type=Path, help="Saved evidence report")
    telemetry.add_argument("trace", type=Path, help="Saved OTLP JSON trace")
    telemetry.add_argument(
        "--resource",
        type=Path,
        action="append",
        default=[],
        help="Exported Service or HTTPRoute JSON",
    )
    sharing = commands.add_parser(
        "share", help="Publish or read a sanitized result on a local sharing service."
    )
    sharing.add_argument(
        "--store", type=Path, default=Path.home() / ".endnext" / "shared"
    )
    share_actions = sharing.add_subparsers(dest="share_action", required=True)
    share_publish = share_actions.add_parser("publish")
    share_publish.add_argument("current", type=Path)
    share_publish.add_argument("--project", required=True)
    share_publish.add_argument("--recipient", required=True)
    share_serve = share_actions.add_parser("serve")
    share_serve.add_argument("--port", type=int, default=0)
    share_read = share_actions.add_parser("read")
    share_read.add_argument("origin")
    share_read.add_argument("publication")
    share_read.add_argument("--project", required=True)
    share_read.add_argument("--recipient", required=True)
    share_revoke = share_actions.add_parser("revoke")
    share_revoke.add_argument("publication")
    share_revoke.add_argument("--project", required=True)
    dashboard = commands.add_parser(
        "dashboard",
        help="Generate a standalone HTML review of saved evidence.",
        description=(
            "Generate a standalone HTML review of saved EndNext evidence. "
            "Exit 0 means HTML was generated, even when findings are present. "
            "Exit 2 means an input or write error."
        ),
    )
    dashboard.add_argument("current", type=Path, help="Saved current evidence JSON")
    dashboard.add_argument("--baseline", type=Path, help="Saved baseline evidence JSON")
    dashboard.add_argument(
        "--exceptions", type=Path, help="Local TOML finding exceptions"
    )
    dashboard.add_argument(
        "--output",
        type=Path,
        required=True,
        help="New HTML file (existing paths are refused)",
    )
    diff_command = commands.add_parser(
        "diff", help="Compare a saved baseline with the current evidence."
    )
    diff_command.add_argument(
        "baseline", type=Path, help="Saved baseline evidence JSON"
    )
    diff_command.add_argument("current", type=Path, help="Saved current evidence JSON")
    diff_command.add_argument("--format", choices=("text", "json"), default="text")
    diff_command.add_argument(
        "--exceptions", type=Path, help="Local TOML finding exceptions"
    )
    diff_command.add_argument(
        "--summary-file", type=Path, help="Append a short Markdown comparison summary"
    )
    contract_diff = commands.add_parser(
        "contract-diff", help="Compare declared operations and observed responses."
    )
    contract_diff.add_argument("baseline", type=Path)
    contract_diff.add_argument("current", type=Path)
    contract_diff.add_argument("--baseline-report", type=Path)
    contract_diff.add_argument("--current-report", type=Path)
    contract_diff.add_argument(
        "--format", choices=("text", "json", "markdown"), default="text"
    )
    for command in (check, inspect, plan, suite, scan_command):
        command.add_argument(
            "contract", type=Path, help="Local OpenAPI 3.0 or 3.1 JSON or YAML document"
        )
        command.add_argument(
            "--format", choices=("text", "json"), default="text", help="Output format"
        )
    check.add_argument("fixture", type=Path, help="Local JSON response fixture")
    for command in (plan, suite, scan_command):
        command.add_argument("config", type=Path, help="Local TOML plan configuration")
    args = parser.parse_args(argv)

    try:
        if args.command == "share":
            if args.share_action == "publish":
                print(
                    json.dumps(
                        publish_shared(
                            args.store, args.current, args.project, args.recipient
                        ),
                        indent=2,
                    )
                )
            elif args.share_action == "serve":
                serve(args.store, args.port)
            elif args.share_action == "read":
                shared = read_publication(
                    args.origin,
                    args.project,
                    args.publication,
                    args.recipient,
                    os.environ.get("ENDNEXT_SHARE_TOKEN", ""),
                )
                print(json.dumps(shared, indent=2))
            else:
                revoke(args.store, args.project, args.publication)
                print("Publication revoked.")
            return 0
        if args.command == "telemetry":
            print(
                json.dumps(
                    link_telemetry(args.current, args.trace, args.resource), indent=2
                )
            )
            return 0
        if args.command in {"graphql", "grpc"}:
            payload, code = check_protocol(
                args.command,
                args.description,
                args.response,
                args.operation,
                engine_version,
            )
            print(payload)
            return code
        if args.command == "plugin":
            if args.plugin_action == "install":
                print(f"Installed {install_rule(args.store, args.file)}.")
                return 0
            if args.plugin_action == "disable":
                disable_rule(args.store, args.name)
                print("Rule disabled.")
                return 0
            payload, code = apply_rule(
                args.store, args.name, args.current, engine_version
            )
            print(payload)
            return code
        if args.command == "explain":
            print(
                json.dumps(
                    explain(
                        args.current,
                        args.baseline,
                        args.case,
                        args.provider,
                        args.model,
                        args.send,
                    ),
                    indent=2,
                )
            )
            return 0
        if args.command == "correlate":
            joined = correlate(args.scan_report, args.resilience_report)
            print(render_correlation(joined, output_format=args.format))
            return 0
        if args.command == "contract-diff":
            inventory = compare_contracts(
                args.baseline, args.current, args.baseline_report, args.current_report
            )
            print(
                json.dumps(inventory.document(), indent=2)
                if args.format == "json"
                else describe_contract_comparison(
                    inventory, markdown=args.format == "markdown"
                )
            )
            return 0
        if args.command == "diff":
            exceptions = (
                load_exceptions(args.exceptions, today=datetime.now(UTC).date())
                if args.exceptions is not None
                else None
            )
            delta = compare(
                SavedReport.load(args.baseline),
                SavedReport.load(args.current),
                exceptions=exceptions,
            )
            if args.summary_file is not None:
                for source in (args.baseline, args.current, args.exceptions):
                    if (
                        source is not None
                        and args.summary_file.exists()
                        and args.summary_file.samefile(source)
                    ):
                        raise InputError(
                            "Choose a summary-file separate from the comparison inputs."
                        )
                with args.summary_file.open("a", encoding="utf-8") as summary:
                    summary.write(render_summary(delta) + "\n")
            print(render_diff(delta, output_format=args.format))
            return delta.exit_code
        if args.command == "dashboard":
            model = load_dashboard(args.current, args.baseline, args.exceptions)
            publish_dashboard(args.output, render_dashboard(model))
            return 0
        if args.command == "report":
            if args.format == "sarif":
                if args.repo_root is not None and args.source_map is None:
                    raise InputError("--repo-root requires --source-map.")
                locations = (
                    SourceLocations.load(
                        args.source_map, args.repo_root or Path.cwd(), args.input_report
                    )
                    if args.source_map is not None
                    else None
                )
                print(
                    render_sarif(
                        load_dashboard(
                            args.input_report, args.baseline, args.exceptions
                        ),
                        engine_version,
                        locations,
                    )
                )
                return 0
            if args.source_map is not None or args.repo_root is not None:
                raise InputError("--source-map and --repo-root require --format sarif.")
            if args.baseline is not None or args.exceptions is not None:
                raise InputError(
                    "--baseline and --exceptions require --format sarif for report."
                )
            if args.format == "junit":
                print(
                    render_junit(
                        SavedReport.load(args.input_report, identify_artifact=True)
                    )
                )
                return 0
            print(
                render(
                    SavedReport.load(args.input_report),
                    markdown=args.format == "markdown",
                )
            )
            return 0
        if args.command == "resilience-generate":
            print(materialize_scenario(args.template, args.seed), end="")
            return 0
        if args.command == "resilience":
            return _show_resilience(
                Scenario.load(args.scenario), args.client, engine_version, args.format
            )
        if args.command == "resilience-proxy":
            return serve_proxy(
                Scenario.load(args.scenario, allow_forward=True),
                upstream=args.upstream,
                authorized=args.authorized,
                port=args.port,
                emit=lambda event: print(json.dumps(event), flush=True),
                observation=args.observation,
            )
        if args.command == "resilience-check":
            scenario = Scenario.load(args.scenario, allow_forward=True)
            return _show_resilience_check(
                scenario,
                ProxyTrace.load(args.trace, scenario),
                ClientObservation.load(args.observation),
                engine_version,
                args.format,
            )
        if args.command == "check":
            return _show_check(
                FixtureChecker(args.contract).check(args.fixture), args.format
            )
        contract = Contract.load(args.contract)
        if args.command == "inspect":
            _show_inventory(contract.inventory(), args.format)
            return 0
        config = PlanConfig.load(args.config)
        if args.command == "suite":
            return run_suite(contract, config, engine_version, args.format)
        if args.command == "plan":
            target = Target.load(config.target) if config.target is not None else None
            result = build_plan(
                contract.inventory(),
                config,
                allows_http=(lambda case: target.request(case) is not None)
                if target is not None
                else None,
                allows_writes=target is not None and target.writes,
            )
            _show_plan(result, args.format)
            return 0
        proxy_reference = _scan_proxy_reference(
            args.proxy_trace,
            args.proxy_observation,
            args.contract,
            args.config,
            *(case.fixture for case in config.cases if case.fixture is not None),
        )
        store = None
        if args.save_fixtures is not None:
            store = FixtureStore(
                args.save_fixtures,
                tuple(
                    secret
                    for _profile, variable, _origin in args.allow_credential
                    if (secret := os.environ.get(variable))
                ),
            )
            store.prepare(
                config.cases,
                (
                    args.contract,
                    args.config,
                    *(
                        case.fixture
                        for case in config.cases
                        if case.fixture is not None
                    ),
                ),
            )
        run = scan(
            contract,
            config,
            bearer_grants=frozenset(tuple(grant) for grant in args.allow_credential),
            allow_writes=args.allow_writes,
            proxy_run_id=proxy_reference.run_id
            if proxy_reference is not None
            else None,
            on_capture=store.save if store is not None else None,
        )
        if store is not None:
            suite_path = store.write_suite()
            print(
                f"Saved {len(store.saved)} fixtures"
                + (f" and {suite_path.name}" if suite_path is not None else "")
                + f" to {_terminal(str(args.save_fixtures))}."
                + (
                    f" {store.access_cases} access cases are checked only live"
                    " and were not saved."
                    if store.access_cases
                    else ""
                ),
                file=sys.stderr,
            )
        if run.measurement is not None:
            run.measurement.observation.save(args.proxy_observation)
        _show_scan(
            run, contract.digest, engine_version, args.format, proxy=proxy_reference
        )
        return run.exit_code
    except InputError as error:
        print(f"ERROR [input] {error}", file=sys.stderr)
        return 2
    except Exception:
        # Validator exceptions can include the entire response.
        print(
            "ERROR [execution] EndNext could not complete the command.", file=sys.stderr
        )
        return 2


def _show_resilience_json(
    scenario: Scenario,
    engine_version: str,
    run_id: str,
    source: str,
    assertions: tuple[Assertion, ...],
    details: dict[str, object],
) -> None:
    print(
        json.dumps(
            {
                "schema_version": "2",
                "engine_version": engine_version,
                "run_id": run_id,
                "scenario_digest": f"sha256:{scenario.digest}",
                **(
                    {"generation": asdict(scenario.generation)}
                    if scenario.generation is not None
                    else {}
                ),
                **details,
                "cases": [
                    {
                        "case": scenario.name,
                        "operation": asdict(DEPENDENCY_OPERATION),
                        "source": source,
                        "assertions": [asdict(assertion) for assertion in assertions],
                    }
                ],
                "counts": counts(assertions),
            },
            indent=2,
        )
    )


def _show_resilience_check(
    scenario: Scenario,
    trace: ProxyTrace,
    observation: ClientObservation,
    engine_version: str,
    output_format: str,
) -> int:
    assertions = assess_client(scenario, trace, observation)
    if output_format == "json":
        _show_resilience_json(
            scenario,
            engine_version,
            trace.run_id,
            "live_proxy",
            assertions,
            {
                "final_status": observation.status,
                "client_elapsed_ms": observation.elapsed_ms,
                "dependency_attempts": trace.attempts,
                "upstream_requests_sent": trace.upstream_requests_sent,
                "client_observation_digest": trace.observation_digest,
            },
        )
    else:
        print(f"{scenario.name} · proxy run {trace.run_id}")
        for assertion in assertions:
            print(f"  {assertion.verdict} {assertion.rule} · {assertion.reason}")
        print(format_counts(counts(assertions)))
    return resilience_exit_code(assertions)


def _show_resilience(
    scenario: Scenario, client: str, engine_version: str, output_format: str
) -> int:
    run = run_scenario(
        scenario, partial(demo_client, attempts=3 if client == "retry" else 1)
    )
    if output_format == "json":
        _show_resilience_json(
            scenario,
            engine_version,
            str(uuid4()),
            "simulated_http",
            run.assertions,
            {
                "client": client,
                "final_status": run.final_status,
                "simulated_elapsed_ms": run.elapsed_ms,
                "events": [asdict(event) for event in run.events],
            },
        )
    else:
        print(f"{scenario.name} · {client} client · simulated HTTP")
        for event in run.events:
            outcome = (
                f"HTTP {event.outcome}"
                if isinstance(event.outcome, int)
                else event.outcome
            )
            print(
                f"  Attempt {event.attempt} · {outcome} · {event.elapsed_ms} ms simulated"
            )
        for assertion in run.assertions:
            print(f"  {assertion.verdict} {assertion.rule} · {assertion.reason}")
        print(format_counts(counts(run.assertions)))
    return run.exit_code


def _show_check(result: CheckResult, output_format: str) -> int:
    if output_format == "json":
        print(json.dumps(result.to_report(), indent=2))
    else:
        assertion = result.assertion
        field = "" if assertion.field is None else f" at {assertion.field or '(root)'}"
        print(
            f"{assertion.verdict} {_operation_name(result.operation)} · {assertion.rule}{_terminal(field)}"
        )
        print(
            f"{assertion.reason} Observation: imported fixture, HTTP {result.status}."
        )
        for detail in result.assertions:
            if detail is not assertion:
                location = (
                    "" if detail.field is None else f" at {detail.field or '(root)'}"
                )
                print(
                    f"  {detail.verdict} {detail.rule}{_terminal(location)} · {detail.reason}"
                )
        if any(detail.truncated for detail in result.assertions):
            print("Schema findings were truncated. Additional problems may remain.")
        print(format_counts(counts(result.assertions)))
    return result.exit_code


def _show_inventory(inventory: Inventory, output_format: str) -> None:
    if output_format == "json":
        print(json.dumps(asdict(inventory), indent=2))
        return
    if inventory.declared_security is not None:
        print("Contract security " + json.dumps(inventory.declared_security))
    if not inventory.operations:
        print("No operations declared in paths.")
    for entry in inventory.operations:
        print(_operation_name(entry.operation))
        if entry.request_media_types:
            print("  Request " + _terminal(", ".join(entry.request_media_types)))
        for status, media_types in entry.response_media_types.items():
            print(
                "  Response " + _terminal(f"{status} {', '.join(media_types)}".rstrip())
            )
        if entry.declared_security is not None:
            print("  Operation security " + json.dumps(entry.declared_security))
        if entry.required_query_parameters:
            print(
                "  Required query "
                + _terminal(", ".join(entry.required_query_parameters))
            )


def _operation_name(operation: Operation) -> str:
    name = f"{operation.method} {operation.path_template}"
    if operation.operation_id:
        name += f" ({operation.operation_id})"
    return _terminal(name)


_PLAN_REMEDIES = {
    "authentication_required": (
        "add auth_profile with expected_status to check the authenticated response"
    ),
    "required_query_parameters_missing": (
        "set query_parameters for each required query parameter listed by inspect"
    ),
    "path_parameters_missing_or_invalid": (
        "set path_parameters for every placeholder in the path template"
    ),
    "parameter_source_skipped": (
        "the case its parameters read from is skipped; plan that case first"
    ),
    "writes_not_allowed": (
        "set allow_writes = true in [target] and pass --allow-writes to scan"
    ),
    "http_requires_positive_status": "set expected_status to a 2xx status",
}


def _show_plan(plan: Plan, output_format: str) -> None:
    if output_format == "json":
        print(json.dumps({"schema_version": "1", **asdict(plan)}, indent=2))
        return
    for entry in plan.operations:
        selection = "selected" if entry.selected else "excluded"
        access = (
            "anonymous allowed" if entry.allows_anonymous else "authentication required"
        )
        print(f"{_operation_name(entry.operation)} ({selection}, {access})")
        if not entry.cases:
            print("  No cases configured.")
        for case in entry.cases:
            profile = ""
            if case.auth_profile and case.expected_access is not None:
                profile = f" · {case.auth_profile} expects {case.expected_access}"
            elif case.auth_profile:
                profile = f" · {case.auth_profile} expects HTTP {case.expected_status}"
            if case.reason is not None:
                remedy = _PLAN_REMEDIES.get(case.reason)
                print(
                    f"  SKIPPED {case.name} [{case.source}]{profile} · {case.reason.replace('_', ' ')}"
                    + (f" · {remedy}" if remedy else "")
                )
            else:
                print(
                    f"  PLANNED {case.name} [{case.source}]{profile} · "
                    f"{case.request_cost} requests, {len(case.candidate_rules)} candidate assertions"
                )
                for rule in case.candidate_rules:
                    print(f"    {rule.rule} · {rule.condition}")
    if any(
        case.expected_access is not None
        for entry in plan.operations
        for case in entry.cases
    ):
        statuses = ", ".join(str(status) for status in plan.deny_statuses)
        print(f"Access cases treat HTTP {statuses} as deny.")
    print(
        f"{len(plan.operations)} operations · {plan.cases_planned} planned cases · "
        f"{plan.cases_skipped} skipped · {plan.requests_planned}/{plan.request_budget} requests · "
        f"{plan.candidate_assertions} candidate assertions"
    )


def _scan_proxy_reference(
    trace: Path | None, observation: Path | None, *inputs: Path
) -> ProxyReference | None:
    if trace is None and observation is None:
        return None
    if trace is None or observation is None:
        raise InputError(
            "A correlated scan requires both --proxy-trace and --proxy-observation."
        )
    if observation.resolve() in {path.resolve() for path in (trace, *inputs)}:
        raise InputError(
            "The proxy observation output must differ from all scan inputs."
        )
    return ProxyReference.load(trace)


def _show_scan(
    run: ScanRun,
    digest: str,
    engine_version: str,
    output_format: str,
    *,
    proxy: ProxyReference | None = None,
) -> None:
    totals = counts(assertion for case in run.cases for assertion in case.assertions)
    if output_format == "json":
        payload = asdict(run)
        del payload["measurement"]
        for case, document in zip(run.cases, payload["cases"], strict=True):
            document["assertions"] = [
                assertion.to_report() for assertion in case.assertions
            ]
            if case.assertion is not None:
                document["assertion"] = case.assertion.to_report()
        if proxy is not None and run.measurement is not None:
            payload["proxy_observation"] = {
                **asdict(proxy),
                "case": run.measurement.case,
                "client_observation_digest": run.measurement.observation.digest,
            }
        print(
            json.dumps(
                {
                    "schema_version": report_version(
                        item for case in run.cases for item in case.assertions
                    ),
                    "engine_version": engine_version,
                    "run_id": str(uuid4()),
                    "contract_digest": f"sha256:{digest}",
                    **payload,
                    "counts": totals,
                },
                indent=2,
            )
        )
        return
    for case in run.cases:
        profile = f" [{case.auth_profile}]" if case.auth_profile else ""
        print(
            f"{case.state} {_operation_name(case.operation)} · {case.case}{profile} · {case.reason}"
        )
        for assertion in case.assertions:
            print(f"  {assertion.verdict} {assertion.rule} · {assertion.reason}")
    print(
        f"{run.requests_sent} requests sent · "
        f"{run.requests_attempted}/{run.request_budget} attempts"
    )
    if proxy is not None and run.measurement is not None:
        print(f"Proxy run {proxy.run_id} · {run.measurement.case}")
    print(format_counts(totals))


if __name__ == "__main__":
    raise SystemExit(main())
