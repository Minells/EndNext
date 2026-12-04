"""Synthetic API for the desktop first and second visit."""

import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--regression-file", type=Path)
    parser.add_argument("--slow-file", type=Path)
    parser.add_argument("--dependency-file", type=Path)
    args = parser.parse_args()
    contract = json.loads(Path(__file__).with_name("items.openapi.json").read_text())
    item = contract["paths"]["/items/{id}"]["get"]
    response = item["responses"]["200"]
    contract["paths"]["/items"] = {
        "get": {"operationId": "listItems", "responses": {"200": response}}
    }
    contract["paths"]["/items/search"] = {
        "post": {"operationId": "searchItems", "responses": {"200": response}}
    }
    contract["paths"][
        "/inventory/products/availability/in/warehouses/for/same-day-fulfillment/with-a-very-long-operation-path"
    ] = {"head": {"responses": {"204": {"description": "Available"}}}}
    if args.dependency_file:
        contract["paths"]["/verify-dependency"] = {
            "get": {"operationId": "verifyDependency", "responses": {"200": response}}
        }
    prefixed = {
        **contract,
        "paths": {f"/service{key}": value for key, value in contract["paths"].items()},
    }

    class Demo(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            payload, media, status = None, "application/json", 200
            if self.path in {"/docs", "/service/guide"}:
                media = "text/html"
                schema = (
                    "/service/schema.json"
                    if self.path.startswith("/service")
                    else "/openapi.json"
                )
                payload = f"<!doctype html><html><script>SwaggerUIBundle({{url: '{schema}'}})</script></html>"
            elif self.path == "/openapi.json":
                payload = json.dumps(contract)
            elif self.path == "/service/schema.json":
                payload = json.dumps(prefixed)
            elif self.path == "/incompatible.json":
                payload = json.dumps({**contract, "openapi": "3.2.0"})
            elif self.path == "/dependency" and args.dependency_file:
                payload = '{"quantity":3}'
            elif self.path == "/verify-dependency" and args.dependency_file:
                import httpx

                from endnext.inputs import InputError
                from endnext.policy import Target
                from endnext.resilience import demo_client

                try:
                    target = Target.load(
                        {
                            "origin": args.dependency_file.read_text().strip(),
                            "authorized": True,
                            "path_prefix": "/dependency",
                        }
                    )
                    with httpx.Client(
                        base_url=target.origin, trust_env=False, timeout=2
                    ) as client:
                        status = demo_client(client, attempts=3) or 502
                except (OSError, InputError):
                    status = 503
                payload = '{"quantity":3}'
            elif self.path in {
                "/items",
                "/items/sample",
                "/service/items",
                "/service/items/sample",
            }:
                if (
                    self.path == "/items/sample"
                    and args.slow_file is not None
                    and args.slow_file.exists()
                ):
                    args.slow_file.write_text("request started", encoding="utf-8")
                    time.sleep(5)
                regression = (
                    args.regression_file is not None and args.regression_file.exists()
                )
                payload = json.dumps({"quantity": "3" if regression else 3})
            else:
                payload, status = "{}", 404
            encoded = payload.encode()
            self.send_response(status)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            try:
                self.wfile.write(encoded)
            except BrokenPipeError:
                return

        def log_message(self, *_: object) -> None:
            return

    with ThreadingHTTPServer(("127.0.0.1", args.port), Demo) as server:
        print(server.server_port, flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
