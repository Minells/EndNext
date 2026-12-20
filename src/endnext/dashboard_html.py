"""Render the dashboard model as HTML with embedded, package-owned assets."""

from base64 import b64encode
from collections.abc import Iterable
from hashlib import sha256
from html import escape
from importlib.resources import files
from typing import Literal

from .answer import summarize
from .causes import field_list, group_causes, worth_grouping
from .coverage import Coverage
from .dashboard import ChangeEvidence, Comparison, Dashboard, Evidence
from .evidence import VERDICTS, Operation
from .reporting import SavedReport, safe_terminal

type View = Literal["results", "comparison"]

_STATE = {
    "PASS": "success",
    "FAIL": "error",
    "WARN": "warning",
    "SKIPPED": "neutral",
    "INCONCLUSIVE": "info",
    "ERROR": "error",
    "Missing": "neutral",
}
_ASSETS = files("endnext").joinpath("_dashboard_assets")


def _text(value: str) -> str:
    return escape("\n".join(map(safe_terminal, value.split("\n"))))


def _brand() -> str:
    def image(name: str) -> str:
        data = b64encode(_ASSETS.joinpath(name).read_bytes()).decode("ascii")
        return f"data:image/svg+xml;base64,{data}"

    return (
        f'<img class="wordmark-light" src="{image("logo-light.svg")}" alt="EndNext">'
        f'<img class="wordmark-dark" src="{image("logo-dark.svg")}" alt="EndNext">'
        f'<img class="symbol" src="{image("symbol.svg")}" alt="EndNext">'
    )


def _operation(operation: Operation) -> str:
    return (
        f'<code class="operation"><span class="method">{_text(operation.method)}</span> '
        f"<span>{_text(operation.path_template)}</span></code>"
    )


def _state(verdict: str) -> str:
    return f'<span class="verdict {_STATE[verdict]}">{verdict}</span>'


def _field(field: str | None) -> str:
    if field is None:
        return '<span class="muted">—</span>'
    return f"<code>{_text(field or '(root)')}</code>"


def _coverage(coverage: Coverage | None) -> str:
    if coverage is None:
        return '<p class="muted">Coverage unavailable</p>'
    selected = sum(item.selected for item in coverage.operations)
    executed = sum(item.executed for item in coverage.operations)
    summary = (
        f"<b>{executed}/{selected}</b> selected operations with executed checks"
        f' <span aria-hidden="true">·</span> <b>{coverage.incomplete}/{selected}</b> incomplete'
    )
    items = "".join(
        f'<li>{_operation(item.operation)} <span class="muted">'
        f"{'Executed checks' if item.executed else 'No executed checks'}"
        f"{' · Incomplete verification' if item.incomplete else ''}</span></li>"
        for item in coverage.operations
        if item.selected
    )
    return (
        f'<details class="coverage"><summary>{summary}</summary>'
        f"<p>{len(coverage.operations)} contract operations · {selected} selected</p>"
        f"{f'<ul>{items}</ul>' if items else '<p>No selected operations.</p>'}"
        "</details>"
    )


def _causes(report: SavedReport) -> str:
    causes = group_causes(report)
    if not worth_grouping(causes):
        return ""
    findings = sum(cause.occurrences for cause in causes)
    items = "".join(
        f"<li>{_state(cause.verdict)} <b>{cause.occurrences}×</b> "
        f"{_text(cause.reason)}"
        + (f" <code>{_text(field_list(cause))}</code>" if cause.fields else "")
        + f'<span class="muted"> · {len(cause.cases)} cases · '
        f"{len(cause.operations)} operations · {_text(cause.rule)}</span></li>"
        for cause in causes
    )
    return (
        f'<details class="causes" open><summary><b>{findings}</b> findings share '
        f"<b>{len(causes)}</b> causes</summary><ol>{items}</ol></details>"
    )


def _run_status(report: SavedReport) -> str:
    requests = (
        "Request count unavailable"
        if report.requests_sent is None
        else f"{report.requests_sent} requests sent"
    )
    return (
        f'<div class="run-status"><p>{requests}</p>{_coverage(report.coverage)}</div>'
    )


def _counts(counts: Iterable[tuple[str, int]]) -> str:
    return (
        '<dl class="counts">'
        + "".join(
            f'<div><dt class="{_STATE.get(label, "neutral")}">{label}</dt><dd>{num}</dd></div>'
            for label, num in counts
        )
        + "</dl>"
    )


