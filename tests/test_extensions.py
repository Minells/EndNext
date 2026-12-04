import json
import os
import signal
import subprocess
import sys
from http.server import BaseHTTPRequestHandler

import pytest
from test_check import ENTRY_POINT, EXAMPLES, FAIL, SENTINEL, cli, run_cli
from test_desktop import listening

from endnext.inputs import InputError
from endnext.protocols import _graphql_value, _proto_message, _proto_value


def test_graphql_type_evidence_handles_partial_shapes_and_native_types():
    integer = {"kind": "SCALAR", "name": "Int"}
    sequence = {"kind": "LIST", "ofType": integer}
    item = {
        "kind": "OBJECT",
        "name": "Item",
        "fields": [{"name": "units", "type": integer}],
    }
    union = {"kind": "UNION", "name": "Result", "possibleTypes": [{"name": "Item"}]}
    color = {"kind": "ENUM", "name": "Color", "enumValues": [{"name": "RED"}]}
    types = {"Item": item, "Result": union, "Color": color}
    for given, declared, expected in (
        (0, "invalid", "INCONCLUSIVE"),
        (0, {}, "INCONCLUSIVE"),
        (None, {"kind": "NON_NULL", "ofType": integer}, "FAIL"),
        (None, integer, "PASS"),
        (True, integer, "FAIL"),
        (2**31, integer, "FAIL"),
        (2.5, {"kind": "SCALAR", "name": "Float"}, "PASS"),
        ([], {"kind": "SCALAR", "name": "Custom"}, "INCONCLUSIVE"),
        (3, sequence, "FAIL"),
        ([2, 4], sequence, "PASS"),
        ([1, "two"], sequence, "FAIL"),
        ("RED", color, "PASS"),
        ("BLUE", color, "FAIL"),
        ("RED", {"kind": "ENUM", "name": "Missing"}, "INCONCLUSIVE"),
        (1, item, "FAIL"),
        ({"units": "bad"}, item, "FAIL"),
        ({"__typename": "Item", "units": 4}, item, "PASS"),
        ({"__typename": "Other"}, item, "FAIL"),
        ({"alias": 1}, item, "INCONCLUSIVE"),
        ({"units": 4}, union, "INCONCLUSIVE"),
        ({"__typename": "None"}, union, "FAIL"),
        ({"__typename": "Item", "units": 4}, union, "PASS"),
        ("input", {"kind": "INPUT_OBJECT", "name": "Unknown"}, "INCONCLUSIVE"),
    ):
        outcome = _graphql_value(given, declared, types, "/data/item")
        assert (outcome.verdict if outcome else "PASS") == expected
    with pytest.raises(InputError, match="duplicate names"):
        _graphql_value(
            "RED", color, {"Color": {"enumValues": [{"name": "RED"}] * 2}}, "/color"
        )


@pytest.mark.parametrize(
    ("kind", "value", "expected"),
    [
        ("TYPE_INT64", "-9223372036854775808", "PASS"),
        ("TYPE_UINT64", "18446744073709551616", "FAIL"),
        ("TYPE_SFIXED32", "-1", "PASS"),
        ("TYPE_UINT32", -1, "FAIL"),
        ("TYPE_FLOAT", "NaN", "PASS"),
        ("TYPE_DOUBLE", 1.5, "PASS"),
        ("TYPE_FLOAT", "invalid", "FAIL"),
        ("TYPE_BOOL", True, "PASS"),
        ("TYPE_BOOL", 1, "FAIL"),
        ("TYPE_STRING", "item", "PASS"),
        ("TYPE_STRING", {}, "FAIL"),
        ("TYPE_BYTES", "aGk", "PASS"),
        ("TYPE_BYTES", "$invalid", "FAIL"),
        ("TYPE_BYTES", None, "FAIL"),
        ("TYPE_ENUM", "RED", "PASS"),
        ("TYPE_ENUM", 1, "PASS"),
        ("TYPE_ENUM", "BLUE", "FAIL"),
        ("TYPE_GROUP", [], "INCONCLUSIVE"),
        ("TYPE_MESSAGE", {}, "INCONCLUSIVE"),
    ],
)
def test_protojson_value_semantics(kind, value, expected):
    result = _proto_value(
        value,
        {"type": kind, "typeName": ".Color"},
        {},
        {"Color": {"RED"}},
        "/message/color",
    )
    assert (result.verdict if result else "PASS") == expected


