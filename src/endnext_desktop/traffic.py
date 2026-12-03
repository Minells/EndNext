"""Read saved HTTP exchanges and match them to the project's declared operations."""

import base64
import binascii
import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from endnext.inputs import (
    MAX_BYTES,
    MEDIA_TYPE,
    METHODS,
    PATH_PARAMETER,
    InputError,
    Json,
    JsonObject,
    acquisition_time,
    body_forbidden,
    decode_json,
    decode_json_value,
    is_json_media_type,
    walk,
)
from endnext.planner import MAX_CASES

_PRIVATE_KEY = re.compile(
    r"authorization|cookie|secret|password|token|apikey|sessionid|privatekey|creditcard|ssn",
    re.I,
)
_PRIVATE_VALUE = re.compile(
    r"\bbearer\s+\S+|-----BEGIN [A-Z ]*PRIVATE KEY|\beyJ[\w-]+\.[\w-]+\.[\w-]+", re.I
)


@dataclass(frozen=True)
class Exchange:
    method: str
    operations: tuple[str, ...]
    observation: JsonObject | None
    withheld: bool = False

    def preview(self, number: int) -> JsonObject:
        return {
            "number": number,
            "method": self.method,
            "operations": list(self.operations),
            "status": self.observation.get("status") if self.observation else None,
            "body_state": self.observation.get("body_state")
            if self.observation
            else None,
            "withheld": self.withheld,
        }


def _object(raw: Json, label: str) -> JsonObject:
    if not isinstance(raw, dict):
        raise InputError(f"Choose a HAR file with a valid {label}.")
    return raw


def _path(url: Json) -> str:
    if isinstance(url, str):
        try:
            parsed = urlsplit(url)
            if parsed.scheme in {"http", "https"} and parsed.hostname:
                return (parsed.path or "/") if len(parsed.path) <= 8192 else ""
        except ValueError:
            pass
    return ""


type PathPattern = tuple[list[str], ...]


def _matches(pattern: PathPattern, segments: list[str]) -> bool:
    if len(pattern) != len(segments):
        return False
    for literals, value in zip(pattern, segments, strict=True):
        if len(literals) == 1:
            if value != literals[0]:
                return False
            continue
        if not value.startswith(literals[0]) or not value.endswith(literals[-1]):
            return False
        offset, end = len(literals[0]), len(value) - len(literals[-1])
        for delimiter in literals[1:-1]:
            at = value.find(delimiter, offset + 1, end)
            if at < 0:
                return False
            offset = at + len(delimiter)
        if offset >= end:
            return False
    return True


def _operations(project: JsonObject) -> dict[str, list[tuple[str, PathPattern]]]:
    inventory = project.get("operations")
    assert isinstance(inventory, list)
    supported: dict[str, list[tuple[str, PathPattern]]] = {}
    for item in inventory:
        key = item.get("key") if isinstance(item, dict) else None
        if isinstance(key, str):
            method, _, template = key.partition(" ")
            pattern = tuple(
                PATH_PARAMETER.split(segment)[::2] for segment in template.split("/")
            )
            supported.setdefault(method, []).append((template, pattern))
    return supported


def _candidates(
    method: str, path: str, patterns: dict[str, list[tuple[str, PathPattern]]]
) -> tuple[str, ...]:
    segments = path.split("/")
    matching = [
        template
        for template, pattern in patterns.get(method, [])
        if _matches(pattern, segments)
    ]
    if path in matching:
        return (f"{method} {path}",)
    return tuple(f"{method} {template}" for template in sorted(matching))


def _sensitive(body: Json) -> bool:
    private = False
    for value in walk(body, "captured JSON body"):
        if isinstance(value, dict):
            private |= any(
                _PRIVATE_KEY.search(re.sub(r"[^a-zA-Z]", "", key)) is not None
                for key in value
            )
        elif isinstance(value, str):
            private |= _PRIVATE_VALUE.search(value) is not None
    return private


def _observation(
    method: str, response: JsonObject, content: JsonObject, timestamp: Json
) -> tuple[JsonObject | None, bool]:
    status = response.get("status")
    if type(status) is not int or not 100 <= status <= 599:
        return None, False
    mime = content.get("mimeType")
    media = mime.partition(";")[0].strip().lower() if isinstance(mime, str) else ""
    media_type = media if MEDIA_TYPE.fullmatch(media) else None
    observation: JsonObject = {
        "status": status,
        "media_type": media_type,
        "body_state": "truncated",
    }
    acquired = acquisition_time(timestamp)
    if acquired is not None:
        observation["acquired_at"] = acquired
    value = content.get("text")
    if (
        value == ""
        or value is None
        and (body_forbidden(method, status) or content.get("size") == 0)
    ):
        observation["body_state"] = "absent"
    elif isinstance(value, str) and is_json_media_type(media_type):
        try:
            encoding = content.get("encoding")
            if encoding not in (None, "base64"):
                return observation, False
            data = (
                base64.b64decode(value, validate=True)
                if encoding == "base64"
                else value.encode()
            )
            body = decode_json_value(data, "captured JSON body")
            if _sensitive(body):
                return observation, True
        except (InputError, binascii.Error, UnicodeError):
            observation["body_state"] = "invalid"
        else:
            observation.update(body_state="complete", body=body)
    return observation, False


def _har_time(row: JsonObject) -> str | None:
    start = acquisition_time(row.get("startedDateTime"))
    elapsed = row.get("time")
    if (
        start is None
        or not isinstance(elapsed, (int, float))
        or isinstance(elapsed, bool)
        or not 0 <= elapsed <= 86_400_000
    ):
        return None
    try:
        return (
            datetime.fromisoformat(start) + timedelta(milliseconds=elapsed)
        ).isoformat()
    except OverflowError:
        return None


def read_har(document: bytes, project: JsonObject) -> tuple[str, list[Exchange]]:
    if len(document) > MAX_BYTES:
        raise InputError("Choose a HAR file within 1 MiB.")
    raw = decode_json(document, "HAR file")
    for _ in walk(raw, "HAR file"):
        pass
    entries = _object(raw.get("log"), "log").get("entries")
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_CASES:
        raise InputError("Choose a HAR file with between 1 and 256 exchanges.")
    patterns = _operations(project)
    exchanges = []
    for number, item in enumerate(entries, start=1):
        row = _object(item, f"exchange {number}")
        request = _object(row.get("request"), f"request at exchange {number}")
        response = _object(row.get("response", {}), f"response at exchange {number}")
        content = _object(response.get("content", {}), f"content at exchange {number}")
        raw_method = request.get("method")
        method = (
            raw_method.upper()
            if isinstance(raw_method, str) and raw_method.lower() in METHODS
            else "Unknown method"
        )
        candidates = _candidates(method, _path(request.get("url")), patterns)
        observation, withheld = _observation(method, response, content, _har_time(row))
        exchanges.append(Exchange(method, candidates, observation, withheld))
    return hashlib.sha256(document).hexdigest(), exchanges


def fixture_for(item: Exchange, operation: str, name: str) -> JsonObject | None:
    if item.observation is None:
        return None
    method, _, template = operation.partition(" ")
    return {
        **item.observation,
        "case": name,
        "method": method,
        "path_template": template,
        "path_parameters": dict.fromkeys(PATH_PARAMETER.findall(template), "omitted"),
    }