def _option(value: str, label: str) -> str:
    return f'<option value="{_text(value)}">{_text(label)}</option>'


def _filters(
    view: View, choices: Iterable[tuple[str, str]], sources: Iterable[str]
) -> str:
    change_view = view == "comparison"
    label = "Change" if change_view else "Verdict"
    options = "".join(_option(value, name) for value, name in choices)
    source_options = "".join(_option(source, source) for source in sorted(set(sources)))
    return f"""
<form class="filters" data-enhance hidden>
  <div class="search-control">
    <label for="{view}-query">Search</label>
    <input type="search" id="{view}-query"
           placeholder="Operation, case, rule or field" autocomplete="off">
  </div>
  <div>
    <label for="{view}-status">{label}</label>
    <select id="{view}-status"><option value="">All</option>{options}</select>
  </div>
  <div>
    <label for="{view}-source">Source</label>
    <select id="{view}-source"><option value="">All</option>{source_options}</select>
  </div>
  <button type="reset">Clear filters</button>
</form>"""


def _row(
    view: View, index: int, evidence: Evidence, change: ChangeEvidence | None = None
) -> str:
    case, assertion = evidence.case, evidence.assertion
    row_id = f"{view}-row-{index}"
    target = f"{view}-detail-{index}"
    status: str = assertion.verdict
    change_cell = compact_kind = ""
    verdict = _state(status)
    field = assertion.field
    search_fields = [field or ""]
    if change is not None:
        status = change.change.kind
        before, after = change.change.baseline, change.change.current
        if field is None and before is not None:
            field = before.field
        verdict = (
            f'<div class="transition">{_state(before.verdict if before else "Missing")}'
            '<span class="transition-arrow" aria-hidden="true">→</span>'
            f'<span class="sr-only"> to </span>{_state(after.verdict if after else "Missing")}</div>'
        )
        label = status.replace("_", " ").capitalize()
        change_cell = f'<td class="change-kind">{label}</td>'
        compact_kind = f'<span class="compact-kind">{label}</span>'
        search_fields.extend(state.field or "" for state in (before, after) if state)
    search = " ".join(
        (
            case.operation.method,
            case.operation.path_template,
            case.operation.operation_id or "",
            case.name,
            assertion.rule,
            *search_fields,
        )
    )
    return f"""
<tr id="{row_id}" data-status="{status}" data-source="{_text(case.source)}" data-search="{_text(search)}">
  <th scope="row">
    <a href="#{target}" data-detail-link>{_operation(case.operation)}
      <span class="sr-only"> {_text(case.name)} {_text(assertion.rule)} {_text(assertion.field or "")}</span>
    </a>
    <span class="row-case">{_text(case.name)}</span>
    <code class="row-rule">{_text(assertion.rule)}</code>
  </th>
  <td class="field">{_field(field)}</td>
  <td>{verdict}{compact_kind}</td>{change_cell}
</tr>"""


def _meta(label: str, value: str | None) -> str:
    if value is None:
        return ""
    return f"<div><dt>{label}</dt><dd><code>{_text(value)}</code></dd></div>"


def _assertion(evidence: Evidence) -> str:
    case, assertion = evidence.case, evidence.assertion
    observed = (
        f'<code class="observed-type">{_text(assertion.observed_type)}</code>'
        if assertion.observed_type
        else ""
    )
    metadata = (
        _meta("Case", case.name)
        + _meta("Rule", assertion.rule)
        + _meta("Rule provenance", assertion.provenance)
        + _meta("Source", case.source)
        + _meta("Fixture", case.fixture)
        + _meta("Auth profile", case.auth_profile)
        + _meta("Operation ID", case.operation.operation_id)
    )
    return f"""
<div class="evidence-pair">
  <div class="expectation"><h4>Expectation</h4><p>{_text(assertion.expectation) or "Unavailable"}</p></div>
  <div class="evidence-divider" aria-hidden="true"><span></span></div>
  <div class="observation"><h4>Observed evidence</h4>{observed}
    <p>{_text(assertion.reason) or "Unavailable"}</p>
  </div>
</div>
<dl class="metadata">{metadata}</dl>"""


