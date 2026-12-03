"""Serve the desktop UI and its session-scoped API on IPv4 loopback."""

import argparse
import fcntl
import hmac
import json
import os
import re
import secrets
import signal
import subprocess
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from typing import cast

from endnext.inputs import InputError, JsonObject, decode_json

from .workspace import Workspace

_STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/tokens.css": ("tokens.css", "text/css; charset=utf-8"),
    "/logo-dark.svg": ("logo-dark.svg", "image/svg+xml"),
    "/symbol.svg": ("symbol.svg", "image/svg+xml"),
}
for family in ("instrument-sans", "ibm-plex-mono"):
    for weight in (400, 600):
        font = f"{family}-latin-{weight}-normal.woff2"
        _STATIC[f"/{font}"] = (font, "font/woff2")
_MAX_POST = 2 * 1024 * 1024
_MAX_BUNDLE = 20 * 1024 * 1024
_CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"


class Server(ThreadingHTTPServer):
    request_queue_size = 16

    def __init__(self, workspace: Workspace):
        self.workspace = workspace
        self.token = secrets.token_urlsafe(32)
        self._connections = threading.BoundedSemaphore(24)
        self.bulk_import = threading.BoundedSemaphore(2)
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.host}"

    def process_request(self, request, client_address):  # type: ignore[no-untyped-def]
        if not self._connections.acquire(blocking=False):
            self.shutdown_request(request)
            return
        request.settimeout(10)
        try:
            super().process_request(request, client_address)
        except Exception:
            self._connections.release()
            raise

    def process_request_thread(self, request, client_address):  # type: ignore[no-untyped-def]
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._connections.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        # URLs, payloads and request headers are never logged.
        return

    def _send(self, status: int, data: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Security-Policy", _CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status: int, data: object) -> None:
        self._send(
            status, json.dumps(data, ensure_ascii=True).encode(), "application/json"
        )

    def _admit(self) -> bool:
        server = cast(Server, self.server)
        if self.headers.get_all("Host") != [server.host]:
            self._json(
                HTTPStatus.FORBIDDEN,
                {"error": "Use the EndNext launcher to open this window."},
            )
            return False
        return True

    def do_GET(self) -> None:
        if not self._admit():
            return
        if self.path == "/health":
            self._json(HTTPStatus.OK, {"application": "EndNext"})
            return
        asset = _STATIC.get(self.path)
        if asset is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "This page does not exist."})
            return
        name, content_type = asset
        source = (
            "endnext._dashboard_assets"
            if name in {"logo-dark.svg", "symbol.svg", "tokens.css"}
            else "endnext_desktop"
        )
        root = (
            files(source)
            if source.startswith("endnext.")
            else files(source).joinpath("assets")
        )
        data = root.joinpath(name).read_bytes()
        if self.path == "/":
            data = data.replace(
                b"__SESSION__", cast(Server, self.server).token.encode()
            )
        self._send(HTTPStatus.OK, data, content_type)

    def do_POST(self) -> None:
        if not self._admit():
            return
        server = cast(Server, self.server)
        session = self.headers.get_all("X-EndNext-Session")
        if (
            self.headers.get_all("Origin") != [server.origin]
            or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
            or session is None
            or len(session) != 1
            or not hmac.compare_digest(session[0].encode(), server.token.encode())
        ):
            self._json(
                HTTPStatus.FORBIDDEN, {"error": "Reopen EndNext to renew this session."}
            )
            return
        acquired_bulk = False
        try:
            lengths = self.headers.get_all("Content-Length", [])
            if (
                len(lengths) != 1
                or not lengths[0].isascii()
                or not lengths[0].isdecimal()
                or len(lengths[0]) > 8
                or self.headers.get("Transfer-Encoding") is not None
                or self.headers.get_content_type() != "application/json"
            ):
                raise InputError("Send a JSON request with a valid length.")
            length = int(lengths[0])
            size_limit = (
                _MAX_BUNDLE if self.path == "/api/offline-import" else _MAX_POST
            )
            if not 0 < length <= size_limit:
                raise InputError(
                    f"The request exceeds the {size_limit // 1048576} MiB limit."
                )
            if length > _MAX_POST:
                acquired_bulk = server.bulk_import.acquire(blocking=False)
                if not acquired_bulk:
                    raise InputError(
                        "Two large imports are already active. Try again when one finishes."
                    )
            payload: JsonObject = decode_json(
                self.rfile.read(length), "application request"
            )
            self._json(HTTPStatus.OK, server.workspace.dispatch(self.path, payload))
        except InputError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception:
            self._json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "EndNext could not complete this action. Try again."},
            )
        finally:
            if acquired_bulk:
                server.bulk_import.release()


def _open(url: str) -> None:
    subprocess.run(["/usr/bin/open", url], check=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="endnext-desktop")
    parser.add_argument("--open-result", help="Open a local EndNext result link.")
    options = parser.parse_args(argv)
    route = ""
    if options.open_result is not None:
        parts = re.fullmatch(
            r"endnext://result/([0-9a-f]{32})/([0-9a-f]{32})", options.open_result
        )
        if parts is None:
            parser.error("Enter a valid local EndNext result link.")
        route = f"#{parts[1]}/1/{parts[2]}"
    root = Path(
        os.environ.get(
            "ENDNEXT_DATA_DIR", str(Path.home() / "Library/Application Support/EndNext")
        )
    )
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / "instance.lock").open("a+", encoding="ascii") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.seek(0)
            import time

            for _ in range(20):
                port = lock.read().strip()
                if re.fullmatch(r"[1-9][0-9]{0,4}", port) and int(port) <= 65535:
                    if os.environ.get("ENDNEXT_NO_BROWSER") != "1":
                        _open(f"http://127.0.0.1:{port}/{route}")
                    return 0
                time.sleep(0.1)
                lock.seek(0)
            return 1
        lock.seek(0)
        lock.truncate()
        lock.flush()
        workspace = Workspace(root)
        try:
            with Server(workspace) as server:
                lock.write(str(server.server_port))
                lock.flush()
                if os.environ.get("ENDNEXT_NO_BROWSER") != "1":
                    _open(server.origin + "/" + route)
                signal.signal(
                    signal.SIGTERM,
                    lambda *_: threading.Thread(
                        target=server.shutdown, daemon=True
                    ).start(),
                )
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
        finally:
            workspace.close()
        return 0