def test_protojson_message_uses_required_field_rules_repetition_and_oneof():
    fields = [
        {
            "name": "item_name",
            "jsonName": "itemName",
            "label": "LABEL_REQUIRED",
            "type": "TYPE_STRING",
        },
        {"name": "lines", "label": "LABEL_REPEATED", "type": "TYPE_STRING"},
        {"name": "bin", "oneofIndex": 0, "type": "TYPE_STRING"},
        {"name": "shelf", "oneofIndex": 0, "type": "TYPE_STRING"},
    ]
    messages = {"Item": {"field": fields}, "ItemMap": {"options": {"mapEntry": True}}}
    for given, expected in (
        ({"itemName": "box", "lines": ["a", "b"], "bin": "east"}, "PASS"),
        ({"item_name": "box", "lines": None}, "PASS"),
        ([], "FAIL"),
        ({"unknown": 1}, "FAIL"),
        ({}, "FAIL"),
        ({"itemName": "box", "item_name": "box"}, "FAIL"),
        ({"itemName": "box", "lines": "line"}, "FAIL"),
        ({"itemName": "box", "lines": [None]}, "FAIL"),
        ({"itemName": "box", "bin": "east", "shelf": "west"}, "FAIL"),
    ):
        result = _proto_message(given, "Item", messages, {}, "/message")
        assert (result.verdict if result else "PASS") == expected
    assert (
        _proto_message({}, "ItemMap", messages, {}, "/message").verdict
        == "INCONCLUSIVE"
    )


def test_explanation_previews_exact_safe_facts_and_survives_provider_failures(tmp_path):
    current = tmp_path / "current.json"
    response = cli(fixture=FAIL, offline=True)
    assert response.returncode == 1
    current.write_text(response.stdout)
    disabled = run_cli("explain", current, offline=True)
    plain = json.loads(disabled.stdout)
    assert disabled.returncode == 0 and plain["provider"] == "disabled"
    assert "Field: /quantity" in plain["evidence"]["lines"]
    seen = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == "/api/chat"
            seen.append(
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            )
            self.send_response(503 if len(seen) == 2 else 200)
            self.end_headers()
            outgoing = b'{"message":{"content":"Quantity must be a whole number."}}'
            self.wfile.write(
                outgoing
                if len(seen) < 3
                else b'{"message": {}}'
                if len(seen) == 3
                else b"x" * 65_537
            )

        def log_message(self, *_):
            pass

    with listening(Provider) as origin:
        args = ("explain", current, "--provider", origin, "--model", "synthetic")
        assert (
            run_cli("explain", current, "--case", "absent", offline=True).returncode
            == 2
        )
        assert run_cli("explain", current, "--send", offline=True).returncode == 2
        preview = json.loads(run_cli(*args, offline=True).stdout)
        assert preview["provider"] == "preview" and not seen
        case_name = json.loads(current.read_text())["case"]
        focused = json.loads(run_cli(*args, "--case", case_name, offline=True).stdout)
        assert focused["evidence"] == preview["evidence"]
        assert SENTINEL not in json.dumps(preview["request"])
        result = json.loads(run_cli(*args, "--send").stdout)
        assert result["explanation"] == "Quantity must be a whole number."
        assert result["provider"] == "responded"
        assert seen == [preview["request"]]
        error = json.loads(run_cli(*args, "--send").stdout)
        assert error["provider"] == "error" and error["evidence"] == plain["evidence"]
        for _ in range(2):
            assert json.loads(run_cli(*args, "--send").stdout)["provider"] == "error"
    unavailable = json.loads(run_cli(*args, "--send").stdout)
    assert (
        unavailable["provider"] == "unavailable"
        and unavailable["evidence"] == plain["evidence"]
    )


