"""Voluntary local sharing of sanitized evidence with a named recipient."""

import hashlib
import hmac
import json
import os
import re
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import cast
from uuid import uuid4

import httpx

from .answer import summarize
from .dashboard import load_dashboard
from .inputs import InputError, JsonObject, decode_json, read_file, read_report
from .policy import Target
from .share import summary

_NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}"
_PUBLICATION = r"[a-f0-9]{32}"
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_ROUTE = re.compile(rf"/projects/({_NAME})/results/({_PUBLICATION})")


def _names(project: str, publication: str, recipient: str) -> None:
    if (
        not re.fullmatch(_NAME, project)
        or not re.fullmatch(_PUBLICATION, publication)
        or not re.fullmatch(_NAME, recipient)
    ):
        raise InputError("Choose a valid project, publication and recipient.")


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def publish(store: Path, current: Path, project: str, recipient: str) -> JsonObject:
    publication = uuid4().hex
    _names(project, publication, recipient)
    token = secrets.token_urlsafe(32)
    dashboard = load_dashboard(current, None, None)
    document = decode_json(read_report(current, "report"), "report")
    facts = summary(dashboard, summarize(dashboard), document)
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = store / project
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    stored = {"recipient": recipient, "grant": _digest(token), "evidence": facts}
    destination = directory / (publication + ".json")
    pending = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=directory, delete=False
        ) as stream:
            pending = Path(stream.name)
            json.dump(stored, stream, ensure_ascii=True)
        os.link(pending, destination)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)
    return {
        "project": project,
        "publication": publication,
        "recipient": recipient,
        "access_token": token,
    }


def revoke(store: Path, project: str, publication: str) -> None:
    _names(project, publication, "owner")
    try:
        (store / project / (publication + ".json")).unlink()
    except FileNotFoundError:
        raise InputError(
            "This publication is already unavailable in the selected project."
        ) from None


class _Reader(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, store: Path, port: int):
        self.store = store
        super().__init__(("127.0.0.1", port), _Handler)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(4)

    def _record(self) -> JsonObject | None:
        server = cast(_Reader, self.server)
        route = _ROUTE.fullmatch(self.path)
        authorizations = self.headers.get_all("Authorization", [])
        recipients = self.headers.get_all("X-EndNext-Recipient", [])
        if (
            not route
            or self.headers.get_all("Host") != [f"127.0.0.1:{server.server_port}"]
            or len(authorizations) != 1
            or len(recipients) != 1
        ):
            return None
        token = authorizations[0].removeprefix("Bearer ")
        if not authorizations[0].startswith("Bearer ") or not _TOKEN.fullmatch(token):
            return None
        project, publication = route.groups()
        try:
            path = server.store / project / (publication + ".json")
            record = decode_json(read_file(path, "publication"), "publication")
        except InputError:
            return None
        digest, facts = record.get("grant"), record.get("evidence")
        if (
            isinstance(digest, str)
            and hmac.compare_digest(digest.encode(), _digest(token).encode())
            and record.get("recipient") == recipients[0]
            and isinstance(facts, dict)
        ):
            return facts
        return None

    def do_GET(self) -> None:
        record = self._record()
        result = (
            record
            if record is not None
            else {"error": "This publication is unavailable to this recipient."}
        )
        body = json.dumps(result, ensure_ascii=True).encode("ascii")
        self.send_response(200 if record is not None else 404)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve(store: Path, port: int) -> None:
    if not 0 <= port <= 65535:
        raise InputError("Choose a sharing port from 0 to 65535.")
    with _Reader(store, port) as server:
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def read_publication(
    origin: str, project: str, publication: str, recipient: str, token: str
) -> JsonObject:
    _names(project, publication, recipient)
    if not _TOKEN.fullmatch(token):
        raise InputError("Set the recipient's access token in ENDNEXT_SHARE_TOKEN.")
    path = f"/projects/{project}/results/{publication}"
    target = Target.load({"origin": origin, "path_prefix": path, "authorized": True})
    data = bytearray()
    try:
        with httpx.Client(timeout=3, trust_env=False, follow_redirects=False) as client:
            with client.stream(
                "GET",
                str(target.origin) + path,
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-EndNext-Recipient": recipient,
                },
            ) as response:
                if response.status_code != 200:
                    raise InputError(
                        "This publication is unavailable to this recipient."
                    )
                for block in response.iter_bytes(chunk_size=4096):
                    data.extend(block)
                    if len(data) > 65_536:
                        raise InputError(
                            "The published summary exceeds the local reader limit."
                        )
    except httpx.HTTPError:
        raise InputError("The local sharing service is unavailable.") from None
    return decode_json(bytes(data), "shared summary")
