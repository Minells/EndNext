"""Capture a response already obtained by an HTTPX test client."""

import json
import os
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from .api_v1 import CheckResult, FixtureChecker
from .inputs import (
    CACHE_DIRECTIVE,
    MAX_BYTES,
    MEDIA_TYPE,
    Fixture,
    InputError,
    JsonObject,
    decode_json_value,
    is_json_media_type,
    walk,
)
from .rules import cache_directive_names

__all__ = ["HttpxObservation", "capture_response"]


@dataclass(frozen=True)
class HttpxObservation:
    _fixture: Fixture
    _encoded: bytes

    def check(self, checker: FixtureChecker) -> CheckResult:
        """Verify the observation using an already loaded contract."""
        return checker._check_observation(self._fixture)

    def save_fixture(self, path: str | Path) -> None:
        """Atomically save a synthetic test observation, including its JSON body."""
        destination = Path(path)
        temporary = None
        try:
            with NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(self._encoded)
            os.replace(temporary, destination)
            temporary = None
        except OSError:
            raise InputError(
                "Choose a fixture path with a writable parent directory."
            ) from None
        finally:
            if temporary is not None:
                with suppress(OSError):
                    temporary.unlink(missing_ok=True)


def capture_response(
    response: httpx.Response,
    *,
    case: str,
    method: str,
    path_template: str,
    path_parameters: dict[str, str] | None = None,
    expected_status: int | None = None,
    identity: str | None = None,
    expected_access: bool | None = None,
    expected_cache_directive: str | None = None,
) -> HttpxObservation:
    """Capture only response data used by fixture verification, without I/O."""
    try:
        content = response.content
    except httpx.ResponseNotRead:
        raise InputError(
            "Read the HTTPX response in the test before capturing it."
        ) from None
    if len(content) > MAX_BYTES:
        raise InputError("Use a response body within the 1 MiB fixture limit.")
    media_type = (
        response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
    )
    media_type = media_type if MEDIA_TYPE.fullmatch(media_type) else None
    fixture: JsonObject = {
        "case": case,
        "method": method,
        "path_template": path_template,
        "path_parameters": dict(path_parameters or {}),
        "status": response.status_code,
        "media_type": media_type,
        "body_state": "absent",
    }
    if expected_status is not None:
        fixture["expected_status"] = expected_status
    if identity is not None:
        fixture["identity"] = identity
    if expected_access is not None:
        fixture["expected_access"] = expected_access
    if expected_cache_directive is not None:
        fixture["sensitive"] = True
        fixture["expected_cache_directive"] = expected_cache_directive
        cache_control = response.headers.get("Cache-Control", "")
        if CACHE_DIRECTIVE.fullmatch(expected_cache_directive):
            directive = expected_cache_directive.lower()
            if directive in cache_directive_names(cache_control):
                fixture["headers"] = {"Cache-Control": directive}
    if content:
        fixture["body_state"] = "invalid"
        if is_json_media_type(media_type):
            try:
                body = decode_json_value(content, "HTTPX response")
                for _ in walk(body, "HTTPX response"):
                    pass
            except InputError:
                pass
            else:
                fixture["body"] = body
                fixture["body_state"] = "complete"

    loaded = Fixture.from_document(fixture, filename="httpx-response")
    encoded = (json.dumps(fixture, separators=(",", ":")) + "\n").encode("ascii")
    if len(encoded) > MAX_BYTES:
        raise InputError("Use an observation that fits within the 1 MiB fixture limit.")
    return HttpxObservation(loaded, encoded)
