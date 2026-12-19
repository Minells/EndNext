"""Transactional desktop project storage and bounded worker lifecycle."""

import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock, Thread
from typing import BinaryIO
from uuid import uuid4

from endnext.inputs import MAX_BYTES, InputError, Json, JsonObject, decode_json
from endnext.planner import MAX_CASES
from endnext.policy import Target
from endnext.resilience_evidence import ProxyReference

from . import archive, history, recent
from .actions import comparable_reference, review, saved_report
from .example import example
from .resilience import Resilience
from .traffic import capture_index, case_options, fixture_for, read_har, read_postman

_ID = re.compile(r"[0-9a-f]{32}")
_PROFILE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}")
_TOKEN = re.compile(r"[A-Za-z0-9._~+/-]+=*")


def string(data: JsonObject, key: str, default: str = "") -> str:
    value = data.get(key, default)
    if not isinstance(value, str):
        raise InputError(f"Enter a valid {key.replace('_', ' ')}.")
    return value


def object_value(value: Json) -> JsonObject:
    if not isinstance(value, dict):
        raise InputError("Choose a valid record.")
    return value


def stamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _command(args: list[str]) -> list[str]:
    prefix = (
        [sys.executable]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-I", "-m", "endnext_desktop"]
    )
    return [*prefix, "--worker", *args]


def _environment(secrets: dict[str, str] | None = None) -> dict[str, str]:
    keys = {"SYSTEMROOT", "TMPDIR", "TEMP", "TMP", "__PYVENV_LAUNCHER__"}
    return {**{k: v for k, v in os.environ.items() if k in keys}, **(secrets or {})}


