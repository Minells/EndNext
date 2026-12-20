<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/branding/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/branding/logo-light.svg">
    <img src="assets/branding/logo.svg" width="460" alt="EndNext">
  </picture>
</h1>

<p align="center"><strong>Open-source API verification for OpenAPI 3.0 and 3.1.</strong></p>

<p align="center">
  Validate captured JSON responses, run scoped checks against local services,<br>
  and compare evidence across runs to catch regressions.
</p>

<p align="center">
  <a href="#quick-start"><img src="assets/branding/badges/python.svg" alt="Python 3.12 or later"></a>
  <a href="https://github.com/Minells/EndNext/actions/workflows/main-ci.yml"><img src="https://github.com/Minells/EndNext/actions/workflows/main-ci.yml/badge.svg?branch=main" alt="Main CI status"></a>
  <a href="LICENSE"><img src="assets/branding/badges/license.svg" alt="MIT license"></a>
</p>

<p align="center">
  <a href="#quick-start"><strong>Quick start</strong></a> ·
  <a href="#features">Features</a> ·
  <a href="#local-http-checks">Local HTTP checks</a> ·
  <a href="#compare-runs">Compare runs</a> ·
  <a href="#documentation">Docs</a> ·
  <a href="https://github.com/Minells/EndNext/issues">Issues</a>
</p>

> **Pre-release.** Install EndNext from this repository. The examples use synthetic data and run offline or against a bundled loopback service.

## Quick start

Install the wheel in a Python 3.12+ environment, or run `python -m pip install .`
from this checkout. Run these synthetic examples from the checkout with that
environment active.

### Verify a saved response

```sh
endnext check examples/items.openapi.json examples/item-pass.json --format json > baseline.json
status=0
endnext check examples/items.openapi.json examples/item-fail.json --format json > current.json || status=$?
test "$status" -eq 1
endnext report current.json
```