def test_install_apply_disable_and_reject_invalid_declarative_plugin(tmp_path):
    current = tmp_path / "current.json"
    current.write_text(cli(offline=True).stdout)
    args = ("plugin", "--store", tmp_path / "installed")
    name = "example.item-status"
    installed = run_cli(
        *args, "install", EXAMPLES / "status-rule.endnext.json", offline=True
    )
    assert installed.returncode == 0
    assert (
        run_cli(
            *args, "install", EXAMPLES / "status-rule.endnext.json", offline=True
        ).returncode
        == 2
    )
    assert (
        run_cli(*args, "apply", "../item-status", current, offline=True).returncode == 2
    )
    extended = run_cli(*args, "apply", name, current, offline=True)
    assert extended.returncode == 1
    report = json.loads(extended.stdout)
    (finding,) = [
        item for item in report["cases"][0]["assertions"] if item["verdict"] == "FAIL"
    ]
    assert finding["rule"] == f"plugin.{name}"
    assert finding["provenance"] == "Rule plugin example.item-status 1.0.0"
    output = tmp_path / "derived.json"
    output.write_text(extended.stdout)
    html = tmp_path / "evidence.html"
    assert run_cli("dashboard", output, "--output", html, offline=True).returncode == 0
    assert finding["provenance"] in html.read_text()
    assert run_cli(*args, "disable", name, offline=True).returncode == 0
    assert run_cli(*args, "apply", name, output, offline=True).returncode == 0
    invalid = tmp_path / "invalid.json"
    invalid.write_text('{"interface":"endnext.rule/v2"}')
    assert run_cli(*args, "install", invalid, offline=True).returncode == 2
    (tmp_path / "installed" / f"{name}.json").write_text("{}")
    error = run_cli(*args, "apply", name, current, offline=True)
    assert error.returncode == 2 and not error.stdout
    assert "endnext.rule/v1" in error.stderr
    assert json.loads(current.read_text())["counts"]["FAIL"] == 0


def test_plugin_marks_missing_http_metadata_and_preserves_input_coverage(tmp_path):
    raw = json.loads(cli(offline=True).stdout)
    operation = raw["operation"]
    raw["coverage"] = {
        "operations": [
            {
                "operation": operation,
                "selected": True,
                "executed": True,
                "incomplete": False,
            }
        ]
    }
    raw.pop("observation")
    current = tmp_path / "partial.json"
    current.write_text(json.dumps(raw))
    store = tmp_path / "rules"
    args = ("plugin", "--store", store)
    assert (
        run_cli(
            *args, "install", EXAMPLES / "status-rule.endnext.json", offline=True
        ).returncode
        == 0
    )
    result = run_cli(*args, "apply", "example.item-status", current, offline=True)
    assert result.returncode == 2, result.stderr
    assert json.loads(result.stdout)["coverage"]["operations"][0]["incomplete"]
    invalid = json.loads((EXAMPLES / "status-rule.endnext.json").read_text())
    manifest = tmp_path / "invalid.json"
    manifest.write_text(json.dumps({**invalid, "status": 900}))
    assert (
        "valid HTTP status" in run_cli(*args, "install", manifest, offline=True).stderr
    )
    manifest.write_text(json.dumps({**invalid, "version": "beta"}))
    assert (
        "major.minor.patch" in run_cli(*args, "install", manifest, offline=True).stderr
    )
    (store / "example.item-status.json").write_text(
        json.dumps({**invalid, "id": "different"})
    )
    assert (
        "record is invalid"
        in run_cli(*args, "apply", "example.item-status", current, offline=True).stderr
    )


@pytest.mark.parametrize(
    ("protocol", "name", "description", "body", "code", "rule"),
    [
        (
            "graphql",
            "item",
            "introspection",
            {"data": {"item": {"quantity": 7}}},
            0,
            "graphql.response.type",
        ),
        (
            "graphql",
            "item",
            "introspection",
            {"data": {"item": {"quantity": SENTINEL}}},
            1,
            "graphql.response.type",
        ),
        ("graphql", "item", "introspection", {"data": {}}, 2, "graphql.response.type"),
        (
            "graphql",
            "item",
            "introspection",
            {"errors": [{"message": SENTINEL}]},
            1,
            "graphql.execution",
        ),
        (
            "grpc",
            "items.v1.Items.GetItem",
            "descriptor",
            {"grpcStatus": 0, "message": {"quantity": 7}},
            0,
            "grpc.response.type",
        ),
        (
            "grpc",
            "items.v1.Items.GetItem",
            "descriptor",
            {"grpcStatus": 0, "message": {"quantity": SENTINEL}},
            1,
            "grpc.response.type",
        ),
        (
            "grpc",
            "items.v1.Items.GetItem",
            "descriptor",
            {"message": {"quantity": 7}},
            2,
            "grpc.status",
        ),
        (
            "grpc",
            "items.v1.Items.GetItem",
            "descriptor",
            {"grpcStatus": 14},
            1,
            "grpc.status",
        ),
    ],
)
def test_protocols_check_saved_responses_without_network(
    tmp_path, protocol, name, description, body, code, rule
):
    path = tmp_path / "saved.json"
    path.write_text(json.dumps(body))
    result = run_cli(
        protocol,
        EXAMPLES / f"items.{protocol}-{description}.json",
        path,
        "--operation",
        name,
        offline=True,
    )
    assert result.returncode == code, result.stderr
    assert SENTINEL not in result.stdout
    saved = json.loads(result.stdout)
    assert saved["operation"]["method"] == protocol.upper()
    assert (
        next(item["verdict"] for item in saved["assertions"] if item["rule"] == rule)
        == {0: "PASS", 1: "FAIL", 2: "INCONCLUSIVE"}[code]
    )
    output = tmp_path / "report.json"
    output.write_text(result.stdout)
    assert run_cli("report", output, offline=True).returncode == 0


