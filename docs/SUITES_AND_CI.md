# Suites, comparisons and CI

A suite checks many saved responses against one contract and produces one evidence report. Comparing two reports shows what regressed, what was resolved and what could not be verified. This guide covers suites, `diff`, exceptions, SARIF, the GitHub Action and the evidence formats.

## Define a suite

Use `select` to choose operations by method and exact path template. Give each `[[cases]]` entry a unique name, an operation, and a source. For `source = "fixture"`, resolve the fixture path relative to the TOML file. For `source = "http"`, specify an expected status or access outcome and any scalar path and query parameters. The request budget defaults to zero and accepts values from 0 to 20. The same inputs produce the same plan without network access.

Preview a plan before running anything:

```sh
endnext plan examples/items.openapi.json examples/items-plan.toml
```

The sample plan shows one imported fixture, one HTTP case, and one skipped case with a missing fixture. It estimates one request and lists the assertions whose prerequisites must be met during execution.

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

## Compare declared operations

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



## Export SARIF for review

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

## Run the comparison in GitHub Actions

See [CI evidence](CI_EVIDENCE.md) for a base-SHA recipe, JUnit, and revision-bound SARIF source lines.

After collecting your current report, use the EndNext composite Action on a Linux or macOS runner. Replace `ENDNEXT_COMMIT_SHA` with the full SHA of an EndNext commit containing the Action. Paths are relative to the workflow workspace, and absolute paths also work. The Action installs EndNext from its pinned revision.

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

## Set a temporary finding exception

Use `endnext diff baseline.json current.json --format json` to find a failure's `current.fingerprint`. Copy it to a local TOML policy and set the first UTC date on which the failure must block again. For example, an `expires_on` of `2027-01-15` is active through January 14 UTC.

```toml
[exceptions."sha256:0000000000000000000000000000000000000000000000000000000000000000"]
reason = "Track the schema correction in issue #42"
expires_on = 2027-01-15
```

Run `endnext diff baseline.json current.json --exceptions exceptions.toml`, or pass `exceptions: exceptions.toml` in the Action's `with` block. Use a reviewed policy file and keep exceptions in it until the finding is resolved. The comparison records the reason, expiry, and whether the exception is active or expired alongside the original finding. An active exception waives only the matching failure. A matching failure blocks when its exception expires, even if it is in the baseline. Incomplete checks continue to affect the result.

## Evidence formats and fingerprints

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