def _detail(
    view: View,
    index: int,
    evidence: Evidence,
    *,
    initial: bool,
    change: ChangeEvidence | None = None,
) -> str:
    case, assertion = evidence.case, evidence.assertion
    target = f"{view}-detail-{index}"
    badge = _state(assertion.verdict)
    reported = ""
    other = ""
    exception = ""
    if change is not None:
        finding = change.change
        badge = f'<span class="change-label">{finding.kind.replace("_", " ").capitalize()}</span>'
        if finding.blocks:
            badge += '<span class="error">Blocking regression</span>'
        role = "Current" if change.current is not None else "Baseline"
        reported = f'<p class="evidence-role">{role} {_state(assertion.verdict)}</p>'
        if change.current is None:
            other = (
                '<p class="notice">The current schema check no longer found this problem.</p>'
                if finding.kind == "resolved_failure"
                else '<p class="notice">This check is missing from the current report.</p>'
            )
        elif change.baseline is None:
            other = (
                '<p class="muted notice">The baseline schema check did not find this problem.</p>'
                if finding.baseline and finding.baseline.verdict == "PASS"
                else '<p class="muted notice">This check is missing from the baseline.</p>'
            )
        else:
            other = (
                f'<details class="baseline-evidence"><summary>Baseline evidence '
                f"{_state(change.baseline.assertion.verdict)}</summary>"
                f'<p class="baseline-field">Field {_field(change.baseline.assertion.field)}</p>'
                f"{_assertion(change.baseline)}</details>"
            )
        if finding.exception is not None:
            entry = finding.exception
            exception = (
                f'<div class="notice"><p><b>Exception {entry.status}</b> '
                f"· Expiry <time>{entry.expires_on}</time> UTC</p><p>{_text(entry.reason)}</p></div>"
            )
    default = " data-default" if initial else ""
    return f"""
<article class="detail" id="{target}" tabindex="-1"{default}>
  <a class="back-link" href="#{view}-row-{index}" data-back>Back to {"changes" if change else "assertions"}</a>
  <div class="detail-header">
    <div class="detail-state">{badge}</div>
    <h3 tabindex="-1">{_operation(case.operation)}</h3>
    <div class="detail-field">{_field(assertion.field)}</div>
  </div>
  {reported}{_assertion(evidence)}{other}{exception}
</article>"""


def _register(view: View, rows: str, details: str, total: int, empty: str) -> str:
    title = "Assertion register" if view == "results" else "Changes"
    noun = "assertions" if view == "results" else "changes"
    if not total:
        return f'<section class="empty"><h3>{title}</h3><p>{empty}</p></section>'
    last = (
        '<th scope="col">Baseline → current</th><th scope="col">Change</th>'
        if view == "comparison"
        else '<th scope="col">Verdict</th>'
    )
    return f"""
<div class="workspace" data-workspace>
  <section class="register">
    <div class="register-header">
      <h3 id="{view}-register">{title}</h3>
      <p class="tally" role="status" data-tally>{total} of {total} {noun}</p>
    </div>
    <div class="table-frame" tabindex="0" role="region" aria-labelledby="{view}-register">
      <table aria-labelledby="{view}-register">
        <thead><tr><th scope="col">Operation / case</th><th scope="col">Field</th>{last}</tr></thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
    <p class="empty" data-no-match hidden>No matches. Clear filters to see all {noun}.</p>
    <div class="pagination" data-page-controls hidden>
      <button type="button" data-page-step="-1">Previous page</button>
      <button type="button" data-page-step="1">Next page</button>
    </div>
  </section>
  <div class="detail-stack">{details}</div>
</div>"""


def _results(model: Dashboard) -> str:
    report = model.current
    rows = []
    details = []
    priority = ("FAIL", "ERROR", "INCONCLUSIVE", "WARN", "PASS", "SKIPPED")
    ordered = sorted(
        model.results, key=lambda evidence: priority.index(evidence.assertion.verdict)
    )
    for index, evidence in enumerate(ordered):
        rows.append(_row("results", index, evidence))
        details.append(_detail("results", index, evidence, initial=index == 0))
    total = len(rows)
    empty = (
        "No assertions were recorded." if report.cases else "No cases in this report."
    )
    filters = (
        _filters(
            "results",
            ((v, v) for v in VERDICTS),
            (case.source for case in report.cases),
        )
        if total
        else ""
    )
    register = _register("results", "".join(rows), "".join(details), total, empty)
    count_summary = _counts((v, report.counts[v]) for v in VERDICTS)
    return f"""
<section class="view" id="results" data-view>
  <div class="overview">
    <div class="view-heading"><h2 tabindex="-1">Current results</h2><p>{len(report.cases)} cases · {total} assertions</p></div>
    {_run_status(report)}
    {count_summary}
    {_causes(report)}
    {filters}
  </div>
  {register}
</section>"""