def test_protocols_identify_invalid_descriptions_and_unsupported_streaming(tmp_path):
    invalid = tmp_path / "schema.json"
    response = tmp_path / "response.json"
    response.write_text("{}")
    for protocol, operation, description, diagnostic in (
        ("graphql", "invalid.name", {}, "single root"),
        ("graphql", "item", {}, "__schema"),
        (
            "graphql",
            "missing",
            json.loads((EXAMPLES / "items.graphql-introspection.json").read_text()),
            "no matching root",
        ),
        ("grpc", "wrong", {}, "qualified service"),
        ("grpc", "items.v1.Items.GetItem", {}, "FileDescriptorSet"),
        ("grpc", "items.v1.Items.GetItem", {"file": [None]}, "Invalid file"),
        (
            "grpc",
            "items.v1.Items.GetItem",
            {"file": [{"package": "invalid package"}]},
            "Invalid protobuf package",
        ),
        (
            "grpc",
            "items.v1.Items.Missing",
            json.loads((EXAMPLES / "items.grpc-descriptor.json").read_text()),
            "no matching gRPC",
        ),
    ):
        invalid.write_text(json.dumps(description))
        result = run_cli(
            protocol, invalid, response, "--operation", operation, offline=True
        )
        assert result.returncode == 2 and diagnostic in result.stderr
    descriptor = json.loads((EXAMPLES / "items.grpc-descriptor.json").read_text())
    descriptor["file"][0]["service"][0]["method"][0]["serverStreaming"] = True
    invalid.write_text(json.dumps(descriptor))
    assert (
        "unary"
        in run_cli(
            "grpc",
            invalid,
            response,
            "--operation",
            "items.v1.Items.GetItem",
            offline=True,
        ).stderr
    )
    response.write_text('{"errors": [1]}')
    assert (
        "errors array"
        in run_cli(
            "graphql",
            EXAMPLES / "items.graphql-introspection.json",
            response,
            "--operation",
            "item",
            offline=True,
        ).stderr
    )


