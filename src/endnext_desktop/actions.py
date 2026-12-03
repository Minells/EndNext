"""Evidence review through EndNext's existing versioned readers and renderers."""

import json
import tempfile
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from endnext.answer import summarize
from endnext.baseline import compare, render_diff, render_summary
from endnext.dashboard import load_dashboard
from endnext.dashboard_html import render_dashboard
from endnext.exceptions import load_exceptions
from endnext.inputs import InputError
from endnext.reporting import SavedReport, render


def review(
    work: Path,
    report: bytes,
    baseline: bytes | None,
    exceptions: str,
    format: str,
    observation: bytes | None,
) -> object:
    with tempfile.TemporaryDirectory(dir=work) as temp:
        folder = Path(temp)
        current = folder / "current.json"
        current.write_bytes(report)
        before = folder / "baseline.json" if baseline is not None else None
        if before is not None and baseline is not None:
            before.write_bytes(baseline)
        waived = (
            folder / "exceptions.toml" if exceptions and before is not None else None
        )
        if waived is not None:
            waived.write_text(exceptions, encoding="utf-8")
        if format == "html":
            return {
                "text": render_dashboard(load_dashboard(current, before, waived)),
                "name": "endnext.html",
                "type": "text/html",
            }
        if format in {"text", "markdown"}:
            saved = SavedReport.load(current)
            return {
                "text": render(saved, markdown=format == "markdown"),
                "name": "endnext.md" if format == "markdown" else "endnext.txt",
                "type": "text/plain",
            }
        if format in {"diff_text", "diff_json", "summary"}:
            if before is None:
                raise InputError("Choose a baseline before exporting a comparison.")
            delta = compare(
                SavedReport.load(before),
                SavedReport.load(current),
                exceptions=load_exceptions(waived, today=datetime.now(UTC).date())
                if waived
                else None,
            )
            return {
                "text": render_summary(delta)
                if format == "summary"
                else render_diff(delta, output_format=format.removeprefix("diff_")),
                "name": "endnext-comparison."
                + (
                    "json"
                    if format == "diff_json"
                    else "md"
                    if format == "summary"
                    else "txt"
                ),
                "type": "text/plain",
            }
        if format == "evidence":
            SavedReport.load(current)
            return {
                "text": report.decode(),
                "name": "endnext-evidence.json",
                "type": "application/json",
            }
        if format == "observation":
            SavedReport.load(current)
            if observation is None:
                raise InputError("This run has no linked client observation.")
            return {
                "text": observation.decode(),
                "name": "endnext-observation.json",
                "type": "application/json",
            }
        if format not in {"", "headline", "reader", "reference"}:
            raise InputError("Choose a supported export format.")
        model = load_dashboard(current, before, waived)
        if format == "reference":
            return {
                "compared": model.comparison.diff.compared_checks
                if model.comparison
                else 0
            }
        answer = asdict(summarize(model))
        if format == "headline":
            return answer
        if format == "reader":
            return {
                "answer": answer,
                "cases": [asdict(case) for case in model.current.cases],
            }
        diff = model.comparison.diff if model.comparison is not None else None
        return {
            "model": asdict(model),
            "answer": answer,
            "raw": json.loads(report),
            "observed": observation is not None,
            "comparison_status": {
                "blocking": diff.blocking_regressions,
                "incomplete": diff.incomplete_verification,
            }
            if diff is not None
            else None,
        }
