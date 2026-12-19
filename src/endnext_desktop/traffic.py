"""Read saved HTTP exchanges and match them to the project's declared operations."""

import base64
import binascii
import hashlib
import json
import re
from collections.abc import Iterator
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
    request_key: str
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


def _object(raw: Json, label: str, format_name: str = "HAR") -> JsonObject:
    if not isinstance(raw, dict):
        raise InputError(f"Choose a {format_name} file with a valid {label}.")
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


def _load(document: bytes, label: str) -> JsonObject:
    if len(document) > MAX_BYTES:
        raise InputError(f"Choose a {label} within 1 MiB.")
    raw = decode_json(document, label)
    for _ in walk(raw, label):
        pass
    return raw


def _method(value: Json) -> str:
    return (
        value.upper()
        if isinstance(value, str) and value.lower() in METHODS
        else "Unknown method"
    )


def _request_key(url: Json, path: str, body: Json) -> str:
    # Only the local workspace uses this key. It never becomes a case name.
    raw = url.get("raw") if isinstance(url, dict) else url
    host, query = "", ""
    if isinstance(raw, str):
        try:
            parts = urlsplit(raw)
            host = parts.hostname or ""
            query = parts.query
        except ValueError:
            pass
    return hashlib.sha256(
        json.dumps([host, path, query, body], sort_keys=True).encode()
    ).hexdigest()


def _observation_key(observation: JsonObject | None) -> str:
    if observation is None:
        return "null"
    fields = {
        key: observation[key]
        for key in ("status", "media_type", "body_state", "body")
        if key in observation
    }
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class SavedCapture:
    name: str
    observation_key: str
    source: JsonObject | None


def capture_index(project: JsonObject) -> dict[str, list[SavedCapture]]:
    sources = project.get("traffic_sources", {})
    cases, fixtures = project["cases"], project["fixtures"]
    assert (
        isinstance(sources, dict)
        and isinstance(cases, dict)
        and isinstance(fixtures, dict)
    )
    index: dict[str, list[SavedCapture]] = {}
    for name, case in cases.items():
        if not isinstance(case, dict) or case["source"] != "fixture":
            continue
        source = sources.get(name)
        if not isinstance(source, dict) and not re.fullmatch(
            r"(har|postman)-[0-9a-f]{12}-[0-9]+", name
        ):
            continue
        saved = fixtures.get(str(case.get("fixture")))
        key = _observation_key(saved if isinstance(saved, dict) else None)
        index.setdefault(str(case["operation"]), []).append(
            SavedCapture(name, key, source if isinstance(source, dict) else None)
        )
    return index


def case_options(
    exchange: Exchange,
    saved: dict[str, list[SavedCapture]],
    kind: str,
    digest: str,
    number: int,
) -> JsonObject:
    options: JsonObject = {}
    incoming = _observation_key(exchange.observation)
    for operation in exchange.operations:
        captures = saved.get(operation, [])
        matches: list[str] = []
        same_file = ""
        for capture in captures:
            if capture.observation_key != incoming:
                continue
            source = capture.source
            if source is None:
                if capture.name == f"{kind}-{digest[:12]}-{number}":
                    same_file = capture.name
            elif (
                source.get("kind") == kind
                and source.get("request") == exchange.request_key
            ):
                matches.append(capture.name)
                if source.get("digest") == digest and source.get("number") == number:
                    same_file = capture.name
        unchanged = same_file or (matches[0] if len(matches) == 1 else "")
        options[operation] = {
            "candidates": [capture.name for capture in captures],
            "unchanged": unchanged,
        }
    return options


def read_har(document: bytes, project: JsonObject) -> list[Exchange]:
    raw = _load(document, "HAR file")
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
        method = _method(request.get("method"))
        url = request.get("url")
        path = _path(url)
        candidates = _candidates(method, path, patterns)
        observation, withheld = _observation(method, response, content, _har_time(row))
        exchanges.append(
            Exchange(
                method,
                candidates,
                observation,
                _request_key(url, path, request.get("postData")),
                withheld,
            )
        )
    return exchanges


def _postman_exchanges(items: list[Json]) -> Iterator[tuple[Json, JsonObject]]:
    for raw in items:
        item = _object(raw, "collection item", "Postman")
        if "item" in item:
            nested = item["item"]
            if not isinstance(nested, list):
                raise InputError("Choose a Postman collection with a valid folder.")
            yield from _postman_exchanges(nested)
            continue
        request = item.get("request")
        if not isinstance(request, (str, dict)):
            raise InputError("Choose a Postman collection with a valid saved request.")
        responses = item.get("response", [])
        if not isinstance(responses, list):
            raise InputError(
                "Choose a Postman collection with a valid saved response list."
            )
        if not responses:
            yield request, {}
        for raw_response in responses:
            response = _object(raw_response, "saved response", "Postman")
            yield response.get("originalRequest", request), response


def _postman_path(url: Json) -> str:
    if isinstance(url, dict):
        path = url.get("path")
        if isinstance(path, list) and all(isinstance(part, str) for part in path):
            value = "/" + "/".join(str(part) for part in path)
            return value if len(value) <= 8192 else ""
        url = url.get("raw")
    if not isinstance(url, str):
        return ""
    relative = re.sub(r"^\{\{[a-zA-Z0-9._-]+\}\}(?=/)", "", url)
    return _path(
        "https://example.invalid" + relative if relative.startswith("/") else relative
    )


def _postman_media(response: JsonObject) -> str | None:
    headers = response.get("header")
    if not isinstance(headers, list):
        return None
    for header in headers:
        if isinstance(header, dict) and header.get("disabled") is not True:
            name, value = header.get("key"), header.get("value")
            if (
                isinstance(name, str)
                and name.lower() == "content-type"
                and isinstance(value, str)
            ):
                return value
    return None


def read_postman(document: bytes, project: JsonObject) -> list[Exchange]:
    raw = _load(document, "Postman collection")
    info = _object(raw.get("info"), "collection info", "Postman")
    schema = info.get("schema")
    if not isinstance(schema, str) or not re.fullmatch(
        r"https://schema\.(?:getpostman|postman)\.com/(?:json/collection/v2\.[01]\.0|collection/json/v2\.[01]\.0/draft-(?:04|07))/collection\.json",
        schema,
    ):
        raise InputError("Choose a Postman collection exported as v2.0 or v2.1 JSON.")
    items = raw.get("item")
    if not isinstance(items, list):
        raise InputError("Choose a Postman collection with a request list.")
    patterns = _operations(project)
    exchanges = []
    for number, (request, response) in enumerate(_postman_exchanges(items), 1):
        if number > MAX_CASES:
            raise InputError(
                "Choose a Postman collection with at most 256 requests and examples."
            )
        url: Json = request
        method = "GET"
        if isinstance(request, dict):
            method, url = _method(request.get("method", "GET")), request.get("url")
        path = _postman_path(url)
        candidates = _candidates(method, path, patterns)
        observation, withheld = _observation(
            method,
            {"status": response.get("code")},
            {"mimeType": _postman_media(response), "text": response.get("body")},
            None,
        )
        body = request.get("body") if isinstance(request, dict) else None
        exchanges.append(
            Exchange(
                method, candidates, observation, _request_key(url, path, body), withheld
            )
        )
    if not exchanges:
        raise InputError("Choose a Postman collection with at least one request.")
    return exchanges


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
