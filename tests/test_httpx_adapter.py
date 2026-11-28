import json

import httpx
import pytest
from test_check import CONTRACT, MAX_BYTES

from endnext.api_v1 import FixtureChecker, InputError
from endnext.httpx_adapter import capture_response


def _capture(response, **expectations):
    return capture_response(
        response,
        case="test-item",
        method="GET",
        path_template="/items/{id}",
        path_parameters={"id": "1"},
        **expectations,
    )


def test_check_existing_response_and_explicitly_save_allowed_metadata(tmp_path):
    sensitive = "redacted-synthetic-value"
    response = httpx.Response(
        200,
        json={"quantity": 7},
        headers={
            "Set-Cookie": sensitive,
            "Cache-Control": f'private="{sensitive}", No-Store',
            "X-Private": sensitive,
        },
        request=httpx.Request(
            "GET",
            f"https://offline.invalid/items/1?secret={sensitive}",
            headers={"Authorization": sensitive},
        ),
    )
    captured = _capture(
        response, expected_status=200, expected_cache_directive="no-store"
    )
    checker = FixtureChecker(CONTRACT)
    result = captured.check(checker)
    assert result.exit_code == 0
    assert any(
        a.rule == "security.cache_directive" and a.verdict == "PASS"
        for a in result.assertions
    )
    fixture = tmp_path / "fixture.json"
    assert not fixture.exists()
    captured.save_fixture(fixture)
    raw = fixture.read_text(encoding="utf-8")
    assert sensitive not in raw
    assert json.loads(raw)["headers"] == {"Cache-Control": "no-store"}
    assert checker.check(fixture).assertions == result.assertions

    _capture(httpx.Response(200, json={"quantity": "changed"})).save_fixture(fixture)
    failure = checker.check(fixture)
    assert failure.assertion.field == "/quantity"
    assert "headers" not in json.loads(fixture.read_text(encoding="utf-8"))


def test_adapter_requires_a_preloaded_bounded_response(tmp_path):
    class Unread(httpx.SyncByteStream):
        def __iter__(self):
            raise AssertionError("Capture must not read the stream")

    with pytest.raises(InputError, match="Read the HTTPX response"):
        _capture(httpx.Response(200, stream=Unread()))
    with pytest.raises(InputError, match="1 MiB"):
        _capture(httpx.Response(200, content=b"x" * (MAX_BYTES + 1)))
    with pytest.raises(InputError, match="1 MiB"):
        _capture(httpx.Response(200, json="x" * (MAX_BYTES - 2)))
    with pytest.raises(InputError, match="writable parent"):
        _capture(httpx.Response(200, json={"quantity": 7})).save_fixture(
            tmp_path / "missing" / "fixture.json"
        )


@pytest.mark.parametrize("content_type", ["text/plain", "application/json"])
def test_adapter_retains_invalid_body_as_inconclusive(content_type):
    response = httpx.Response(
        200, content=b"not JSON", headers={"Content-Type": content_type}
    )
    report = _capture(response, identity="authenticated", expected_access=True).check(
        FixtureChecker(CONTRACT)
    )
    assert report.exit_code == 2
    assert any(
        a.rule == "security.authenticated_access" and a.verdict == "PASS"
        for a in report.assertions
    )
