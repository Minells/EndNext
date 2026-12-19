"""Generate synthetic OTLP JSON associated with a saved EndNext run."""

import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("report", type=Path)
parser.add_argument("--unlinked", action="store_true")
args = parser.parse_args()
report_id = json.loads(args.report.read_text(encoding="utf-8"))["run_id"]
attributes = {
    "endnext.run.id": "15fa299a-4a2d-47da-9a5c-be989b5db626"
    if args.unlinked
    else report_id,
    "k8s.namespace.name": "demo",
    "k8s.service.name": "items",
    "gateway.namespace.name": "demo",
    "gateway.route.name": "item-route",
}
print(
    json.dumps(
        {
            "resourceSpans": [
                {
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "traceId": "a" * 32,
                                    "spanId": "b" * 16,
                                    "attributes": [
                                        {"key": key, "value": {"stringValue": value}}
                                        for key, value in attributes.items()
                                    ],
                                }
                            ]
                        }
                    ]
                }
            ]
        },
        indent=2,
    )
)
