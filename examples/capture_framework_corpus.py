"""Regenerate synthetic framework responses with in-process test clients."""

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

import httpx

from endnext.api_v1 import FixtureChecker
from endnext.httpx_adapter import capture_response


@dataclass(frozen=True)
class Example:
    name: str
    method: str
    path: str
    status: int
    response: httpx.Response
    parameters: dict[str, str] | None = None
    regression: bool = False


def fastapi_examples():
    from fastapi import FastAPI, Response
    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient
    from pydantic import BaseModel

    class Item(BaseModel):
        quantity: int

    app = FastAPI(title="FastAPI items", version="1")

    @app.get("/items/{item_id}", response_model=Item)
    def item(item_id: int, changed: bool = False):
        if changed:
            return JSONResponse({"quantity": str(item_id)})
        return {"quantity": item_id}

    @app.delete("/items/{item_id}", status_code=204, response_class=Response)
    def remove_item(item_id: int):
        return Response(status_code=204)

    with TestClient(app) as client:
        return app.openapi(), [
            Example(
                "item",
                "GET",
                "/items/{item_id}",
                200,
                client.get("/items/7"),
                {"item_id": "7"},
            ),
            Example(
                "invalid-item",
                "GET",
                "/items/{item_id}",
                422,
                client.get("/items/invalid"),
                {"item_id": "invalid"},
            ),
            Example(
                "removed-item",
                "DELETE",
                "/items/{item_id}",
                204,
                client.delete("/items/7"),
                {"item_id": "7"},
            ),
            Example(
                "item",
                "GET",
                "/items/{item_id}",
                200,
                client.get("/items/7?changed=true"),
                {"item_id": "7"},
                regression=True,
            ),
        ]


def litestar_examples():
    from litestar import Litestar, Response, get
    from litestar.testing import TestClient

    @dataclass
    class User:
        user_id: int

    @get("/user/{user_id:int}", sync_to_thread=False)
    def user(user_id: int, changed: bool = False) -> User:
        if changed:
            return Response({"user_id": str(user_id)})
        return User(user_id)

    @get("/health", sync_to_thread=False)
    def health() -> dict[str, str]:
        return {"state": "ready"}

    app = Litestar(route_handlers=[user, health])
    with TestClient(app) as client:
        return app.openapi_schema.to_schema(), [
            Example(
                "user",
                "GET",
                "/user/{user_id}",
                200,
                client.get("/user/7"),
                {"user_id": "7"},
            ),
            Example("health", "GET", "/health", 200, client.get("/health")),
            Example(
                "user",
                "GET",
                "/user/{user_id}",
                200,
                client.get("/user/7?changed=true"),
                {"user_id": "7"},
                regression=True,
            ),
        ]


def django_ninja_examples():
    import django
    from django.conf import settings

    settings.configure(SECRET_KEY="synthetic-local-fixture")
    django.setup()
    from ninja import NinjaAPI, Schema
    from ninja.testing import TestClient

    class Total(Schema):
        result: int

    api = NinjaAPI(title="Django Ninja addition", version="1")

    @api.get("/add", response=Total)
    def add(request, left: int, right: int):
        return {"result": left + right}

    reply = TestClient(api).get("/add?left=7&right=2")
    response = httpx.Response(
        reply.status_code,
        headers={"Content-Type": reply.headers["Content-Type"]},
        content=reply.content,
    )
    return api.get_openapi_schema(path_prefix="/api"), [
        Example("add", "GET", "/api/add", 200, response),
    ]


GENERATORS = {
    "fastapi": fastapi_examples,
    "litestar": litestar_examples,
    "django-ninja": django_ninja_examples,
}


def generate(framework, output):
    started = perf_counter()
    output.mkdir(parents=True, exist_ok=True)
    document, observations = GENERATORS[framework]()
    contract = output / "openapi.json"
    contract.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    checker = FixtureChecker(contract)
    first_result = None
    cases = []
    for example in observations:
        captured = capture_response(
            example.response,
            case=example.name,
            method=example.method,
            path_template=example.path,
            path_parameters=example.parameters,
            expected_status=example.status,
        )
        result = captured.check(checker)
        expected_code = int(example.regression)
        if result.exit_code != expected_code:
            raise RuntimeError(f"{framework}/{example.name}: {result.to_report()}")
        if first_result is None:
            first_result = perf_counter() - started
        suffix = "-regression" if example.regression else ""
        filename = f"{example.name}{suffix}.json"
        captured.save_fixture(output / filename)
        if example.regression:
            continue
        cases.append((example.name, f"{example.method} {example.path}", filename))

    selected = sorted({operation for _, operation, _ in cases})
    plan = [f"select = {json.dumps(selected)}"]
    for name, operation, filename in cases:
        plan += [
            "",
            "[[cases]]",
            f"name = {json.dumps(name)}",
            f"operation = {json.dumps(operation)}",
            'source = "fixture"',
            f"fixture = {json.dumps(filename)}",
        ]
    (output / "suite.toml").write_text("\n".join(plan) + "\n", encoding="utf-8")
    print(f"{framework}: {first_result:.3f}s to first verdict")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("framework", nargs="*", choices=tuple(GENERATORS))
    arguments = parser.parse_args()
    for name in arguments.framework or GENERATORS:
        generate(name, arguments.output / name)


if __name__ == "__main__":
    main()