def _comparison(model: Comparison, current: SavedReport) -> str:
    result = model.diff
    rows = []
    details = []
    for index, change in enumerate(model.changes):
        evidence = change.primary
        rows.append(_row("comparison", index, evidence, change))
        details.append(
            _detail("comparison", index, evidence, initial=index == 0, change=change)
        )
    total = len(rows)
    labels = tuple(
        (kind, kind.replace("_", " ").capitalize()) for kind in result.counts
    )
    count_summary = _counts((label, result.counts[kind]) for kind, label in labels)
    filters = (
        _filters(
            "comparison",
            labels,
            (change.primary.case.source for change in model.changes),
        )
        if total
        else ""
    )
    register = _register(
        "comparison",
        "".join(rows),
        "".join(details),
        total,
        "No changes classified by diff.",
    )
    comparisons = (
        "No checks have executed verdicts in both reports."
        if result.compared_checks == 0
        else f"Baseline {result.baseline_checks} checks · Current {result.current_checks} checks"
    )
    return f"""
<section class="view" id="comparison" data-view>
  <div class="overview">
    <div class="view-heading">
      <h2 tabindex="-1">Comparison</h2><p><b>{result.compared_checks}</b> checks compared</p>
    </div>
    <div class="run-status comparison-status">
      <p class="flags">
        <span class="{"error" if result.blocking_regressions else "muted"}">Blocking regressions <b>{"Yes" if result.blocking_regressions else "No"}</b></span>
        <span class="{"warning" if result.incomplete_verification else "muted"}">Incomplete verification <b>{"Yes" if result.incomplete_verification else "No"}</b></span>
      </p>
      <p>{comparisons}</p>
    </div>
    <details class="comparison-breakdown" open>
      <summary>Change counts, requests and coverage</summary>
      {count_summary}
      <details class="run-coverage">
        <summary>Requests and operation coverage</summary>
        <div><h3>Baseline</h3>{_run_status(model.baseline)}</div>
        <div><h3>Current</h3>{_run_status(current)}</div>
      </details>
    </details>
    {filters}
  </div>
  {register}
</section>"""


def render_dashboard(model: Dashboard) -> str:
    answer = summarize(model)
    style = _ASSETS.joinpath("tokens.css").read_text(encoding="utf-8")
    style += _ASSETS.joinpath("dashboard.css").read_text(encoding="utf-8")
    script = _ASSETS.joinpath("dashboard.js").read_text(encoding="utf-8")
    digest = b64encode(sha256(script.encode("utf-8")).digest()).decode("ascii")
    baseline = ""
    comparison = ""
    compare_link = ""
    initial = "results"
    if model.comparison is not None:
        baseline = f"<div><dt>Baseline</dt><dd><bdi>{_text(model.comparison.baseline_name)}</bdi></dd></div>"
        comparison = _comparison(model.comparison, model.current)
        compare_link = '<a href="#comparison" data-view-link>Comparison</a>'
        initial = "comparison"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'">
<title>Evidence review | EndNext</title>
<style>{style}</style>
</head>
<body>
<header class="masthead">
  <div class="masthead-inner">
    <div class="brand">{_brand()}</div>
    <dl class="run-names">
      <div><dt>Current</dt><dd><bdi>{_text(model.current_name)}</bdi></dd></div>{baseline}
    </dl>
  </div>
</header>
<main class="page" data-initial-view="{initial}">
  <div class="workspace-bar">
    <h1>Evidence review</h1>
    <nav aria-label="Evidence views">
      <a href="#results" data-view-link>Results</a>{compare_link}
    </nav>
  </div>
  <section class="answer" aria-label="Verification summary">
    <h2>{_text(answer.title)}</h2>
    <p>{_text(answer.context)}</p><p>{_text(answer.scope)} {_text(answer.limits)}</p>
    <p>{_text(answer.next_step)}</p>
  </section>
  {comparison}
  {_results(model)}
</main>
<script>{script}</script>
</body>
</html>
"""
