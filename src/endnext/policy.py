"""Scope and request admission for explicitly authorized loopback traffic."""

from __future__ import annotations

import ipaddress
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
from urllib.parse import urlsplit

import httpx

from .inputs import PATH_PARAMETER, InputError

if TYPE_CHECKING:
    from .planner import Case

MAX_REQUESTS = 20
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})
_MAX_BODY = 64 * 1024


def _safe_path(path: str) -> bool:
    return (
        path.startswith("/")
        and "//" not in path
        and all(char.isprintable() and char not in "%\\?#" for char in path)
        and not {".", ".."}.intersection(path.split("/"))
    )


@dataclass(frozen=True)
class Target:
    origin: httpx.URL
    path_prefix: str
    writes: bool = False

    @classmethod
    def load(cls, raw: object) -> Target:
        if not isinstance(raw, dict) or raw.get("authorized") is not True:
            raise InputError(
                "Scan requires an explicit target authorization declaration."
            )
        writes = raw.get("allow_writes", False)
        if type(writes) is not bool:
            raise InputError("Set target allow_writes to true or false.")
        address = raw.get("origin")
        prefix = raw.get("path_prefix")
        if (
            not isinstance(address, str)
            or not isinstance(prefix, str)
            or not _safe_path(prefix)
        ):
            raise InputError(
                "Scan requires a loopback origin and an absolute path prefix."
            )
        try:
            # HTTPX canonicalizes default ports away. Require explicit port in the
            # configured authority before constructing the canonical URL.
            parts = urlsplit(address)
            port = parts.port
            host = parts.hostname or ""
            literal = ipaddress.ip_address(host)
        except ValueError:
            raise InputError(
                "Scan requires a literal loopback IP and an explicit port."
            ) from None
        if (
            not literal.is_loopback
            or "%" in host
            or port is None
            or port == 0
            or parts.scheme not in {"http", "https"}
            or parts.username is not None
            or parts.password is not None
            or parts.path not in {"", "/"}
            or "?" in address
            or "#" in address
            or any(not char.isprintable() or char.isspace() for char in address)
        ):
            raise InputError(
                "Scan requires an HTTP(S) loopback origin with an explicit port."
            )
        authority = f"[{literal}]" if literal.version == 6 else str(literal)
        return cls(
            httpx.URL(f"{parts.scheme}://{authority}:{port}"),
            prefix.rstrip("/") or "/",
            writes,
        )

    def permits(self, url: httpx.URL) -> bool:
        path = url.path
        return (
            (url.scheme, url.host, url.port)
            == (self.origin.scheme, self.origin.host, self.origin.port)
            and not url.userinfo
            and not url.fragment
            and _safe_path(path)
            and (
                self.path_prefix == "/"
                or path == self.path_prefix
                or path.startswith(self.path_prefix + "/")
            )
        )

    def permits_request(self, request: httpx.Request) -> bool:
        method = request.method
        if (
            not (method == "GET" or (self.writes and method in _WRITE_METHODS))
            or not self.permits(request.url)
            or request.headers.get_list("host") != [request.url.netloc.decode("ascii")]
            or {"transfer-encoding", "cookie", "authorization"}.intersection(
                request.headers
            )
        ):
            return False
        try:
            content = request.content
        except httpx.RequestNotRead:
            # Reject streams without consuming them.
            return False
        if not content:
            return request.headers.get_list("content-length") in ([], ["0"]) and (
                "content-type" not in request.headers
            )
        return (
            method in _BODY_METHODS
            and len(content) <= _MAX_BODY
            and request.headers.get_list("content-length") == [str(len(content))]
            and request.headers.get_list("content-type") == ["application/json"]
        )

    def request(self, case: Case) -> httpx.Request | None:
        method, template = case.operation
        parameters = {**case.path_parameters, **case.query_parameters}
        if any(
            not isinstance(value, (str, int, float)) for value in parameters.values()
        ):
            # Response values must be resolved before a request exists.
            return None
        values = {name: str(value) for name, value in case.path_parameters.items()}
        query = {
            name: cast(str | int | float, value)
            for name, value in case.query_parameters.items()
        }
        writes = method in _WRITE_METHODS
        if (
            (method != "GET" and not writes)
            or (writes and not self.writes)
            or any("/" in value for value in values.values())
        ):
            return None
        path = PATH_PARAMETER.sub(lambda match: values[match[1]], template)
        if not _safe_path(path):
            return None
        headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
        content = None
        if case.has_request_body:
            if _has_reference(case.request_body):
                return None
            content = json.dumps(
                case.request_body, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = httpx.Request(
            method,
            self.origin.copy_with(path=path),
            params=query,
            headers=headers,
            content=content,
        )
        return request if self.permits_request(request) else None


def _has_reference(value: object) -> bool:
    if isinstance(value, list):
        return any(_has_reference(item) for item in value)
    if isinstance(value, dict):
        return any(_has_reference(item) for item in value.values())
    return not (value is None or isinstance(value, (str, int, float, bool)))