def test_telemetry_links_resources_only_with_matching_trace_association(tmp_path):
    result = tmp_path / "result.json"
    result.write_text(cli(offline=True).stdout)
    trace = tmp_path / "trace.json"
    sample = [sys.executable, str(EXAMPLES / "telemetry_sample.py"), str(result)]
    trace.write_bytes(subprocess.check_output(sample, timeout=5))
    args = (
        "telemetry",
        result,
        trace,
        "--resource",
        EXAMPLES / "items.kubernetes-service.json",
        "--resource",
        EXAMPLES / "items.gateway-route.json",
    )
    linked = json.loads(run_cli(*args, offline=True).stdout)
    assert (
        linked["correlated"]
        and linked["run_id"] == json.loads(result.read_text())["run_id"]
    )
    (span,) = linked["matches"]
    assert span["traceId"] == "a" * 32
    assert {item["kind"] for item in span["resources"]} == {"Service", "HTTPRoute"}
    trace.write_bytes(subprocess.check_output([*sample, "--unlinked"], timeout=5))
    unlinked = json.loads(run_cli(*args, offline=True).stdout)
    assert not unlinked["correlated"] and not unlinked["matches"]

    raw = json.loads(subprocess.check_output(sample, timeout=5))
    group = raw["resourceSpans"][0]
    span = group["scopeSpans"][0]["spans"][0]
    group["resource"] = {"attributes": span["attributes"]}
    span["attributes"] = [None, {"key": "raw.body", "value": {"stringValue": SENTINEL}}]
    trace.write_text(json.dumps(raw))
    assert SENTINEL not in run_cli(*args, offline=True).stdout
    assert json.loads(run_cli("telemetry", result, trace, offline=True).stdout)[
        "correlated"
    ]
    span["spanId"] = "0" * 16
    trace.write_text(json.dumps(raw))
    assert "hexadecimal" in run_cli(*args, offline=True).stderr
    group["resource"]["attributes"].append(group["resource"]["attributes"][0])
    trace.write_text(json.dumps(raw))
    assert "repeats" in run_cli(*args, offline=True).stderr
    trace.write_text("{}")
    assert "resourceSpans" in run_cli(*args, offline=True).stderr
    invalid = tmp_path / "resource.json"
    invalid.write_text('{"kind":"Pod"}')
    assert (
        "Kubernetes Service"
        in run_cli(
            "telemetry", result, trace, "--resource", invalid, offline=True
        ).stderr
    )
    invalid.write_text('{"kind":"Service","metadata":{"name":"INVALID"}}')
    assert (
        "valid name"
        in run_cli(
            "telemetry", result, trace, "--resource", invalid, offline=True
        ).stderr
    )
    doc = json.loads(result.read_text())
    doc["run_id"] = "invalid"
    result.write_text(json.dumps(doc))
    assert "valid run ID" in run_cli(*args, offline=True).stderr


def test_local_publication_requires_recipient_grant_and_supports_project_isolation(
    tmp_path,
):
    report = tmp_path / "result.json"
    report.write_text(cli(fixture=FAIL, offline=True).stdout)
    store = tmp_path / "owner"
    args = ("share", "--store", store)
    first = json.loads(
        run_cli(
            *args,
            "publish",
            report,
            "--project",
            "alpha",
            "--recipient",
            "casey",
            offline=True,
        ).stdout
    )
    second = json.loads(
        run_cli(
            *args,
            "publish",
            report,
            "--project",
            "beta",
            "--recipient",
            "devon",
            offline=True,
        ).stdout
    )
    assert (
        first["access_token"]
        not in (store / "alpha" / (first["publication"] + ".json")).read_text()
    )
    with subprocess.Popen(
        [str(ENTRY_POINT), *map(str, args), "serve", "--port", "0"],
        text=True,
        stdout=subprocess.PIPE,
    ) as server:
        try:
            assert server.stdout is not None
            address = server.stdout.readline().strip()
            assert address.startswith("http://127.0.0.1:")

            def read(publication, project, recipient, token):
                return subprocess.run(
                    [
                        str(ENTRY_POINT),
                        "share",
                        "read",
                        address,
                        publication,
                        "--project",
                        project,
                        "--recipient",
                        recipient,
                    ],
                    env=os.environ | {"ENDNEXT_SHARE_TOKEN": token},
                    text=True,
                    capture_output=True,
                    timeout=10,
                    check=False,
                )

            allowed = read(
                first["publication"], "alpha", "casey", first["access_token"]
            )
            assert (
                allowed.returncode == 0
                and "/quantity" in allowed.stdout
                and SENTINEL not in allowed.stdout
            )
            assert (
                read(
                    first["publication"], "alpha", "devon", first["access_token"]
                ).returncode
                == 2
            )
            assert (
                read(
                    first["publication"], "beta", "casey", first["access_token"]
                ).returncode
                == 2
            )
            assert (
                read(
                    second["publication"], "beta", "devon", first["access_token"]
                ).returncode
                == 2
            )
            assert (
                run_cli(
                    *args,
                    "revoke",
                    first["publication"],
                    "--project",
                    "alpha",
                    offline=True,
                ).returncode
                == 0
            )
            assert (
                read(
                    first["publication"], "alpha", "casey", first["access_token"]
                ).returncode
                == 2
            )
            assert (
                read(
                    second["publication"], "beta", "devon", second["access_token"]
                ).returncode
                == 0
            )
        finally:
            if os.name == "posix":
                server.send_signal(signal.SIGINT)
            else:
                server.terminate()
