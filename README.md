<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Minells/EndNext/main/assets/branding/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/Minells/EndNext/main/assets/branding/logo-light.svg">
    <img src="https://raw.githubusercontent.com/Minells/EndNext/main/assets/branding/logo.svg" width="420" alt="EndNext">
  </picture>
</h1>

<p align="center"><strong>Verify API responses against their OpenAPI contract, and catch the regression before it ships.</strong></p>

<p align="center">
  <a href="https://pypi.org/project/endnext/"><img src="https://img.shields.io/pypi/v/endnext?label=PyPI&amp;labelColor=292D32&amp;color=141618&amp;style=flat-square" alt="PyPI version"></a>
  <a href="https://github.com/Minells/EndNext/actions/workflows/main-ci.yml"><img src="https://github.com/Minells/EndNext/actions/workflows/main-ci.yml/badge.svg?branch=main" alt="Main CI status"></a>
  <a href="https://pypi.org/project/endnext/"><img src="https://raw.githubusercontent.com/Minells/EndNext/main/assets/branding/badges/python.svg" alt="Python 3.12 or later"></a>
  <a href="https://github.com/Minells/EndNext/blob/main/LICENSE"><img src="https://raw.githubusercontent.com/Minells/EndNext/main/assets/branding/badges/license.svg" alt="MIT license"></a>
</p>

<p align="center">
  <a href="#quick-start"><strong>Quick start</strong></a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#local-http-checks">Live checks</a> ·
  <a href="#compare-runs-in-ci">CI</a> ·
  <a href="#documentation">Docs</a> ·
  <a href="https://github.com/Minells/EndNext/blob/main/CHANGELOG.md">Changelog</a>
</p>

<br>

EndNext checks what an API actually returned against what its OpenAPI 3.0 or 3.1
contract promises: status, media type, schema, access and cache policy. Every
check becomes JSON evidence you can read, diff and review long after the service
has shut down, so a pull request shows exactly which operation and field broke,
and whether the failure is new.

- **Offline first.** Verify saved responses and existing HTTPX tests without network access.
- **Live checks with guardrails.** Run planned cases against a local service, with named credential profiles, opt-in writes and a hard request budget.
- **Regressions, not noise.** Compare two runs and gate CI only on new failures, with expiring exceptions for known ones.
- **Evidence people can review.** Terminal, Markdown, SARIF and JUnit output, plus a standalone HTML dashboard that works offline.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Minells/EndNext/main/docs/assets/dashboard-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/Minells/EndNext/main/docs/assets/dashboard-light.png">
    <img src="https://raw.githubusercontent.com/Minells/EndNext/main/docs/assets/dashboard-light.png" width="880" alt="EndNext dashboard comparing two runs. A new failure is highlighted: /quantity contains text where the contract expects a whole number.">
  </picture>
  <br>
  <sub>The offline dashboard, generated with <code>endnext dashboard</code> from the synthetic example below.</sub>
</p>

## Quick start

Install EndNext from PyPI in a Python 3.12+ environment, then clone the repository
to get the synthetic examples used below.

```bash
python -m pip install endnext
git clone https://github.com/Minells/EndNext.git && cd EndNext
```

### Verify a saved response

```sh
endnext check examples/items.openapi.json examples/item-pass.json --format json > baseline.json
status=0
endnext check examples/items.openapi.json examples/item-fail.json --format json > current.json || status=$?
test "$status" -eq 1
endnext report current.json
```

The second response breaks the contract, so `check` exits with `1`, and `report`
renders the saved evidence. Without `--format json`, `check` prints a summary that
points straight at the field:

```text
FAIL GET /items/{id} (getItem) · response.body.schema at /quantity
The schema expects integer. The observed JSON type is string. Observation: imported fixture, HTTP 200.
  PASS response.status.documented · The operation documents the observed HTTP status.
  PASS response.media_type.documented · The observed media type is documented.
  SKIPPED response.status.expected · The owner supplied no expected HTTP status.
ERROR 0 · INCONCLUSIVE 0 · FAIL 1 · WARN 0 · PASS 2 · SKIPPED 1
```