The report identifies `/quantity` as a string where the schema expects an
integer. For your own data, follow the [saved response format](docs/VALIDATOR.md).
In CI, repeat the check with the same case identity and compare against evidence
from the base revision. Run `endnext diff baseline.json current.json` to see the
new failure. [CI comparison](#run-the-comparison-in-github-actions)

### Verify a response in an HTTPX test

```sh
python examples/httpx_quickstart.py examples/items.openapi.json
```

The example checks an already-read synthetic response and prints
`PASS GET /items/{id}`. In an existing test, pass its HTTPX response to
`capture_response` and assert the resulting verdict. Run that same test in CI.
To compare later runs, save observations under stable case names and verify
them with `endnext suite`. [HTTPX test integration](docs/PYTHON_API.md#capture-an-existing-httpx-response)

### Share a result

Run `endnext dashboard current.json --baseline baseline.json --output review.html`
from the saved-response example. Share the standalone HTML to let someone
review it offline on another computer.

## Why EndNext

When an API response breaks its contract, you need to know which operation and field changed and whether the failure is new. EndNext turns a saved response into evidence you can review even after the service shuts down. For local integration testing, it can also collect responses from explicitly selected endpoints.

## Use the macOS desktop app

Open `EndNext.app` in Finder. Choose **Try an offline example** to explore a regression,
or **Open a saved result** to read an evidence report without a project.
For your own saved response, choose **Import OpenAPI file** and attach
the response from **Operations**. To verify a running service, choose
**Connect an API** and enter its loopback service, docs, or schema URL.
Review the proposed cases in **Operations** and the evidence in **Runs**.
Choose a baseline to compare a later run, or import an OpenAPI file to
work with saved responses offline.

The local build includes Python and opens the interface in your default
browser. See the [support matrix](docs/SUPPORT.md) for platform evidence and
[the desktop guide](docs/DESKTOP.md) for the two-visit demo and build instructions.

## How it works

```text
OpenAPI contract + saved response         → check → JSON evidence
OpenAPI contract + TOML suite             → suite → JSON evidence
OpenAPI contract + TOML plan              → plan  → cases and request budget
OpenAPI contract + authorized local suite → scan  → JSON evidence
TOML dependency scenario → resilience → simulated HTTP evidence

Saved evidence              → report → terminal or Markdown
Baseline + current evidence → diff   → regression summary
Saved evidence + optional baseline → dashboard → standalone HTML
```

## Features

| Command | What it does |
| --- | --- |
| `inspect` | Lists operations, response media types, and contract-level and operation-level security declarations. |
| `check` | Validates a captured response against documented status, media type, and schema. Fixtures can also carry expected status, anonymous access, and cache policy assertions. |
| `plan` | Previews selected operations, effective security, skipped cases, candidate assertions, and estimated request cost entirely offline. |
| `scan` | Runs explicitly configured cases against an authorized loopback service, including access checks with named credential profiles. Write methods run only when both the plan and the command allow them. |
| `resilience` | Replays simulated dependency outcomes and checks attempts, final status, and recovery time. |
| `resilience-generate` | Uses a seed to turn a template's alternatives into a concrete TOML scenario. |
| `resilience-proxy` | Applies a fault sequence to HTTP/1.1 requests and forwards selected steps to an authorized loopback dependency. |
| `resilience-check` | Checks a saved proxy trace and real client measurement against a resilience scenario. |
| `correlate` | Joins scan findings with a completed resilience assessment from the same measured request. |
| `report` | Renders saved v1, v2, and v3 JSON evidence as terminal output or Markdown while preserving verdicts, provenance, and counts. |
| `diff` | Compares two evidence files and identifies new failures, resolved failures, and checks that could not be verified. |
| `dashboard` | Generates a standalone HTML review of saved evidence with an optional baseline. |

Use `--format json` with `inspect`, `check`, `plan`, `scan`, `resilience`, `resilience-check`, `correlate`, or `diff` to get structured output on stdout.

### Preview a suite offline

```sh
endnext plan examples/items.openapi.json examples/items-plan.toml
```

The sample plan shows one imported fixture, one HTTP case, and one skipped case with a missing fixture. It estimates one request and lists the assertions whose prerequisites must be met during execution.

<details>
<summary>How to define a suite</summary>

Use `select` to choose operations by method and exact path template. Give each `[[cases]]` entry a unique name, an operation, and a source. For `source = "fixture"`, resolve the fixture path relative to the TOML file. For `source = "http"`, specify a GET case with an expected status or access outcome and any scalar path and query parameters. The request budget defaults to zero and accepts values from 0 to 20. The same inputs produce the same plan without network access.

</details>

## Local HTTP checks

On POSIX, `scan` executes the cases selected in a TOML suite against a loopback service you are authorized to test. GET cases run by default. POST, PUT, PATCH and DELETE cases run only as described in [Write cases](#write-cases). The target requires explicit authorization, a literal loopback IP address, a port, and a path prefix. Use `expected_status` for contract cases. For access cases, choose a named `auth_profile` and set `expected_access` to `"allow"` or `"deny"`. The profile reads its bearer token from the environment at runtime. Plans and reports identify the profile by name.

To check an authenticated response against the contract, give a contract case an `auth_profile` together with `expected_status`. EndNext sends the profile's credential and verifies the status, media type, and body schema, as it does for anonymous cases. Services that hide other users' objects answer HTTP 404 instead of 403. Set `deny_statuses = [403, 404]` at the top of the plan to count both as a denial. `plan` skips a live case that omits a required query parameter and `inspect` lists those parameters. To verify a shared test environment, forward its port to a loopback address first, for example with `kubectl port-forward`.

```toml
request_budget = 2
deny_statuses = [403, 404]
select = ["GET /api/projects/", "GET /api/customers/{uuid}/"]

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
name = "member-foreign-customer"
operation = "GET /api/customers/{uuid}/"
source = "http"
auth_profile = "member"
expected_access = "deny"
path_parameters = { uuid = "00000000-0000-4000-8000-000000000001" }
```

A parameter can also come from an earlier case's JSON response, so a detail case can use an identifier that a list case returned. Set the parameter to a table with `from_case` and a JSON `pointer`. EndNext runs the source case first and skips the dependent case when the source is skipped, fails with a non-2xx status, or lacks a scalar value at the pointer. The resolved value still has to stay inside the target's path prefix.

```toml
[[cases]]
name = "member-project"
operation = "GET /api/projects/{uuid}/"
source = "http"
auth_profile = "member"
expected_status = 200
path_parameters = { uuid = { from_case = "member-projects", pointer = "/0/uuid" } }
```

Add `--save-fixtures DIR` to `scan` to keep the response of each contract case as a fixture plus a `suite.toml` that references them. Access cases depend on the caller's identity and on `deny_statuses`, so they are checked only live and their responses are not saved. `endnext suite contract.json DIR/suite.toml` then repeats the checks offline, for example in CI. EndNext refuses to replace existing files and writes each file readable only by you. It replaces every credential value it sent, including OAuth access tokens and the secrets allowed with `--allow-credential`, wherever it appears in a saved body. Other secrets the service echoes, such as session identifiers, stay in the fixtures, so review them before you share or commit them.

### Write cases

A case for POST, PUT, PATCH or DELETE changes data, so it runs only when the plan's target sets `allow_writes = true` and `scan` receives `--allow-writes`. Without both, `plan` and `scan` skip the case with `writes_not_allowed`. Run write cases against a disposable test instance. Contract cases still need a 2xx `expected_status`, and access cases may use any of these methods, for example to check that a user cannot delete another user's object.

Give POST, PUT and PATCH cases a JSON body with `request_body`. A table that contains `from_case` is a value read from an earlier response, also inside the body. Cases run in plan file order, and each case runs after the cases it reads from. If a case fails, later cases that read from it are skipped, so a failed run can leave the objects it created behind.

```toml
[target]
authorized = true
origin = "http://127.0.0.1:8000"
path_prefix = "/api/"
allow_writes = true

[[cases]]
name = "create-project"
operation = "POST /api/projects/"
source = "http"
auth_profile = "member"
expected_status = 201
request_body = { name = "EndNext check", customer = { from_case = "member-customers", pointer = "/0/url" } }

[[cases]]
name = "delete-project"
operation = "DELETE /api/projects/{uuid}/"
source = "http"
auth_profile = "member"
expected_status = 204
path_parameters = { uuid = { from_case = "create-project", pointer = "/uuid" } }
```

```sh
endnext scan contract.json plan.toml --allow-writes \
  --allow-credential member API_MEMBER_TOKEN http://127.0.0.1:8000
```

### Credential profiles

Each profile reads its secret from an environment variable at runtime. Plans and reports name only the profile.

| Profile fields | Sends |
| --- | --- |
| `bearer_env` | `Authorization: Bearer <value>` |
| `header` and `header_env` | `<header>: <value>`, for example an API key in `X-Api-Key` |
| `cookie` and `cookie_env` | `Cookie: <cookie>=<value>`, for example a session cookie |
| `[auth_profiles.NAME.oauth2]` with `token_url`, `client_id_env`, `client_secret_env` and optional `scope` | A bearer token from the OAuth 2.0 client credentials grant |

For OAuth, EndNext requests one token per profile and run, authenticating with HTTP Basic. `token_url` must use HTTPS, or HTTP on a loopback address. EndNext does not follow redirects, and it rejects a response that is not a JSON bearer token. A failed token request is an `ERROR` for the cases that use the profile.

Allow each secret before it leaves the machine with `--allow-credential PROFILE ENV ORIGIN`. For OAuth profiles, `ENV` is the client secret variable and `ORIGIN` is the origin of `token_url`. If a grant is missing, `scan` stops and prints the exact grant to add. `--allow-bearer` remains an alias.

```toml
[auth_profiles.service.oauth2]
token_url = "https://keycloak.test.example/realms/test/protocol/openid-connect/token"
client_id_env = "API_CLIENT_ID"
client_secret_env = "API_CLIENT_SECRET"
scope = "openid"
```

<details>
<summary>Run the bundled two-identity demo</summary>

The [demo suite](examples/authorization-plan.toml) already defines the loopback target, request budget, and profiles. Start the synthetic service in one terminal from the repository root with the virtual environment active.

```sh
export ENDNEXT_DEMO_ALICE_TOKEN=demo-alice-local
export ENDNEXT_DEMO_BOB_TOKEN=demo-bob-local
python examples/authorization_demo.py
```

In a second terminal, activate the same virtual environment and run the suite.

```sh
export ENDNEXT_DEMO_ALICE_TOKEN=demo-alice-local
export ENDNEXT_DEMO_BOB_TOKEN=demo-bob-local
endnext plan examples/authorization.openapi.json examples/authorization-plan.toml
endnext scan examples/authorization.openapi.json examples/authorization-plan.toml \
  --allow-bearer alice ENDNEXT_DEMO_ALICE_TOKEN http://127.0.0.1:8765 \
  --allow-bearer bob ENDNEXT_DEMO_BOB_TOKEN http://127.0.0.1:8765 --format json > current.json
endnext report current.json
```

| Case | Expected access | Observed status | Verdict |
| --- | --- | --- | --- |
| Alice reads her own document | Allow | 204 | `PASS` |
| Bob reads Alice's document | Deny | 403 | `PASS` |
| Bob reads his own document | Allow | 403 | `FAIL` |

The scan sends three requests and exits with code `1`. To generate a passing baseline, stop the demo server and restart it with `python examples/authorization_demo.py --healthy`. Run the scan again, writing to `baseline.json`. The healthy run returns HTTP 204 for Bob's own document and exits with code `0`. Run `endnext diff baseline.json current.json` to see the regression.

</details>

<details>
<summary>Read the transport limits and access verdicts</summary>

The transport allows one request per second, up to 20 attempts, with a five-second limit per request, a 60-second acquisition deadline, and up to 1 MiB of retained response body per response. It disables redirects, retries, environment proxies, and cookie propagation, and verifies HTTPS certificates. Reports distinguish request attempts from completed HTTP header sends.

With a target configured, `plan` checks the resolved path against the target prefix offline. Before sending, the transport verifies scope and the configured authority. It accepts bodyless GET requests and, when writes are allowed, POST, PUT and PATCH requests with a JSON body up to 64 KiB and bodyless DELETE requests. A named profile supplies its credential at dispatch time.

The `security.authenticated_access` rule treats a 2xx response as allowed and a 403 as denied. With `deny_statuses = [403, 404]`, a 404 is also denied. A 401, ambiguous status, or partially read response yields `INCONCLUSIVE`. An unavailable credential or excluded case yields `SKIPPED`. Malformed credentials, failed token requests, timeouts, and transport failures yield `ERROR`. A case with an `auth_profile` and any of these three verdicts makes `scan` exit with code `2`. [Security policy](SECURITY.md)

</details>

## Reproduce a dependency retry

Use the [dependency recovery guide](docs/RESILIENCE.md) to simulate HTTP failures,
verify a measured client, and link results to an API run.

### Generate and replay a seeded scenario

[Open the instructions](docs/RESILIENCE.md#generate-and-replay-a-seeded-scenario)

### Exercise a local dependency over HTTP/1.1

[Open the instructions](docs/RESILIENCE.md#exercise-a-local-dependency-over-http11)

### Compare real client recovery

[Open the instructions](docs/RESILIENCE.md#compare-real-client-recovery)

### Link scan findings to a proxy run

[Open the instructions](docs/RESILIENCE.md#link-scan-findings-to-a-proxy-run)

## Reports and evidence

EndNext records individual assertions so a partial response can still show which checks had enough evidence. Use the policy fixture to see a passing schema check alongside an access mismatch and a cache warning.

```sh
endnext check examples/items.openapi.json examples/item-policy-fail.json --format json > evidence.json
endnext report evidence.json --format markdown
```

The fixture check deliberately exits with code `1` and writes valid JSON evidence. Use `endnext report evidence.json` for the terminal view.

When several findings share one cause, such as many fields that do not match `format: uuid`, `report` and `dashboard` list each cause once before the individual findings. Each cause shows the number of findings, the affected field names, the number of cases and operations, and a few example locations.

<details>
<summary>Record partial responses and policy expectations</summary>

Set fixture `body_state` to `absent`, `truncated`, or `invalid` and omit `body` when the response lacks a complete JSON value. For HEAD or HTTP 204, 205, and 304, omit the body. A captured body fails the body assertion and a truncated capture leaves it inconclusive. EndNext validates documented `application/json` and media types ending in `+json`. Set `identity` to `"anonymous"` or `"authenticated"` when declaring `expected_access`. HTTP 2xx establishes access, and HTTP 403 establishes denial. HTTP 401 also establishes denial for an anonymous observation. Set `sensitive: true` when declaring `expected_cache_directive` to check the named directive in `headers.Cache-Control`.

</details>

## Review saved evidence in a browser

From the directory containing your saved reports, generate the review and open
the HTML file in your browser. The file works offline and can be downloaded
from CI like any other artifact.

```bash
endnext dashboard current.json --output "current review.html"
endnext dashboard current.json --baseline baseline.json --output "comparison review.html"
```

Search the assertion register by operation, case, rule, or field. Open an
operation to see its expectation, observed evidence, and source. In a
comparison, open a change to see the baseline and current verdicts, including
checks missing from either report. The browser uses your light or dark theme.
With JavaScript disabled, follow the links to read the results and details.

The command reads saved v1 and v2 evidence reports. Pass `--exceptions policy.toml`
with `--baseline` to apply the same exception policy as `diff`. Choose a new
output path in an existing directory. Exit `0` means the HTML was generated
even when findings are present. Exit `2` indicates an input or write error.
Use `diff` for the CI gate.

## Use a response from an existing test

Pass a response already read by an HTTPX test to `endnext.httpx_adapter`.
Supply the exact operation template and your test expectations. Verify it in
memory or explicitly save a local fixture for the suite. See the
[Python integration example](docs/PYTHON_API.md#capture-an-existing-httpx-response)
and the [offline framework corpus](docs/RELEASE_CANDIDATE.md#candidata-010rc2).

## Run a suite of saved responses

Pass an OpenAPI contract and a TOML plan to `suite`. The command loads the
contract once, uses plan case names for comparison, and operates without network
access. Multiple cases may cover the same operation.

```sh
suite_dir=$(mktemp -d)
cp examples/items-suite.toml "$suite_dir/plan.toml"
cp examples/item-pass.json "$suite_dir/primary.json"
cp examples/item-pass.json "$suite_dir/secondary.json"
endnext suite examples/items.openapi.json "$suite_dir/plan.toml" --format json > "$suite_dir/baseline.json"

cp examples/item-fail.json "$suite_dir/primary.json"
endnext suite examples/items.openapi.json "$suite_dir/plan.toml" --format json > "$suite_dir/current.json"
endnext report "$suite_dir/current.json"
endnext diff "$suite_dir/baseline.json" "$suite_dir/current.json"
```

The changed suite and comparison exit with code `1`. Remove `secondary.json`
and repeat the final three commands to see the schema regression alongside the
missing fixture. Missing or invalid fixtures leave an inconclusive assertion and
independent cases still run. A plan `expected_status` supplies the expectation
when the fixture omits it. If both provide different values, that case is
inconclusive and the report identifies `expected_status`.

In a mixed plan, `suite` records HTTP cases as skipped and sends zero requests.
Operations outside `select` are skipped. A suite with a failing assertion exits
with `1`, even when evidence is incomplete. A suite with only incomplete or
skipped results, or with incomplete fixture checks alongside successful
results, exits with `2`. A suite with at least one executed check and no
failure or incomplete fixture check exits with `0`. Review the full report
alongside the exit code.

The suite report counts all contract operations by distinct method and path
template. The plan's `select` list defines the denominator for the executed
and incomplete counts. An operation is executed when at least one check
returns `PASS`, `FAIL`, or `WARN`. A selected operation is incomplete if it
has no executed check, a selected case was skipped offline, or a check was
inconclusive or errored. A single operation can count in both groups. An
empty plan reports zero selected operations when `select` is empty.

## Compare runs

Save JSON evidence from two runs of the same suite. In this example, `diff` flags the schema mismatch at `/quantity` as a new failure.

```sh
endnext check examples/items.openapi.json examples/item-pass.json --format json > baseline.json
endnext check examples/items.openapi.json examples/item-fail.json --format json > current.json
endnext diff baseline.json current.json
```

Keep case and profile names stable across runs. Rename a case when its resource or expectation changes, and rename a profile when its identity changes. EndNext matches checks by operation, case name, observation source, rule, and authentication profile where present. The failure fingerprint includes the field location.

Existing failures and warnings remain visible in the summary. A passing assertion confirms a resolution. If a check from the baseline is missing, skipped, or inconclusive in the current run, EndNext reports it as unverified.

| Exit code | `check` / `scan` | `diff` |
| --- | --- | --- |
| `0` | Completed without a failing or blocking incomplete check | Comparable evidence with no blocking failures or incomplete baseline checks |
| `1` | A failing assertion | A new failure without an active exception, or a current failure with an expired exception |
| `2` | Invalid input, execution error, or a blocking incomplete check | Invalid input, no comparable checks, or incomplete verification |

### Compare declared operations

```sh
endnext contract-diff before.yaml after.yaml \
  --baseline-report baseline.json --current-report current.json --format json
```

`contract-diff` inventories additions, removals, and common operations by method
and exact path template. A path change appears as a removal and an addition.
A changed `operationId` is shown as metadata. Review other compatibility changes
with a dedicated tool such as [oasdiff](https://www.oasdiff.com/).

`diff` asks what changed in observed verification and remains the CI gate.
The separate `contract_comparison` v1 artifact asks which operations are
declared and which status and media types appear in the supplied evidence.
Reports are optional and their contract digests must match the corresponding
revision to attribute any observations. Missing scope, missing status and
legacy data appear as unknown. Observed status and media type are displayed
independently of incomplete body checks. Exact status and media type matches
take precedence over ranges and wildcards. `default` receives statuses without
an exact or range declaration.

In desktop **Runs**, open **Contract and observed responses** to read the
stored revisions for the selected run and baseline. In GitHub Actions, pass
both `baseline-contract` and `current-contract` to append the inventory to the
job summary and produce `contract-diff.json`.

### Compatibility

From 1.0.0, EndNext follows semantic versioning. Within 1.x, these stay
compatible: command names and options, exit codes, plan TOML keys, fixture
fields, evidence reports v1 to v3, `baseline_diff` v1, skip reason codes and
the `endnext.api_v1` Python API. A 1.x release can add fields, options and
reason codes. A removal or change in meaning waits for 2.0, after a deprecation
notice in a 1.x release.

For automation, use the documented command names, options, exit codes, and
structured output. Terminal and Markdown output are intended for people.
For commands that write JSON, a finding or an incomplete run can still produce
evidence. Check the exit code as well as the output before using it as a baseline.

`report` and `diff` read evidence reports with `schema_version` `"1"`, `"2"`, or `"3"`.
You can compare a saved v1 or v2 baseline with v3 evidence. V1 records can
carry a single assertion, and the reader derives counts from the assertions
present. V2 records carry `assertions` arrays and aggregate `counts` that must
match those arrays. V3 adds schema finding identity and truncation metadata.
The engine examines up to 4,096 validator errors and records up to 32 distinct schema findings per response. Each violated constraint gets a finding before any constraint is repeated, so a long list of items with one repeated problem cannot hide a different one. All versions
support an individual case or a `cases` array. The JSON emitted by `diff` has its own schema (`baseline_diff`, version
`"1"`). Save the original evidence files for future comparisons. The comparison
exposes `blocking_regressions` and `incomplete_verification` independently.
Both can be true when the exit code is `1`. A comparison with incomplete
selected operation coverage exits with `2` when no regression blocks.
Reports produced before operation coverage was added still compare using
their saved assertions.

Legacy findings retain their fingerprints. Individual v3 schema findings add
the constraint identity to their fingerprint. The comparison recognizes a
legacy schema finding by its location when there is a unique match.
`diff` and `correlate` use `sha256:` followed by the lowercase SHA-256 hex digest
of a compact JSON array with non-ASCII characters escaped. In order, its fields
are the uppercased HTTP method, exact path template, case name, source kind,
rule identifier, and field location. A nonempty authentication profile name is
appended when present. An absent field is JSON `null`, and the root JSON pointer
is the empty string. Operation IDs, fixture filenames, run IDs, assertion
order, verdicts, and message text are outside the fingerprint.

### Optional extensions

See the [extension examples](docs/EXTENSIONS.md) for optional explanations,
declarative rules, offline GraphQL and gRPC, telemetry linkage, and local
sharing.

### Export SARIF for review

In EndNext Desktop, choose **Runs**, open a result and select **SARIF** under
**Export evidence**. From the CLI, `endnext report current.json --format sarif`
writes a SARIF 2.1.0 report to stdout. Add `--baseline baseline.json` and, when
applicable, `--exceptions exceptions.toml` to include comparison and exception
metadata. The export returns `0` when it writes a valid report. `endnext diff`
continues to provide the comparison gate. EndNext gives each finding the same
fingerprint used by the comparison. API evidence carries the operation and
origin. Physical file and line annotations require an available source map.

In GitHub Actions, generate and upload the SARIF with the installed EndNext CLI
after collecting your report and before invoking the comparison gate.

```yaml
- name: Export EndNext SARIF
  run: endnext report current.json --format sarif --baseline baseline.json > endnext.sarif
- name: Upload EndNext SARIF artifact
  uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9
  with:
    name: endnext-sarif
    path: endnext.sarif
```

The artifact conforms to [OASIS SARIF 2.1.0](https://docs.oasis-open.org/sarif/sarif/v2.1.0/os/schemas/sarif-schema-2.1.0.json).

### Run the comparison in GitHub Actions

See [CI evidence](docs/CI_EVIDENCE.md) for a base-SHA recipe, JUnit, and revision-bound SARIF source lines.

After collecting your current report, use the EndNext composite Action on a Linux or macOS runner. Replace `ENDNEXT_COMMIT_SHA` with the full SHA of an EndNext commit containing the Action. Paths are relative to the workflow workspace, and absolute paths also work. The Action installs EndNext from its pinned revision, so the step works before a PyPI release is available.

```yaml
- name: Compare EndNext evidence
  id: endnext
  uses: Minells/EndNext@ENDNEXT_COMMIT_SHA
  with:
    baseline: reports/baseline.json
    current: reports/current.json
    artifact-name: endnext-diff
```

The Action publishes the comparison in the job summary and uploads `diff.json` before applying the gate. The summary lists the first blocking regressions and unverified checks by operation, rule, and field. Suite comparisons also list selected operations with incomplete verification. Invalid inputs produce `diagnostics.txt`. Use the `exit-code` output to distinguish a blocking finding (`1`) from incomplete verification (`2`). The `artifact-id` output identifies the upload. Both outcomes fail the step by default. When generating the reports in an earlier step, handle the `check` or `scan` exit code so the workflow can reach the comparison when valid JSON evidence is available.

### Set a temporary finding exception

Use `endnext diff baseline.json current.json --format json` to find a failure's `current.fingerprint`. Copy it to a local TOML policy and set the first UTC date on which the failure must block again. For example, an `expires_on` of `2027-01-15` is active through January 14 UTC.

```toml
[exceptions."sha256:0000000000000000000000000000000000000000000000000000000000000000"]
reason = "Track the schema correction in issue #42"
expires_on = 2027-01-15
```

Run `endnext diff baseline.json current.json --exceptions exceptions.toml`, or pass `exceptions: exceptions.toml` in the Action's `with` block. Use a reviewed policy file and keep exceptions in it until the finding is resolved. The comparison records the reason, expiry, and whether the exception is active or expired alongside the original finding. An active exception waives only the matching failure. A matching failure blocks when its exception expires, even if it is in the baseline. Incomplete checks continue to affect the result.

## Documentation

| Resource | What you’ll find |
| --- | --- |
| [Roadmap](docs/ROADMAP.md) | Milestones and acceptance criteria for the workflow from existing tests to CI |
| [Examples](examples/) | Sample contracts, fixtures, TOML suites, and the local demo service |
| [Validator notes](docs/VALIDATOR.md) | Supported inputs, schema validation decisions, and limitations |
| [Python API v1](docs/PYTHON_API.md) | Verify multiple local response fixtures against one loaded contract |
| [Offline benchmark](docs/BENCHMARK.md) | Reproduce the synthetic accuracy and contract reuse measurements |
| [Migration guide](docs/MIGRATING.md) | Upgrade saved evidence and verify supported workflows on each platform |
| [Changelog](CHANGELOG.md) | User-facing changes and pull requests |
| [Release candidate verification](docs/RELEASE_CANDIDATE.md) | Packaging checks and results from independent projects |
| [Releasing](docs/RELEASING.md) | Publish a version to PyPI and GitHub Releases with Trusted Publishing |
| [Brand guidelines](docs/BRANDING.md) | Official logos, design tokens, and documentation conventions |
| [Security policy](SECURITY.md) | Test scope and private vulnerability reporting |

## Contributing

Follow the [contribution guide](CONTRIBUTING.md) to set up the development environment and run checks. CI verifies linting, types, tests with a 96% combined statement and branch coverage floor, and installation from both wheel and source distribution on Linux and macOS with Python 3.12. A Windows job installs the wheel and verifies offline workflows. Pull requests into `main` require the **EndNext merge gate**.

When a change affects CLI behavior, report formats, or a user workflow, update the relevant README sections, examples, or guides in the same pull request and verify the commands you changed.

## License

EndNext is available under the [MIT License](LICENSE).
