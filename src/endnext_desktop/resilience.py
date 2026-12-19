"""Desktop access to scenario generation, observation and correlation."""

import json
import signal
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from endnext.inputs import MAX_BYTES, InputError, Json, JsonObject, decode_json
from endnext.policy import Target
from endnext.resilience_evidence import ClientObservation, ProxyReference
from endnext.resilience_scenario import Scenario, materialize_scenario

type Invoke = Callable[[list[str], Path], bytes]
type Start = Callable[[list[str], Path], subprocess.Popen[bytes]]


@dataclass
class Proxy:
    project: str
    process: subprocess.Popen[bytes]
    folder: tempfile.TemporaryDirectory[str]
    upstream: str

    @property
    def path(self) -> Path:
        return Path(self.folder.name)

    def trace(self) -> str:
        return (
            (self.path / "trace.jsonl")
            .read_bytes()[:MAX_BYTES]
            .decode("utf-8", "replace")
        )

    def stop(self) -> None:
        if self.process.poll() is None:
            if sys.platform == "win32":
                self.process.terminate()
            else:
                self.process.send_signal(signal.SIGINT)
            try:
                self.process.wait(6)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()

    def status(self) -> JsonObject:
        trace = self.trace()
        events: list[Json] = []
        for line in trace.splitlines(keepends=True):
            if line.endswith("\n"):
                events.append(decode_json(line.encode(), "proxy event"))
        state = self.process.poll()
        if not events and state is not None:
            raise InputError(
                (self.path / "error")
                .read_bytes()[:2048]
                .decode("utf-8", "replace")
                .strip()
                or "The proxy could not start."
            )
        return {
            "running": state is None,
            "events": events,
            "upstream": self.upstream,
            "linked": (self.path / "client.json").is_file(),
        }


def scenario_document(data: JsonObject) -> str:
    def step(raw: Json) -> str:
        if not isinstance(raw, dict):
            raise InputError("Each step must specify an outcome.")
        outcome, delay = raw.get("outcome"), raw.get("delay_ms", 0)
        if type(outcome) is not int and outcome not in (
            "timeout",
            "disconnect",
            "forward",
        ):
            raise InputError("Choose an HTTP status, timeout, disconnect or forward.")
        if type(delay) is not int or not 0 <= delay <= 5000:
            raise InputError("Set the step delay between 0 and 5000 milliseconds.")
        return f"outcome = {json.dumps(outcome)}, delay_ms = {delay}"

    name = data.get("name")
    if not isinstance(name, str):
        raise InputError("Name the scenario.")
    lines = [f"name = {json.dumps(name)}"]
    for name in (
        "expected_status",
        "min_attempts",
        "max_attempts",
        "recovery_budget_ms",
    ):
        value = data.get(name)
        if type(value) is not int:
            raise InputError(f"Enter an integer for {name.replace('_', ' ')}.")
        lines.append(f"{name} = {value}")
    steps = data.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 20:
        raise InputError("Add between 1 and 20 scenario steps.")
    for raw in steps:
        lines.append("\n[[steps]]")
        alternatives = raw.get("alternatives") if isinstance(raw, dict) else None
        if isinstance(alternatives, list) and 2 <= len(alternatives) <= 20:
            lines.append(
                "alternatives = ["
                + ", ".join("{ " + step(item) + " }" for item in alternatives)
                + "]"
            )
        else:
            lines.extend(step(raw).split(", "))
    return "\n".join(lines) + "\n"


