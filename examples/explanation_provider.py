"""Synthetic Ollama-compatible example. It does not run a model or call a service."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class ExampleProvider(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = self.headers.get("Content-Length", "")
        if (
            self.path != "/api/chat"
            or not length.isdecimal()
            or not 0 < int(length) <= 16_384
        ):
            self.send_error(400)
            return
        self.rfile.read(int(length))
        body = json.dumps(
            {
                "message": {
                    "content": "In the sample response, quantity has the wrong type. Check the recorded coverage before deciding what to rerun."
                }
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=11435)
    with ThreadingHTTPServer(
        ("127.0.0.1", parser.parse_args().port), ExampleProvider
    ) as server:
        server.serve_forever()