def _child(
    args: list[str],
    folder: Path,
    output: BinaryIO,
    errors: BinaryIO,
    secrets: dict[str, str] | None = None,
) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        _command(args),
        cwd=folder,
        stdin=subprocess.DEVNULL,
        stdout=output,
        stderr=errors,
        env=_environment(secrets),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def invoke(action: str, args: list[str], folder: Path, *, timeout: float = 30) -> bytes:
    with (folder / "out").open("w+b") as output, (folder / "err").open("w+b") as errors:
        with _child([action, *args], folder, output, errors) as process:
            try:
                status = process.wait(timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                raise InputError(
                    "EndNext reached the processing deadline. Try a smaller input."
                ) from None
        output.seek(0)
        errors.seek(0)
        result = output.read(32 * MAX_BYTES + 1)
        if len(result) > 32 * MAX_BYTES:
            raise InputError("The generated output exceeds the desktop result limit.")
        if not result and status:
            error = errors.read(2048).decode("utf-8", "replace").strip()
            raise InputError(error or "EndNext could not complete the isolated worker.")
        return result


class Workspace:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = RLock()
        self.db = sqlite3.connect(root / "projects.sqlite3", check_same_thread=False)
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA journal_mode = WAL")
        self.work = root / "work"
        self.work.mkdir(mode=0o700, exist_ok=True)
        self.active: dict[str, subprocess.Popen[bytes]] = {}
        self.watchers: dict[str, Thread] = {}
        self.credentials: dict[tuple[str, str, str], str] = {}
        self.previews: dict[str, tuple[str, str, float, str]] = {}
        self.traffic_previews: dict[str, tuple[str, bool]] = {}
        self._migrate()
        self._recover()
        self.resilience = Resilience(
            self.work,
            lambda args, folder: invoke("cli", args, folder, timeout=75),
            self._start_proxy,
        )

    @staticmethod
    def _start_proxy(args: list[str], folder: Path) -> subprocess.Popen[bytes]:
        with (
            (folder / "trace.jsonl").open("wb") as trace,
            (folder / "error").open("wb") as error,
        ):
            return _child(["cli", *args], folder, trace, error)

    def _migrate(self) -> None:
        schema = self.db.execute("PRAGMA user_version").fetchone()[0]
        if schema not in (0, 1, 2, 3):
            raise InputError("This project store requires a newer EndNext version.")
        if schema == 0:
            with self.db:
                self.db.executescript("""
                    BEGIN IMMEDIATE;
                    CREATE TABLE projects (id TEXT PRIMARY KEY, changed TEXT NOT NULL, payload TEXT NOT NULL, contract BLOB NOT NULL);
                    CREATE TABLE runs (id TEXT PRIMARY KEY, project TEXT REFERENCES projects(id), started TEXT NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL, evidence BLOB, observation BLOB);
                    CREATE INDEX runs_project ON runs(project, started DESC);
                    CREATE TABLE revisions (project TEXT REFERENCES projects(id), digest TEXT, extension TEXT NOT NULL, document BLOB NOT NULL, PRIMARY KEY(project, digest));
                    PRAGMA user_version = 1;
                    COMMIT;
                """)
        if schema < 3:
            recent.migrate(self.db, schema)

    def _recover(self) -> None:
        with self.db:
            for sequence, project, run, payload in self.db.execute(
                "SELECT rowid, project, id, payload FROM runs WHERE state IN ('running','cancelling')"
            ).fetchall():
                report = self._read_output(self.work / run / "progress.json")
                metadata = decode_json(payload.encode(), "run")
                recent.record(
                    self.db, sequence, project, run, "interrupted", metadata, report
                )
                self.db.execute(
                    "UPDATE runs SET state='interrupted', evidence=?, payload=? WHERE id=?",
                    (report, json.dumps(metadata), run),
                )
        for child in self.work.iterdir():
            if child.is_dir() and _ID.fullmatch(child.name):
                shutil.rmtree(child)

    def _project(self, identifier: str) -> tuple[JsonObject, bytes]:
        row = self.db.execute(
            "SELECT payload, contract FROM projects WHERE id=?", (identifier,)
        ).fetchone()
        if row is None:
            raise InputError("This project is no longer available. Return to projects.")
        return decode_json(row[0].encode(), "project"), bytes(row[1])

    def _save(self, project: JsonObject, contract: bytes) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO projects VALUES (?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET changed=excluded.changed, payload=excluded.payload, contract=excluded.contract",
                (project["id"], stamp(), json.dumps(project), contract),
            )
            self.db.execute(
                "INSERT OR IGNORE INTO revisions VALUES (?, ?, ?, ?)",
                (project["id"], project["digest"], project["extension"], contract),
            )

    def _connect(self, data: JsonObject, prior: JsonObject | None = None) -> JsonObject:
        address = string(data, "address")
        document = string(data, "document")
        extension = "yaml" if data.get("extension") == "yaml" else "json"
        with tempfile.TemporaryDirectory(dir=self.work) as temp:
            folder = Path(temp)
            if not address:
                content = document.encode()
                if not 0 < len(content) <= MAX_BYTES:
                    raise InputError("Choose an OpenAPI file under 1 MiB.")
                (folder / f"contract.{extension}").write_bytes(content)
            (folder / "request.json").write_text(
                json.dumps(
                    {
                        "address": address,
                        "schema_only": data.get("schema_only"),
                        "extension": extension,
                    }
                ),
                encoding="utf-8",
            )
            project = decode_json(invoke("connect", [str(folder)], folder), "inventory")
            contract = (folder / f"contract.{project['extension']}").read_bytes()
        project.update(
            {
                "id": uuid4().hex,
                "cases": {},
                "fixtures": {},
                "profiles": [],
                "baseline": "",
                "budget": 20,
                "exceptions": "",
                "scenarios": {},
            }
        )
        if prior is not None:
            for key in (
                "id",
                "cases",
                "fixtures",
                "profiles",
                "baseline",
                "budget",
                "exceptions",
                "scenarios",
            ):
                project[key] = prior[key]
            if prior["digest"] != project["digest"] or "review_digest" in prior:
                project["review_digest"] = prior.get("review_digest", prior["digest"])
            if prior["origin"] == project["origin"]:
                project["prefix"] = prior["prefix"]
            if "traffic_sources" in prior:
                project["traffic_sources"] = prior["traffic_sources"]
        self._save(project, contract)
        return project

    def _config(
        self, project: JsonObject, data: JsonObject, folder: Path, *, action: str
    ) -> JsonObject:
        selected = data.get("cases")
        if not isinstance(selected, list) or not selected or len(selected) > MAX_CASES:
            raise InputError(
                "Select between 1 and 256 cases. For a larger suite, run smaller groups with the same case names and keep a baseline for each group."
            )
        budget = data.get("budget", project["budget"])
        if type(budget) is not int or not 0 <= budget <= 20:
            raise InputError("Choose a budget from 0 to 20 requests.")
        available = self._cases(project)
        selected_ops = set()
        operations = project["operations"]
        assert isinstance(operations, list)
        by_key = {
            string(raw, "key"): raw for raw in operations if isinstance(raw, dict)
        }
        blocked: list[Json] = []
        cases: list[Json] = []
        profiles: JsonObject = {}
        for name in selected:
            if not isinstance(name, str) or name not in available:
                raise InputError(
                    "A selected case is unavailable. Review the current contract."
                )
            case = dict(available[name])
            case.pop("enabled", None)
            operation = string(case, "operation")
            selected_ops.add(operation)
            parameters = by_key[operation]["parameters"]
            assert isinstance(parameters, list)
            query = object_value(case.get("query_parameters", {}))
            if case["source"] == "http" and any(
                isinstance(parameter, dict)
                and parameter.get("location") == "query"
                and parameter.get("required") is True
                and query.get(str(parameter["name"])) in (None, "")
                for parameter in parameters
            ):
                blocked.append(name)
            fixture = case.pop("fixture", None)
            if isinstance(fixture, str):
                evidence = object_value(project["fixtures"]).get(fixture)
                if evidence is not None:
                    # Filenames are generated by the application and never come from an upload.
                    filename = f"fixture-{fixture}.json"
                    (folder / filename).write_text(
                        json.dumps(evidence, ensure_ascii=False), encoding="utf-8"
                    )
                    case["fixture"] = filename
            profile = case.get("auth_profile")
            if isinstance(profile, str):
                profiles[profile] = {"bearer_env": self._environment_name(profile)}
            cases.append(case)
        config: JsonObject = {
            "select": list(sorted(selected_ops)),
            "cases": cases,
            "request_budget": budget,
            "auth_profiles": profiles,
            "hold_http": blocked,
            "offline_only": data.get("kind") == "suite",
        }
        if project["origin"] and action != "suite" and data.get("kind") != "suite":
            config["target"] = {
                "authorized": True,
                "origin": project["origin"],
                "path_prefix": project["prefix"],
            }
        return config

    @staticmethod
    def _environment_name(profile: str) -> str:
        return "ENDNEXT_DESKTOP_" + profile.encode().hex()

    @staticmethod
    def _cases(project: JsonObject) -> dict[str, JsonObject]:
        cases: dict[str, JsonObject] = {}
        operations = project["operations"]
        assert isinstance(operations, list)
        known = set()
        for raw in operations:
            operation = object_value(raw)
            key = string(operation, "key")
            known.add(key)
            if not key.startswith("GET ") or not project["origin"]:
                continue
            name = "live-" + hashlib.sha256(key.encode()).hexdigest()[:16]
            responses = object_value(operation["response_media_types"])
            positives = [
                int(code)
                for code in responses
                if len(code) == 3
                and code.startswith("2")
                and code.isascii()
                and code.isdecimal()
            ]
            case: JsonObject = {
                "name": name,
                "operation": key,
                "source": "http",
                "path_parameters": {},
                "query_parameters": {},
            }
            if len(positives) == 1:
                case["expected_status"] = positives[0]
            cases[name] = case
        for name, raw in object_value(project["cases"]).items():
            case = object_value(raw)
            if case["operation"] in known:
                cases[name] = case
        return cases

    def _prepare(
        self,
        project: JsonObject,
        contract: bytes,
        data: JsonObject,
        folder: Path,
        action: str,
    ) -> JsonObject:
        extension = string(project, "extension")
        (folder / f"contract.{extension}").write_bytes(contract)
        config = self._config(project, data, folder, action=action)
        (folder / "request.json").write_text(
            json.dumps({"extension": extension, "config": config}), encoding="utf-8"
        )
        return config

    @staticmethod
    def _preview_digest(project: JsonObject, config: JsonObject) -> str:
        return hashlib.sha256(
            json.dumps([project["digest"], config], sort_keys=True).encode()
        ).hexdigest()

    def _preview(
        self, project: JsonObject, contract: bytes, data: JsonObject
    ) -> JsonObject:
        with tempfile.TemporaryDirectory(dir=self.work) as temp:
            folder = Path(temp)
            config = self._prepare(project, contract, data, folder, "plan")
            plan = decode_json(invoke("plan", [temp], folder), "plan")
        if data.get("summary") is True:
            return plan
        now = time.monotonic()
        self.previews = {key: val for key, val in self.previews.items() if val[2] > now}
        if len(self.previews) >= 128:
            self.previews.pop(next(iter(self.previews)))
        ticket = secrets.token_urlsafe(24)
        self.previews[ticket] = (
            string(project, "id"),
            self._preview_digest(project, config),
            now + 900,
            "",
        )
        plan["ticket"] = ticket
        return plan

    def _run(
        self, project: JsonObject, contract: bytes, data: JsonObject
    ) -> JsonObject:
        identifier = string(project, "id")
        active = self.db.execute(
            "SELECT id FROM runs WHERE project=? AND state IN ('running','cancelling')",
            (identifier,),
        ).fetchone()
        if active:
            return {"id": str(active[0]), "state": "running"}
        if len(self.active) >= 2:
            raise InputError("Two runs are already active. Wait for one to finish.")
        action = string(data, "kind")
        if action not in {"suite", "scan", "check"}:
            raise InputError("Choose a live run or an offline suite.")
        if action == "scan" and (
            data.get("authorized") is not True or not project["origin"]
        ):
            raise InputError("Approve the local GET requests before running them.")
        ticket = string(data, "ticket")
        authorization = self.previews.get(ticket)
        if action == "scan" and (
            authorization is None
            or authorization[0] != identifier
            or authorization[2] <= time.monotonic()
        ):
            raise InputError("Review the live plan again before sending requests.")
        if authorization is not None and authorization[3]:
            return {"id": authorization[3], "state": "already started"}
        run = uuid4().hex
        folder = self.work / run
        folder.mkdir(mode=0o700)
        try:
            config = self._prepare(project, contract, data, folder, action)
            if authorization is not None and authorization[1] != self._preview_digest(
                project, config
            ):
                raise InputError(
                    "The execution plan changed. Review the current selection and try again."
                )
            profiles = object_value(config["auth_profiles"])
            env = {
                self._environment_name(profile): token
                for profile in profiles
                if (
                    token := self.credentials.get(
                        (identifier, string(project, "origin"), profile)
                    )
                )
                is not None
            }
            trace = string(data, "trace")
            proxy_run = ""
            if data.get("use_proxy") is True:
                proxy = self.resilience.proxies.get(identifier)
                if proxy is None or proxy.process.poll() is not None:
                    raise InputError("Start a live proxy before linking this scan.")
                trace = proxy.trace()
                proxy_run = ProxyReference.load(proxy.path / "trace.jsonl").run_id
            if trace:
                if len(trace.encode()) > MAX_BYTES:
                    raise InputError("The trace exceeds 1 MiB.")
                (folder / "trace.jsonl").write_text(trace, encoding="utf-8")
            chosen = config["cases"]
            assert isinstance(chosen, list)
            scope = {
                "cases": data["cases"],
                "operations": sorted(
                    {string(object_value(case), "operation") for case in chosen}
                ),
                "kind": action,
                "scope": "single case" if len(chosen) == 1 else "selection",
                "digest": project["digest"],
                "environment": project["origin"]
                if action == "scan"
                else "Offline fixtures",
                "prefix": project["prefix"],
                "budget": config["request_budget"],
            }
            if proxy_run:
                scope["proxy_run"] = proxy_run
            with self.db:
                self.db.execute(
                    "INSERT INTO runs VALUES (?, ?, ?, 'running', ?, NULL, NULL)",
                    (run, identifier, stamp(), json.dumps(scope)),
                )
            with (
                (folder / "report.json").open("wb") as output,
                (folder / "error").open("wb") as error,
            ):
                process = _child([action, str(folder)], folder, output, error, env)
            self.active[run] = process
            thread = Thread(
                target=self._finish,
                args=(run, process, folder, 90 if action == "scan" else 30),
            )
            self.watchers[run] = thread
            thread.start()
            if authorization is not None:
                self.previews[ticket] = (*authorization[:3], run)
        except Exception:
            with self.db:
                self.db.execute("DELETE FROM runs WHERE id=?", (run,))
            shutil.rmtree(folder)
            raise
        return {"id": run, "state": "running"}

    def _finish(
        self, run: str, process: subprocess.Popen[bytes], folder: Path, timeout: float
    ) -> None:
        timed_out = False
        try:
            process.wait(timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            process.kill()
            process.wait()
        with self.lock, self.db:
            sequence, project, state, payload = self.db.execute(
                "SELECT rowid,project,state,payload FROM runs WHERE id=?", (run,)
            ).fetchone()
            result = decode_json(payload.encode(), "run")
            report = self._read_output(folder / "report.json")
            result["exit_code"] = (
                process.returncode if process.returncode in (0, 1, 2) else 2
            )
            if state == "cancelling":
                state, report = "cancelled", self._read_output(folder / "progress.json")
            elif timed_out:
                state, report = "timed out", self._read_output(folder / "progress.json")
            elif report is None:
                state = "error"
                result["error"] = (folder / "error").read_bytes()[:2048].decode(
                    "utf-8", "replace"
                ).strip() or "No evidence was produced."
            else:
                state = "complete"
            observation = self._read_output(folder / "observation.json")
            recent.record(self.db, sequence, project, run, state, result, report)
            self.db.execute(
                "UPDATE runs SET state=?, payload=?, evidence=?, observation=? WHERE id=?",
                (state, json.dumps(result), report, observation, run),
            )
            self.active.pop(run, None)
            self.watchers.pop(run, None)
            shutil.rmtree(folder)

    @staticmethod
    def _read_output(path: Path) -> bytes | None:
        if not path.is_file() or not 0 < path.stat().st_size <= 32 * MAX_BYTES:
            return None
        return path.read_bytes()

    def _history(
        self, identifier: str, *, run: str = "", limit: int = 100
    ) -> list[JsonObject]:
        fields = "SELECT id,started,state,payload,evidence IS NOT NULL,observation IS NOT NULL FROM runs WHERE project=? "
        sql, params = (
            (fields + "AND id=?", (identifier, run))
            if run
            else (fields + "ORDER BY rowid DESC LIMIT ?", (identifier, limit))
        )
        return [
            {
                "id": run,
                "started": started,
                "state": state,
                "has_evidence": bool(has_evidence),
                "has_observation": bool(has_observation),
                **decode_json(payload.encode(), "run"),
            }
            for run, started, state, payload, has_evidence, has_observation in self.db.execute(
                sql, params
            )
        ]

    def _with_requested_run(
        self, identifier: str, run: str, baseline: str
    ) -> list[JsonObject]:
        entries = self._history(identifier)
        known = {entry["id"] for entry in entries if isinstance(entry.get("id"), str)}
        for selected in dict.fromkeys((run, baseline)):
            if not selected or selected in known:
                continue
            requested = self._history(identifier, run=selected)
            if not requested and selected == run:
                raise InputError(
                    "This saved run is no longer available. Return to projects or open the exported HTML."
                )
            entries.extend(requested)
        return entries

    def _load_run(self, identifier: str, run: str) -> tuple[bytes | None, bytes | None]:
        row = self.db.execute(
            "SELECT evidence,observation FROM runs WHERE project=? AND id=?",
            (identifier, run),
        ).fetchone()
        if row is None:
            raise InputError("Choose a run from this project's history.")
        return row[0], row[1]

    def _contract_review(self, project: JsonObject, run: str) -> JsonObject:
        identifier = string(project, "id")
        latest = string(project, "digest")
        baseline = string(project, "baseline")
        with tempfile.TemporaryDirectory(dir=self.work) as temp:
            folder = Path(temp)
            contracts: list[str] = []
            report_options: list[str] = []
            for side, run_id, fallback in (
                ("baseline", baseline, string(project, "review_digest", latest)),
                ("current", run, latest),
            ):
                report = self._load_run(identifier, run_id)[0] if run_id else None
                digest = fallback
                if report is not None:
                    document = decode_json(report, "report")
                    recorded = document.get("contract_digest")
                    if isinstance(recorded, str) and re.fullmatch(
                        r"sha256:[0-9a-f]{64}", recorded
                    ):
                        digest = recorded.removeprefix("sha256:")
                    evidence = folder / f"{side}-evidence.json"
                    evidence.write_bytes(report)
                    report_options.extend((f"--{side}-report", str(evidence)))
                revision = self.db.execute(
                    "SELECT extension, document FROM revisions WHERE project=? AND digest=?",
                    (identifier, digest),
                ).fetchone()
                if revision is None:
                    revision = self.db.execute(
                        "SELECT extension, document FROM revisions WHERE project=? AND digest=?",
                        (identifier, fallback),
                    ).fetchone()
                if revision is None:
                    raise InputError("The saved contract revision is unavailable.")
                extension, document = revision
                target = folder / f"{side}.{'yaml' if extension == 'yaml' else 'json'}"
                target.write_bytes(document)
                contracts.append(str(target))
            return decode_json(
                invoke(
                    "cli",
                    ["contract-diff", *contracts, *report_options, "--format", "json"],
                    folder,
                ),
                "contract comparison",
            )

    def _suggest_reference(self, identifier: str, run: str) -> JsonObject:
        row = self.db.execute(
            "SELECT rowid, payload, evidence FROM runs "
            "WHERE project=? AND id=? AND state='complete'",
            (identifier, run),
        ).fetchone()
        if row is None or row[2] is None:
            return {"compared": 0}
        sequence, payload, evidence = row
        current = decode_json(payload.encode(), "run")
        names = current.get("cases")
        if not isinstance(names, list) or not names:
            return {"compared": 0}
        selection = sorted(map(str, names))
        report = saved_report(evidence)
        candidates = self.db.execute(
            "SELECT id, started, payload FROM runs WHERE project=? AND rowid<? "
            "AND state='complete' AND evidence IS NOT NULL ORDER BY rowid DESC",
            (identifier, sequence),
        )
        for candidate, started, payload in candidates:
            metadata = decode_json(payload.encode(), "run")
            other_names = metadata.get("cases")
            if (
                not isinstance(other_names, list)
                or sorted(map(str, other_names)) != selection
                or any(
                    metadata.get(key) != current.get(key)
                    for key in ("kind", "environment", "prefix", "scope")
                )
            ):
                continue
            previous = self.db.execute(
                "SELECT evidence FROM runs WHERE id=?", (candidate,)
            ).fetchone()[0]
            try:
                compared = comparable_reference(report, saved_report(previous))
            except InputError:
                continue
            if compared:
                return {
                    "compared": compared,
                    "candidate": {"id": candidate, "started": started, **metadata},
                }
        return {"compared": 0}

    def _save_case(self, project: JsonObject, data: JsonObject) -> None:
        from endnext.inputs import Fixture
        from endnext.planner import PlanConfig

        raw_case = object_value(data.get("case"))
        case = {
            key: val
            for key, val in raw_case.items()
            if key
            in {
                "name",
                "operation",
                "source",
                "expected_status",
                "fixture",
                "path_parameters",
                "query_parameters",
                "auth_profile",
                "expected_access",
            }
        }
        name = string(case, "name")
        if data.get("create") is True and name in self._cases(project):
            raise InputError("That case name already exists. Choose a different name.")
        fixtures = object_value(project["fixtures"])
        if raw_case.get("enabled") is False:
            case["enabled"] = False
        fixture_id = case.get("fixture")
        if fixture_id is not None and (
            not isinstance(fixture_id, str)
            or not _ID.fullmatch(fixture_id)
            or fixture_id not in fixtures
        ):
            raise InputError("Choose a fixture already saved in this project.")
        if "observation" in data:
            observed = object_value(data["observation"])
            parsed = Fixture.from_document(observed, filename="editor.json")
            if data.get("create") is not None:
                if data.get("consent") is not True:
                    raise InputError(
                        "Confirm saving the captured response in this project."
                    )
                if (
                    f"{parsed.method.upper()} {parsed.path_template}"
                    != case["operation"]
                ):
                    raise InputError(
                        "Choose a response with the same method and path template as this operation."
                    )
            observed = {
                key: val
                for key, val in observed.items()
                if key
                in {
                    "case",
                    "method",
                    "path_template",
                    "path_parameters",
                    "status",
                    "media_type",
                    "body_state",
                    "body",
                    "identity",
                    "expected_access",
                    "expected_status",
                    "expected_cache_directive",
                    "sensitive",
                    "headers",
                    "acquired_at",
                }
            }
            observed["case"] = name
            headers = observed.get("headers")
            if isinstance(headers, dict):
                observed["headers"] = {
                    key: val
                    for key, val in headers.items()
                    if key.lower() == "cache-control"
                }
            if len(json.dumps(observed).encode()) > MAX_BYTES:
                raise InputError("The fixture exceeds 1 MiB.")
            fixture = uuid4().hex
            fixtures[fixture] = observed
            case["fixture"] = fixture
        profile = string(case, "auth_profile")
        if profile and profile not in project["profiles"]:  # type: ignore[operator]
            raise InputError("Choose a profile configured in Project settings.")
        PlanConfig.from_document(
            {
                "select": [case.get("operation")],
                "cases": [case],
                "auth_profiles": {
                    profile: {"bearer_env": self._environment_name(profile)}
                }
                if profile
                else {},
            },
            self.work,
        )
        operations = project["operations"]
        assert isinstance(operations, list)
        if not any(
            object_value(item)["key"] == case["operation"] for item in operations
        ):
            raise InputError("Choose an operation from this contract.")
        entries = object_value(project["cases"])
        if name not in entries and len(entries) >= MAX_CASES:
            raise InputError("The project has reached the 256-case limit.")
        entries[name] = case
        used = {object_value(item).get("fixture") for item in entries.values()}
        for key in list(fixtures):
            if key not in used:
                del fixtures[key]
        if len(json.dumps(fixtures).encode()) > 16 * MAX_BYTES:
            raise InputError("Saved project fixtures exceed 16 MiB.")

    def _recent_project(self, project: JsonObject) -> JsonObject:
        identifier = string(project, "id")
        runs = self._history(identifier, limit=1)
        newest = string(runs[0], "id") if runs else ""
        change = recent.latest(self.db, identifier, newest) if newest else None
        return {
            key: project[key]
            for key in ("id", "title", "origin", "version", "baseline")
        } | {
            "recent": runs[0] if runs else None,
            "change": change,
            "previous_unverified": recent.previous_unverified(
                self.db, identifier, newest, string(change, "run")
            )
            if change
            else [],
        }

    def dispatch(self, path: str, data: JsonObject) -> object:
        with self.lock:
            return self._dispatch(path, data)

    def _dispatch(self, path: str, data: JsonObject) -> object:
        if path == "/api/example":
            return example(self.work, string(data, "scenario", "regression"))
        if path == "/api/read-report":
            return review(
                self.work,
                string(data, "document").encode(),
                None,
                "",
                "html" if data.get("format") == "html" else "reader",
                None,
            )
        if path == "/api/projects":
            return [
                self._recent_project(decode_json(payload.encode(), "project"))
                for (payload,) in self.db.execute(
                    "SELECT payload FROM projects ORDER BY changed DESC, rowid DESC LIMIT 100"
                )
            ]
        if path == "/api/project-list":
            entries, next_page = history.project_page(self.db, data)
            return {
                "items": [self._recent_project(entry) for entry in entries],
                "next": next_page,
            }
        if path == "/api/backup":
            destination = string(data, "destination")
            archive.backup(self.db, destination, self.root)
            return {"destination": destination}
        if path == "/api/restore":
            destination = string(data, "destination")
            archive.restore(string(data, "source"), destination, self.root)
            return {"destination": destination}
        if path == "/api/connect":
            return self._connect(data)
        identifier = string(data, "project")
        project, contract = self._project(identifier)
        history_baseline = (
            string(project, "baseline") if data.get("include_baseline") is True else ""
        )
        if path == "/api/project":
            profiles = project["profiles"]
            assert isinstance(profiles, list)
            session_profiles = [
                name
                for name in profiles
                if isinstance(name, str)
                and (identifier, string(project, "origin"), name) in self.credentials
            ]
            result = dict(project)
            result.pop("fixtures")
            result.pop("traffic_sources", None)
            return {
                "project": result,
                "cases": self._cases(project),
                "session_profiles": session_profiles,
                "runs": self._with_requested_run(
                    identifier, string(data, "run"), history_baseline
                ),
            }
        if path.startswith("/api/resilience/"):
            previous = string(data, "run")
            scan, observed = (
                self._load_run(identifier, previous) if previous else (None, None)
            )
            resilience_result = self.resilience.action(
                path, identifier, data, scan, observed
            )
            if (
                path in {"/api/resilience/scenario", "/api/resilience/generate"}
                and data.get("save") is True
            ):
                if not isinstance(resilience_result, dict):
                    raise InputError("The scenario could not be saved.")
                scenarios = object_value(project["scenarios"])
                name = str(resilience_result["name"])
                if data.get("create") is True and name in scenarios:
                    raise InputError(
                        "That scenario name already exists. Choose a different name."
                    )
                scenarios[name] = resilience_result
                self._save(project, contract)
            return resilience_result
        if path == "/api/exception":
            self._exception(project, data)
            self._save(project, contract)
            return {"saved": True}
        if path == "/api/refresh":
            return self._connect(
                {
                    "address": project["schema_url"],
                    "schema_only": True,
                    "document": data.get("document", ""),
                    "extension": data.get("extension", project["extension"]),
                },
                project,
            )
        if path == "/api/offline-import":
            return self._offline_import(project, contract, data)
        if path in {
            "/api/har-preview",
            "/api/har-import",
            "/api/postman-preview",
            "/api/postman-import",
        }:
            kind, _, action = path.removeprefix("/api/").partition("-")
            return self._traffic_import(
                project, contract, data, kind=kind, preview=action == "preview"
            )
        if path == "/api/offline-export":
            return {
                "text": json.dumps(
                    {
                        "schema_version": "1",
                        "cases": list(object_value(project["cases"]).values()),
                        "fixtures": project["fixtures"],
                    },
                    indent=2,
                ),
                "name": "endnext-offline.json",
                "type": "application/json",
            }
        if path == "/api/capture":
            from endnext.inputs import Fixture

            capture = object_value(
                decode_json(string(data, "document").encode(), "observation")
            )
            capture_fixture = Fixture.from_document(capture, filename="capture.json")
            if data.get("consent") is not True:
                raise InputError(
                    "Confirm saving the captured response in this project."
                )
            case: JsonObject = {
                "name": capture_fixture.case,
                "operation": f"{capture_fixture.method.upper()} {capture_fixture.path_template}",
                "source": "fixture",
            }
            self._save_case(project, {"case": case, "observation": capture})
            self._save(project, contract)
            return {"case": capture_fixture.case}
        if path == "/api/case":
            self._save_case(project, data)
            self._save(project, contract)
            return self._cases(project)
        if path == "/api/fixture":
            entry = object_value(project["cases"]).get(string(data, "case"))
            fixture = object_value(entry).get("fixture")
            return object_value(project["fixtures"]).get(str(fixture))
        if path == "/api/settings":
            self._settings(project, data)
            self._save(project, contract)
            return {"saved": True}
        if path == "/api/plan":
            return self._preview(project, contract, data)
        if path == "/api/run":
            return self._run(project, contract, data)
        if path == "/api/run-list":
            return history.run_page(self.db, identifier, data)
        if path == "/api/history":
            return self._with_requested_run(
                identifier, string(data, "run"), history_baseline
            )
        if path == "/api/cancel":
            run = string(data, "run")
            self._load_run(identifier, run)
            if process := self.active.get(run):
                with self.db:
                    self.db.execute(
                        "UPDATE runs SET state='cancelling' WHERE id=?", (run,)
                    )
                process.kill()
            return {"cancelled": True}
        if path == "/api/reference-suggestion":
            return self._suggest_reference(identifier, string(data, "run"))
        if path == "/api/contract-review":
            return self._contract_review(project, string(data, "run"))
        if path in {"/api/review", "/api/export"}:
            report, observation = self._load_run(identifier, string(data, "run"))
            if report is None:
                report = self._read_output(
                    self.work / string(data, "run") / "progress.json"
                )
            if report is None:
                raise InputError("This run has no evidence yet.")
            baseline_id = string(project, "baseline")
            baseline = (
                self._load_run(identifier, baseline_id)[0] if baseline_id else None
            )
            return review(
                self.work,
                report,
                baseline,
                string(project, "exceptions"),
                string(data, "format"),
                observation,
            )
        if path == "/api/import-report":
            report = string(data, "document").encode()
            review(self.work, report, None, "", "text", None)
            with self.db:
                run = uuid4().hex
                saved = saved_report(report)
                operations = sorted(
                    {
                        f"{case.operation.method} {case.operation.path_template}"
                        for case in saved.cases
                    }
                )
                metadata: JsonObject = {
                    "kind": "import",
                    "scope": "imported report",
                    "operations": [operation for operation in operations],
                }
                recent.record(self.db, 0, identifier, run, "complete", metadata, report)
                self.db.execute(
                    "INSERT INTO runs VALUES (?, ?, ?, 'complete', ?, ?, NULL)",
                    (
                        run,
                        identifier,
                        stamp(),
                        json.dumps(metadata),
                        report,
                    ),
                )
            return {"id": run}
        raise InputError("Choose an available application action.")

    def _traffic_import(
        self,
        project: JsonObject,
        contract: bytes,
        data: JsonObject,
        *,
        kind: str,
        preview: bool,
    ) -> JsonObject:
        document = string(data, "document").encode()
        reader = read_har if kind == "har" else read_postman
        exchanges = reader(document, project)
        digest = hashlib.sha256(document).hexdigest()
        ticket = hashlib.sha256(
            f"{project['id']}:{project['digest']}:{kind}:{digest}".encode()
        ).hexdigest()
        saved = capture_index(project)
        proposals = [
            case_options(item, saved, kind, digest, number)
            for number, item in enumerate(exchanges, 1)
        ]
        if preview:
            while len(self.traffic_previews) >= 128:
                del self.traffic_previews[next(iter(self.traffic_previews))]
            nonce = secrets.token_hex(16)
            self.traffic_previews[nonce] = (ticket, False)
            return {
                "ticket": nonce,
                "exchanges": [
                    item.preview(number) | {"cases": options}
                    for number, (item, options) in enumerate(
                        zip(exchanges, proposals, strict=True), 1
                    )
                ],
            }
        nonce = string(data, "ticket")
        previous_preview = self.traffic_previews.get(nonce)
        if (
            data.get("consent") is not True
            or previous_preview is None
            or previous_preview[0] != ticket
        ):
            raise InputError(
                "Preview this file and confirm saving the recognized exchanges."
            )
        if previous_preview[1]:
            return {"imported": 0}
        choices = object_value(data.get("choices", {}))
        assignments = object_value(data.get("assignments", {}))
        numbers = {str(number) for number in range(1, len(exchanges) + 1)}
        if (choices.keys() | assignments.keys()) - numbers:
            raise InputError("Choose only exchanges shown in this preview.")
        names = self._cases(project)
        entries = object_value(project["cases"])
        sources = object_value(project.setdefault("traffic_sources", {}))
        occupied: set[str] = set()
        imported = 0
        serial = len(entries) + 1
        for number, (item, options) in enumerate(
            zip(exchanges, proposals, strict=True), 1
        ):
            automatic = item.operations[0] if len(item.operations) == 1 else ""
            index = str(number)
            selected = string(choices, index, automatic)
            assignment = string(assignments, index)
            if not selected:
                if assignment and assignment != "skip":
                    raise InputError("Choose an operation before assigning a case.")
                continue
            if selected not in options:
                raise InputError(
                    "Choose one of the proposed operations for each ambiguous exchange."
                )
            proposed = object_value(options[selected])
            unchanged = string(proposed, "unchanged")
            candidates = proposed["candidates"]
            assert isinstance(candidates, list)
            if assignment == "skip":
                continue
            if not assignment and (unchanged or candidates):
                if unchanged and unchanged in occupied:
                    raise InputError(
                        "Choose a different proposed case for each exchange."
                    )
                if unchanged:
                    occupied.add(unchanged)
                continue
            if assignment.startswith("update:"):
                name = assignment.removeprefix("update:")
                if name not in candidates or name in occupied:
                    raise InputError(
                        "Choose a different proposed case for each exchange."
                    )
                occupied.add(name)
                if name == unchanged:
                    continue
            elif assignment in ("", "new"):
                while (name := f"{kind}-case-{serial}") in names:
                    serial += 1
                serial += 1
            else:
                raise InputError("Choose to add, update, or skip the exchange.")
            previous = object_value(entries.get(name, {}))
            case = {
                **previous,
                "name": name,
                "operation": selected,
                "source": "fixture",
            }
            case.pop("fixture", None)
            entry: JsonObject = {"case": case}
            if (fixture := fixture_for(item, selected, name)) is not None:
                entry["observation"] = fixture
            self._save_case(project, entry)
            original = object_value(sources.get(name, {})).get(
                "original_digest", digest
            )
            sources[name] = {
                "kind": kind,
                "request": item.request_key,
                "digest": digest,
                "original_digest": original,
                "number": number,
            }
            imported += 1
        if imported:
            self._save(project, contract)
        self.traffic_previews[nonce] = (ticket, True)
        return {"imported": imported}

    def _offline_import(
        self, project: JsonObject, contract: bytes, data: JsonObject
    ) -> JsonObject:
        import tomllib

        from endnext.planner import PlanConfig

        raw = string(data, "document").encode()
        if data.get("format") != "toml":
            bundle = (
                object_value(data["bundle"])
                if "bundle" in data
                else decode_json(raw, "offline bundle")
            )
            if bundle.get("schema_version") != "1":
                raise InputError("Choose an offline bundle exported from EndNext.")
            fixtures = object_value(bundle.get("fixtures"))
            cases = bundle.get("cases")
        else:
            if len(raw) > MAX_BYTES:
                raise InputError("Choose an offline plan within 1 MiB.")
            try:
                loaded = tomllib.loads(raw.decode("utf-8-sig"))
            except (ValueError, RecursionError):
                raise InputError("Choose a valid UTF-8 TOML suite.") from None
            config = PlanConfig.from_document(loaded, self.work)
            files = object_value(data.get("files"))
            if len(files) > 16:
                raise InputError("Attach up to 16 fixtures.")
            cases = []
            fixtures = {}
            for case in config.cases:
                if case.source != "fixture":
                    continue
                entry: JsonObject = {
                    "name": case.name,
                    "source": "fixture",
                    "operation": " ".join(case.operation),
                    "enabled": case.operation in config.selected,
                }
                if case.expected_status is not None:
                    entry["expected_status"] = case.expected_status
                uploaded = (
                    files.get(case.fixture.name) if case.fixture is not None else None
                )
                if isinstance(uploaded, str):
                    uploaded = decode_json(uploaded.encode(), "imported fixture")
                if isinstance(uploaded, dict):
                    fixtures[case.name] = uploaded
                    entry["fixture"] = case.name
                cases.append(entry)
        if not isinstance(cases, list) or len(cases) > MAX_CASES:
            raise InputError("Choose a suite with at most 256 cases.")
        count = 0
        for item in cases:
            entry = dict(object_value(item))
            if entry.get("source") != "fixture":
                continue
            fixture = entry.pop("fixture", None)
            payload: JsonObject = {"case": entry}
            if isinstance(fixture, str) and fixture in fixtures:
                payload["observation"] = fixtures[fixture]
            self._save_case(project, payload)
            count += 1
        self._save(project, contract)
        return {"imported": count}

    def _settings(self, project: JsonObject, data: JsonObject) -> None:
        if "baseline" in data:
            run = string(data, "baseline")
            if run and self._load_run(string(project, "id"), run)[0] is None:
                raise InputError("Choose a run with saved evidence.")
            project["baseline"] = run
        if "prefix" in data or "budget" in data:
            prefix = string(data, "prefix", string(project, "prefix"))
            budget = data.get("budget", project["budget"])
            if type(budget) is not int or not 0 <= budget <= 20:
                raise InputError("Choose a budget from 0 to 20 requests.")
            if project["origin"]:
                Target.load(
                    {
                        "authorized": True,
                        "origin": project["origin"],
                        "path_prefix": prefix,
                    }
                )
            project.update({"prefix": prefix, "budget": budget})
        if "profile" in data:
            profile, token = string(data, "profile"), string(data, "credential")
            if not _PROFILE.fullmatch(profile) or not project["origin"]:
                raise InputError(
                    "Name the profile with letters, digits, dots, underscores or hyphens."
                )
            if token and (len(token) > 4096 or not _TOKEN.fullmatch(token)):
                raise InputError("Enter a valid bearer credential.")
            profiles = project["profiles"]
            assert isinstance(profiles, list)
            if profile not in profiles:
                profiles.append(profile)
            key = (string(project, "id"), string(project, "origin"), profile)
            if token:
                self.credentials[key] = token
            else:
                self.credentials.pop(key, None)
        if "exceptions" in data:
            from endnext.exceptions import load_exceptions

            raw = string(data, "exceptions")
            if raw:
                with tempfile.TemporaryDirectory(dir=self.work) as temp:
                    path = Path(temp) / "exceptions.toml"
                    path.write_text(raw, encoding="utf-8")
                    load_exceptions(path, today=datetime.now(UTC).date())
            project["exceptions"] = raw
        if data.get("acknowledge") is True:
            project.pop("review_digest", None)

    def _exception(self, project: JsonObject, data: JsonObject) -> None:
        import tomllib
        from datetime import date

        fingerprint, reason, expires = (
            string(data, key) for key in ("fingerprint", "reason", "expires_on")
        )
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", fingerprint):
            raise InputError("Choose a finding with a valid fingerprint.")
        try:
            parsed = date.fromisoformat(expires)
        except ValueError:
            raise InputError("Choose a valid expiration date.") from None
        if not reason.strip() or len(reason) > 300 or not reason.isprintable():
            raise InputError("Enter a printable exception reason up to 300 characters.")
        raw = string(project, "exceptions")
        entries = tomllib.loads(raw)["exceptions"] if raw else {}
        entries[fingerprint] = {"reason": reason.strip(), "expires_on": parsed}
        lines = []
        for key, value in entries.items():
            lines += [
                f'[exceptions."{key}"]',
                f"reason = {json.dumps(value['reason'], ensure_ascii=False)}",
                f"expires_on = {value['expires_on']}",
                "",
            ]
        self._settings(project, {"exceptions": "\n".join(lines)})

    def close(self) -> None:
        with self.lock:
            threads = list(self.watchers.values())
            for process in self.active.values():
                process.kill()
        for thread in threads:
            thread.join()
        self.resilience.close()
        self.db.close()