Run `endnext diff baseline.json current.json` to see it as a new failure, and
`endnext dashboard current.json --baseline baseline.json --output review.html`
to get the review shown above as a single HTML file you can share. To check your
own data, follow the [saved response format](https://github.com/Minells/EndNext/blob/main/docs/VALIDATOR.md).

### Verify a response in an HTTPX test

```sh
python examples/httpx_quickstart.py examples/items.openapi.json
```

The example checks an already-read response and prints `PASS GET /items/{id}`.
In your own tests, pass the HTTPX response to `capture_response` and assert the
verdict. See [Python integration](#python-integration).

## How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Minells/EndNext/main/docs/assets/how-it-works-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/Minells/EndNext/main/docs/assets/how-it-works-light.svg">
    <img src="https://raw.githubusercontent.com/Minells/EndNext/main/docs/assets/how-it-works-light.svg" width="880" alt="Inputs (an OpenAPI contract, saved responses, a local service) go into EndNext, which runs inspect, plan, check, suite and scan and writes JSON evidence. The evidence feeds reports, the offline dashboard and the regression gate in CI.">
  </picture>
</p>

1. **Describe what to check.** EndNext reads the contract. A TOML plan names the cases: which operation, which saved response or live request, which identity, and what you expect.
2. **Collect evidence.** `check` and `suite` verify saved responses offline. `scan` sends the planned requests to a local service you are authorized to test.
3. **Review and gate.** `report` and `dashboard` explain the evidence. `diff` compares it with a baseline and fails CI only on what regressed.

Checks are matched across runs by operation, case name, rule and field, so the
comparison survives reordered cases and renamed fixture files.

## Commands

| Area | Command | What it does |
| --- | --- | --- |
| **Explore** | `inspect` | Lists operations, media types and declared security for a contract. |
| | `plan` | Previews cases, effective security, skipped cases and request cost entirely offline. |
| **Verify** | `check` | Validates one saved response: documented status, media type, schema, access and cache policy. |
| | `suite` | Verifies a TOML plan of saved responses against one loaded contract. |
| | `scan` | Runs planned cases against an authorized loopback service, including access checks per identity. |
| **Review** | `report` | Renders evidence as terminal text, Markdown, SARIF 2.1.0 or JUnit. |
| | `dashboard` | Builds a standalone HTML review with an optional baseline. |
| **Compare** | `diff` | Separates new, existing and resolved failures from checks that could not be verified. |
| | `contract-diff` | Inventories operations added, removed or kept between two contract revisions. |
| **Resilience** | `resilience`, `resilience-proxy`, `resilience-check`, `correlate` | Simulates dependency failures, measures client recovery and links it to scan findings. |

Add `--format json` to `inspect`, `check`, `plan`, `scan`, `diff` and the resilience
commands for structured output. Run `endnext <command> --help` for every option,
and see the [extensions](https://github.com/Minells/EndNext/blob/main/docs/EXTENSIONS.md)
for optional commands.

## Local HTTP checks

`scan` turns a plan into real requests against a service you run locally, then
checks each response like a saved one. Point it at a disposable test instance, or
forward a shared environment to a loopback port first.

```toml
request_budget = 3
deny_statuses = [403, 404]

[target]
authorized = true
origin = "http://127.0.0.1:8000"
path_prefix = "/api/"

[auth_profiles.member]
bearer_env = "API_MEMBER_TOKEN"

[[cases]]
name = "member-projects"
operation = "GET /api/projects/"
source = "http"
auth_profile = "member"
expected_status = 200

[[cases]]
name = "member-project"
operation = "GET /api/projects/{uuid}/"
source = "http"
auth_profile = "member"
expected_status = 200
path_parameters = { uuid = { from_case = "member-projects", pointer = "/0/uuid" } }
```

```bash
endnext scan contract.json plan.toml \
  --allow-credential member API_MEMBER_TOKEN http://127.0.0.1:8000
```

Live checks are built to be safe to point at real code:

| Guardrail | Behaviour |
| --- | --- |
| Scope | Literal loopback origins only, inside an explicit path prefix, with `authorized = true` in the plan. |
| Budget | Up to 20 requests per run, one per second, five seconds each, 60 seconds overall, 1 MiB per response. |
| Credentials | Bearer, header, cookie or OAuth 2.0 client credentials, read from the environment and allowed per origin with `--allow-credential`. Values are redacted from evidence and saved fixtures. |
| Writes | POST, PUT, PATCH and DELETE run only when both the plan (`allow_writes = true`) and the command (`--allow-writes`) allow them. |
| Transport | No redirects, retries, environment proxies or cookie propagation. HTTPS certificates are verified. |

Values can flow from one response into the next case, write cases can create and
clean up their own data, and `--save-fixtures DIR` turns a live run into an
offline suite for CI. Read the [live checks guide](https://github.com/Minells/EndNext/blob/main/docs/LIVE_CHECKS.md)
for credential profiles, write cases and the bundled two-identity demo.

## Compare runs in CI

Save evidence from the base revision and from the change, then compare them:

```text
$ endnext diff baseline.json current.json
3 checks compared · 1 new failure · 0 existing failure · 0 resolved failure · 0 new warning · 0 existing warning · 0 resolved warning · 0 unverified
NEW FAILURE GET /items/{id} · item-detail [imported_fixture] · response.body.schema at /quantity · PASS → FAIL
```

The repository is also a composite GitHub Action. It publishes the comparison in
the job summary, uploads `diff.json` and fails the step on blocking regressions
or incomplete verification. For a stricter supply chain, pin the release's full
commit SHA instead of the tag.

```yaml
- name: Compare EndNext evidence
  uses: Minells/EndNext@v1.0.1
  with:
    baseline: reports/baseline.json
    current: reports/current.json
    artifact-name: endnext-diff
```

Known failures can be waived until a date with a reviewed
[exception policy](https://github.com/Minells/EndNext/blob/main/docs/SUITES_AND_CI.md#set-a-temporary-finding-exception),
and `report --format sarif` produces SARIF for review tools. The
[suites and CI guide](https://github.com/Minells/EndNext/blob/main/docs/SUITES_AND_CI.md) covers suites,
exit codes, SARIF, JUnit and evidence formats, and [CI evidence](https://github.com/Minells/EndNext/blob/main/docs/CI_EVIDENCE.md)
has a complete base-SHA workflow.

## Reports and dashboard

Each assertion is recorded on its own, so a partial response still shows which
checks had enough evidence. When many findings share one cause, such as dozens of
fields that miss `format: uuid`, `report` and `dashboard` group them under that
cause with the affected fields, cases and operations.

The dashboard is a single HTML file. Search by operation, case, rule or field,
open a change to compare baseline and current verdicts, and read it offline in
your light or dark theme. See
[reports and the dashboard](https://github.com/Minells/EndNext/blob/main/docs/REPORTS.md).

## Python integration

Verify responses your tests already read, without changing how they make requests:

```python
from endnext.api_v1 import FixtureChecker
from endnext.httpx_adapter import capture_response

observation = capture_response(
    response,  # an httpx.Response from your test
    case="item-detail",
    method="GET",
    path_template="/items/{id}",
    path_parameters={"id": "sample"},
    expected_status=200,
)
result = observation.check(FixtureChecker("openapi.json"))
assert result.exit_code == 0, result.assertion
```

`FixtureChecker` loads the contract once and can verify many observations. Save
them under stable case names to compare runs with `endnext suite`. See the
[Python API](https://github.com/Minells/EndNext/blob/main/docs/PYTHON_API.md).

## Desktop app

EndNext Desktop puts the same engine behind a local interface on macOS: try the
offline example, import a contract, connect a loopback service, review runs and
compare them with a baseline. The [desktop guide](https://github.com/Minells/EndNext/blob/main/docs/DESKTOP.md)
explains how to build and use it, and the [support matrix](https://github.com/Minells/EndNext/blob/main/docs/SUPPORT.md)
lists what each platform covers.

## Compatibility

EndNext follows semantic versioning from 1.0.0. Within 1.x, these stay
compatible: command names and options, exit codes, plan TOML keys, fixture
fields, evidence reports v1 to v3, `baseline_diff` v1, skip reason codes and the
`endnext.api_v1` Python API. A 1.x release can add fields, options and reason
codes. A removal or change in meaning waits for 2.0, after a deprecation notice
in a 1.x release.

| Exit code | `check`, `suite`, `scan` | `diff` |
| --- | --- | --- |
| `0` | Completed without a failing or blocking incomplete check | Comparable evidence with no blocking failure or incomplete baseline check |
| `1` | A failing assertion | A new failure without an active exception, or a failure whose exception expired |
| `2` | Invalid input, execution error or a blocking incomplete check | Invalid input, no comparable checks or incomplete verification |

For automation, rely on commands, options, exit codes and JSON output. Terminal
and Markdown output are meant for people. A run with findings still writes
evidence, so check the exit code before using a report as a baseline.

## Documentation

| Guide | What you'll find |
| --- | --- |
| [Live checks](https://github.com/Minells/EndNext/blob/main/docs/LIVE_CHECKS.md) | Targets, credential profiles, write cases, chained values, saved fixtures and transport limits |
| [Suites, comparisons and CI](https://github.com/Minells/EndNext/blob/main/docs/SUITES_AND_CI.md) | Suites, `diff`, exceptions, SARIF, the GitHub Action, evidence formats and fingerprints |
| [Reports and dashboard](https://github.com/Minells/EndNext/blob/main/docs/REPORTS.md) | Reading evidence, partial responses, policy expectations and the HTML review |
| [CI evidence](https://github.com/Minells/EndNext/blob/main/docs/CI_EVIDENCE.md) | A base-SHA workflow with JUnit and revision-bound SARIF |
| [Validator notes](https://github.com/Minells/EndNext/blob/main/docs/VALIDATOR.md) | Saved response format, schema decisions and limitations |
| [Python API v1](https://github.com/Minells/EndNext/blob/main/docs/PYTHON_API.md) | Verifying responses from existing tests |
| [Dependency recovery](https://github.com/Minells/EndNext/blob/main/docs/RESILIENCE.md) | Simulated failures, a fault-injecting proxy and measured client recovery |
| [Extensions](https://github.com/Minells/EndNext/blob/main/docs/EXTENSIONS.md) | Optional explanations, declarative rules, offline GraphQL and gRPC, telemetry and local sharing |
| [Desktop](https://github.com/Minells/EndNext/blob/main/docs/DESKTOP.md) | The macOS app, its demo and build instructions |
| [Support matrix](https://github.com/Minells/EndNext/blob/main/docs/SUPPORT.md) | Platforms, input limits and evidence per workflow |
| [Migration guide](https://github.com/Minells/EndNext/blob/main/docs/MIGRATING.md) | Upgrading saved evidence and workflows |
| [Benchmark](https://github.com/Minells/EndNext/blob/main/docs/BENCHMARK.md) | Reproducible synthetic accuracy and performance measurements |
| [Examples](https://github.com/Minells/EndNext/tree/main/examples) | Contracts, fixtures, plans and the local demo services |
| [Releasing](https://github.com/Minells/EndNext/blob/main/docs/RELEASING.md) | Publishing to PyPI and GitHub Releases with Trusted Publishing |
| [Brand guidelines](https://github.com/Minells/EndNext/blob/main/docs/BRANDING.md) | Logos, design tokens and documentation conventions |

## Contributing

Contributions are welcome. The [contribution guide](https://github.com/Minells/EndNext/blob/main/CONTRIBUTING.md)
explains how to set up the environment and run the checks. CI runs linting,
types and tests with a 96% statement and branch coverage floor, installs the
wheel and source distribution on Linux and macOS, and verifies the wheel on
Windows. When a change affects CLI behaviour, report formats or a workflow,
update the README, guides or examples in the same pull request.

## Security

EndNext sends requests only to targets you authorize explicitly. To report a
vulnerability privately, follow the [security policy](https://github.com/Minells/EndNext/blob/main/SECURITY.md).

## License

EndNext is released under the [MIT License](https://github.com/Minells/EndNext/blob/main/LICENSE).

<br>

<p align="center">
  <a href="https://github.com/Minells/EndNext">
    <img src="https://raw.githubusercontent.com/Minells/EndNext/main/assets/branding/symbol.svg" width="32" alt="EndNext symbol">
  </a>
</p>
