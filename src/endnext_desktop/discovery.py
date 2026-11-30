"""Bounded OpenAPI discovery at an explicitly entered loopback origin."""

import re
from pathlib import PurePosixPath
from urllib.parse import urljoin, urlsplit

import httpx

from endnext.inputs import InputError
from endnext.policy import Target
from endnext.transport import LoopbackTransport

_SWAGGER = re.compile(rb"""\b(?:url|spec-url)\s*[:=]\s*['"]([^'"\s]{1,1024})['"]""")
_HTML = re.compile(rb"\s*<(?:!doctype\s+html|html|head|body)\b", re.I)


def address(raw: str) -> tuple[str, str]:
    if len(raw) > 2048 or any(ch.isspace() or not ch.isprintable() for ch in raw):
        raise InputError("Enter a local HTTP(S) URL with an explicit port.")
    try:
        parsed = urlsplit(raw)
        authority = parsed.netloc
        if (
            parsed.hostname == "localhost"
            and parsed.port is not None
            and parsed.netloc.lower() == f"localhost:{parsed.port}"
        ):
            authority = f"127.0.0.1:{parsed.port}"
        origin = f"{parsed.scheme}://{authority}"
        target = Target.load({"origin": origin, "path_prefix": "/", "authorized": True})
        url = httpx.URL(origin + parsed.path)
    except (ValueError, httpx.InvalidURL):
        raise InputError(
            "Enter a loopback HTTP(S) URL with an explicit port."
        ) from None
    if (
        "?" in raw
        or "#" in raw
        or "%" in parsed.path
        or {".", ".."}.intersection(parsed.path.split("/"))
        or not target.permits(url)
    ):
        raise InputError("Use a local URL without credentials, query, or fragment.")
    return origin, parsed.path or "/"


def discover(raw: str, *, schema_only: bool = False) -> tuple[str, str, str, bytes]:
    origin, path = address(raw)
    target = Target.load({"origin": origin, "path_prefix": "/", "authorized": True})
    base = str(PurePosixPath(path.rstrip("/")).parent)
    if path.endswith("/") or (
        not schema_only
        and "." not in PurePosixPath(path).name
        and PurePosixPath(path).name not in {"docs", "redoc", "swagger"}
    ):
        base = path.rstrip("/") or "/"
    paths = [path]
    if not schema_only:
        paths.extend([base.rstrip("/") + "/openapi.json", base.rstrip("/") + "/docs"])
    seen: set[str] = set()
    transport = LoopbackTransport(target, budget=5)
    try:
        while paths and len(seen) < 5:
            candidate = paths.pop(0)
            if candidate in seen:
                continue
            seen.add(candidate)
            request = httpx.Request(
                "GET", origin + candidate, headers={"Accept-Encoding": "identity"}
            )
            capture = transport.acquire(request)
            if capture.problem == "transport_error" and len(seen) == 1:
                raise InputError(
                    "The local service is unreachable. Check its address and port."
                )
            if capture.status != 200 or capture.problem is not None or not capture.body:
                continue
            if capture.media_type == "text/html" or _HTML.match(capture.body):
                if not schema_only and re.search(
                    rb"swaggerui|spec-url", capture.body, re.I
                ):
                    for match in reversed(list(_SWAGGER.finditer(capture.body))[:4]):
                        try:
                            schema_url = urljoin(
                                origin + candidate, match[1].decode("ascii")
                            )
                            found_origin, found_path = address(schema_url)
                        except (InputError, UnicodeDecodeError, ValueError):
                            continue
                        if found_origin == origin:
                            paths.insert(0, found_path)
                continue
            if (
                candidate == "/"
                and not schema_only
                and not re.search(rb'(?m)^\s*openapi\s*:|"openapi"\s*:', capture.body)
            ):
                continue
            extension = (
                "yaml"
                if candidate.endswith((".yaml", ".yml"))
                or "yaml" in (capture.media_type or "")
                else "json"
            )
            return origin, origin + candidate, extension, capture.body
    finally:
        transport.close()
    raise InputError(
        "OpenAPI was not found. Enter the schema URL directly or import an OpenAPI file."
    )
