"""Verify an already-read HTTPX response with a synthetic test contract."""

import sys

import httpx

from endnext.api_v1 import FixtureChecker
from endnext.httpx_adapter import capture_response


def verify_item_response(response: httpx.Response, contract: str) -> None:
    observation = capture_response(
        response,
        case="item-detail",
        method="GET",
        path_template="/items/{id}",
        path_parameters={"id": "sample"},
        expected_status=200,
    )
    result = observation.check(FixtureChecker(contract))
    assert result.exit_code == 0, result.assertion
    print("PASS GET /items/{id}")


if __name__ == "__main__":
    verify_item_response(httpx.Response(200, json={"quantity": 7}), sys.argv[1])