def inspect_scenario(path: Path) -> JsonObject:
    content = path.read_bytes()
    try:
        document = tomllib.loads(content.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise InputError(
            "The resilience scenario contains invalid UTF-8 TOML."
        ) from None
    steps = document.get("steps")
    template = isinstance(steps, list) and any(
        isinstance(step, dict) and "alternatives" in step for step in steps
    )
    if template:
        # Validate every alternative using the same parser as seeded generation.
        try:
            materialize_scenario(path, 0)
        except InputError as error:
            # The preview has no seed yet. A different concrete selection can fit the limit.
            if str(error) != "The scenario exceeds 60000 ms of simulated latency.":
                raise
    else:
        Scenario.load(path, allow_forward=True)
    return {
        "name": document["name"],
        "template": template,
        "editor": {
            key: value for key, value in document.items() if key != "generation"
        },
    }


class Resilience:
    def __init__(self, work: Path, invoke: Invoke, start: Start):
        self.work = work
        self.invoke = invoke
        self.start = start
        self.proxies: dict[str, Proxy] = {}

    def close(self) -> None:
        for proxy in self.proxies.values():
            proxy.stop()
            proxy.folder.cleanup()
        self.proxies.clear()

    def action(
        self,
        path: str,
        project: str,
        data: JsonObject,
        scan: bytes | None,
        measured: bytes | None,
    ) -> object:
        proxy = self.proxies.get(project)
        action = path.rsplit("/", 1)[-1]

        def text(key: str, alternative: str = "") -> str:
            value = data.get(key, alternative)
            if not isinstance(value, str) or len(value.encode()) > MAX_BYTES:
                raise InputError(f"Supply {key.replace('_', ' ')} within 1 MiB.")
            return value

        if action == "proxy-status":
            return proxy.status() if proxy else {"running": False, "events": []}
        if action == "proxy-stop":
            if proxy is not None:
                proxy.stop()
                return proxy.status()
            raise InputError("Start a proxy for this project.")
        if action == "proxy-trace":
            if proxy is None:
                raise InputError("Start a proxy or upload a saved trace.")
            return {
                "text": proxy.trace(),
                "name": "proxy-trace.jsonl",
                "type": "application/jsonl",
            }
        if action == "proxy-link":
            if proxy is None:
                raise InputError("Start the proxy before linking an observation.")
            observation_bytes = (
                measured if measured is not None else text("observation").encode()
            )
            observation = ClientObservation.from_document(
                decode_json(observation_bytes, "client observation")
            )
            reference = ProxyReference.load(proxy.path / "trace.jsonl")
            if observation.run_id != reference.run_id:
                raise InputError(
                    "The client observation belongs to a different proxy run."
                )
            observation.save(proxy.path / "client.json")
            return proxy.status()

        if action == "proxy-start":
            if proxy is not None and proxy.process.poll() is None:
                return proxy.status()
            if sum(item.process.poll() is None for item in self.proxies.values()) >= 2:
                raise InputError("Two local proxies are already running.")
            if data.get("authorized") is not True:
                raise InputError("Confirm authorization for the upstream dependency.")
            upstream = str(
                Target.load(
                    {
                        "origin": text("upstream"),
                        "path_prefix": "/dependency",
                        "authorized": True,
                    }
                ).origin
            )
            port = data.get("port", 0)
            if type(port) is not int or not 0 <= port <= 65535:
                raise InputError("Choose a port from 0 to 65535.")
            folder = tempfile.TemporaryDirectory(dir=self.work)
            target = Path(folder.name)
            try:
                (target / "scenario.toml").write_text(
                    text("scenario"), encoding="utf-8"
                )
                process = self.start(
                    [
                        "resilience-proxy",
                        "scenario.toml",
                        "--upstream",
                        upstream,
                        "--authorized",
                        "--port",
                        str(port),
                        "--observation",
                        "client.json",
                    ],
                    target,
                )
            except Exception:
                folder.cleanup()
                raise
            if proxy is not None:
                proxy.folder.cleanup()
            self.proxies[project] = Proxy(project, process, folder, upstream)
            return {"running": True, "events": []}

        with tempfile.TemporaryDirectory(dir=self.work) as temp:
            target = Path(temp)
            scenario = data.get("scenario")
            content = (
                scenario_document(scenario)
                if isinstance(scenario, dict)
                else text("scenario")
            )
            scenario_path = target / "scenario.toml"
            scenario_path.write_text(content, encoding="utf-8")
            if action == "inspect":
                return inspect_scenario(scenario_path)
            if action in {"generate", "scenario"}:
                seed = text("seed")
                if action == "generate" or seed:
                    if not seed.isascii() or not seed.isdecimal() or len(seed) > 19:
                        raise InputError("Enter an integer seed from 0 to 2⁶³ − 1.")
                    content = self.invoke(
                        ["resilience-generate", "scenario.toml", "--seed", seed], target
                    ).decode()
                    scenario_path.write_text(content, encoding="utf-8")
                parsed = Scenario.load(scenario_path, allow_forward=True)
                steps = [
                    {"outcome": item.outcome, "delay_ms": item.delay_ms}
                    for item in parsed.steps
                ]
                return {
                    "name": parsed.name,
                    "text": content,
                    "steps": steps,
                    "seed": str(parsed.generation.seed) if parsed.generation else None,
                }
            if action == "simulate":
                client = text("client")
                if client not in {"single", "retry"}:
                    raise InputError("Choose a demo client.")
                args = ["resilience", "scenario.toml", "--client", client]
            elif action == "assess":
                (target / "trace.jsonl").write_text(
                    text("trace") or (proxy.trace() if proxy else ""), encoding="utf-8"
                )
                observation_bytes = (
                    measured if measured is not None else text("observation").encode()
                )
                (target / "client.json").write_bytes(observation_bytes)
                args = [
                    "resilience-check",
                    "scenario.toml",
                    "trace.jsonl",
                    "client.json",
                ]
            elif action == "correlate":
                (target / "scan.json").write_bytes(
                    scan if scan is not None else text("scan").encode()
                )
                (target / "assessment.json").write_text(
                    text("assessment"), encoding="utf-8"
                )
                args = ["correlate", "scan.json", "assessment.json"]
            else:
                raise InputError("Choose a resilience action.")
            output_format = text("format", "json")
            if output_format not in {"text", "json"}:
                raise InputError("Choose JSON or text output.")
            result = self.invoke([*args, "--format", output_format], target).decode()
            artifact: JsonObject = {
                "text": result,
                "name": f"endnext-{action}."
                + ("json" if output_format == "json" else "txt"),
                "type": "application/json" if output_format == "json" else "text/plain",
            }
            if output_format == "json" and data.get("include_text") is True:
                artifact["plain"] = {
                    "text": self.invoke([*args, "--format", "text"], target).decode(),
                    "name": f"endnext-{action}.txt",
                    "type": "text/plain",
                }
            return artifact
