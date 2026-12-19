# Review EndNext evidence in CI

## Run the same suite against the base and candidate revisions

Copy [the workflow](../examples/ci/github-pr.yml) to
`.github/workflows/endnext-pr.yml` and [the driver](../examples/ci/compare-fixtures.sh)
to `.github/endnext/compare-fixtures.sh` in the consuming repository.
Put a contract, a TOML suite and two saved responses under
`endnext-evidence/`. The demo starts with
[`items.openapi.json`](../examples/items.openapi.json) as `contract.json`,
[`items-suite.toml`](../examples/items-suite.toml) as `suite.toml`,
and [`item-pass.json`](../examples/item-pass.json) as both
`primary.json` and `secondary.json`.

Merge these inputs and the driver to the base branch before running the first
comparison. In a synthetic PR, change `quantity` to a string in `primary.json`
and remove `secondary.json`. The job summary identifies the base SHA, the
schema regression, and the missing fixture. It publishes the reports and the
diff even when the comparison blocks the PR.

The pull request job has read-only contents permission. It reads candidate
files as Git blobs and uses the plan and driver from the exact base SHA.
Candidate scripts and test code are excluded from execution. The sample
engine pin is a trusted EndNext revision that supports offline suites and
diff. Update it explicitly when adopting a newer build.

If the base has no usable suite, the comparison reports a missing baseline.
Restore the suite and stable case names on the base, then rerun the PR.
A workflow that downloads retained evidence can recover an expired artifact
by rerunning its exact base revision with the same suite. Record the base
SHA and artifact identity when using that path. Evidence from a candidate
revision remains candidate evidence until it becomes the reviewed base.

For integration jobs that already produce two saved reports, keep passing
them to the [composite Action](../action.yml). Both contracts can be supplied
to add the separate operation inventory to the summary and artifact.

## Publish JUnit results

```sh
endnext report current.json --format junit > endnext-junit.xml
```

Each JUnit test case represents one saved assertion. Its identity uses the
same method, template, case, source, rule, field and constraint fingerprint
as the corresponding evidence. Failures become `failure`, execution errors
become `error` and skipped or inconclusive checks become `skipped` with
their original verdict and reason. A warning retains its verdict and reason
in the test case's `system-out`. XML 1.0 control characters are filtered.
The [GitLab example](../examples/ci/gitlab-evidence.yml) publishes the XML
even when the independent `diff` gate sees a regression or incomplete run.
Supply `baseline.json` from the exact trusted base in that job.

## Add source lines to SARIF

```sh
endnext report current.json --format sarif --source-map source-map.json \
  --repo-root . > endnext.sarif
```

Use a v1 source map with the repository-relative OpenAPI file and its
full report `contract_digest`. For example, JSON and YAML contracts use
the same map shape. The digest hashes the original file bytes.

```json
{"schema_version":"1","path":"api/openapi.json","contract_digest":"sha256:f06a1ac4e7c87ee58f2153db34b5dd4e8915e8ad1763d421007e1da9ff15a1cb"}
```

```json
{"schema_version":"1","path":"api/openapi.yaml","contract_digest":"sha256:<replace with the YAML report digest>"}
```

The exporter verifies the digest against both the report and the file under
the repository root. It locates the direct method key of the declared
operation in JSON or YAML. For missing, indirect, ambiguous, or changed
sources, it keeps the finding and records the reason in
`properties.sourceLocation`. Historical locations require their own source
revision and remain logical in a current-revision export. Fingerprints and
exception suppressions are identical to the export without a map.
