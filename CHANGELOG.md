# Changelog

## 1.0.1

A documentation and packaging release. The CLI, reports and Python API are unchanged.

### Changed

- The GitHub Action is named **EndNext API regression gate** and declares Marketplace branding, so it can be listed on the GitHub Marketplace. Its inputs, outputs and behaviour are unchanged.
- The README is rewritten around `pip install endnext`, with a dashboard screenshot, a diagram of how EndNext works and absolute links, so the PyPI project page renders it in full.
- Reference detail moved from the README into new guides: [live checks](docs/LIVE_CHECKS.md), [suites, comparisons and CI](docs/SUITES_AND_CI.md), and [reports and the dashboard](docs/REPORTS.md).

## 1.0.0

First stable release. See [Compatibility](README.md#compatibility) for what 1.x keeps stable.

### Added

- Run POST, PUT, PATCH and DELETE cases in `scan` when the plan target sets `allow_writes = true` and the command receives `--allow-writes`. Send a JSON `request_body` that can read values from earlier responses, and chain create, read, update and delete cases.
- Authenticate with an API key header (`header`, `header_env`), a cookie (`cookie`, `cookie_env`) or the OAuth 2.0 client credentials grant (`[auth_profiles.NAME.oauth2]`), besides `bearer_env`. `--allow-credential` grants each secret to one origin and replaces `--allow-bearer`, which remains as an alias.
- Examine up to 4,096 validator errors per response and record every violated constraint before repeating one, so a problem repeated across a long list no longer hides a different problem.
- Read a path or query parameter from an earlier case's JSON response with `{ from_case = "...", pointer = "/0/uuid" }`. `scan` runs the source case first and skips dependent cases when no value is available.
- Save live responses with `scan --save-fixtures DIR`. The directory gets one fixture per contract case and a `suite.toml` for `endnext suite`. Access cases stay live-only. Every credential value sent is redacted from saved bodies.
- Group findings that share one cause in `report` and `dashboard`, with affected fields, case and operation counts, and example locations.

### Changed

- Cases run, and use the request budget, in plan file order instead of contract order, each after the cases it reads values from.
- The skip reason `http_requires_positive_get` is now `http_requires_positive_status`, and `authorization_requires_get` is replaced by `http_method_unsupported` for methods EndNext does not send.
- A missing credential grant now names the exact `--allow-credential` arguments to add.

### Also since 0.1.0rc2

- Check authenticated responses against the contract during `scan`. Give a contract case an `auth_profile` and `expected_status`.
- Set `deny_statuses = [403, 404]` in a plan when a service answers 404 for objects the caller may not see. Access cases that observe a 404 without this setting explain the option.
- Load contracts up to 16 MiB and read evidence up to 16 MiB. Suites accept up to 256 fixtures and 32 MiB in total instead of 16 files.
- Accept the empty `required` arrays that OpenAPI 3.0 generators such as drf-spectacular emit. Invalid 3.0 contracts now name the failing field and rule.
- Name the violated keyword in schema findings, for example `format uuid` or `maxLength`, without reporting response values.
- `plan` skips live cases that omit a required query parameter and suggests a fix for common skip reasons. `inspect` lists required query parameters.
- Report an empty evidence file as empty instead of as invalid JSON.
- Start offline from a sample regression, a local OpenAPI file, or an evidence report. The Projects view shows recent runs and findings to recheck.
- Run the saved-response and HTTPX quickstarts against installed Python distributions. See the [support matrix](docs/SUPPORT.md) for report versions and platform evidence.
- Reimport HAR and Postman captures into the same case and compare the updated observation with its saved baseline.
- Compare declared contract operations and recorded responses offline. Add revision-bound source positions to SARIF or export JUnit for CI.
- Browse older runs and restore a private workspace snapshot into a separate archive. See the [verification record](docs/VERIFICA_MATURITA.md) for the candidate and pilot status.

## 0.1.0rc2

### Added

- Verify an existing HTTPX response in memory or save it explicitly for an offline suite. Added a reproducible FastAPI, Litestar, and Django Ninja corpus.

- Show suite operation coverage and independent regression and incomplete verification signals in comparisons and GitHub job summaries.

- Run a TOML plan of saved responses with `endnext suite`, producing one evidence report for comparison in CI.

- Added the versioned offline Python API `endnext.api_v1` for checking multiple saved responses against one validated contract. [PR #17](https://github.com/Minells/EndNext/pull/17)
- Added a repeatable benchmark for rule verdicts, inventory size, and contract reuse. [PR #18](https://github.com/Minells/EndNext/pull/18)
- Added a migration guide and a Windows CI check for the documented offline workflows. See [Migrating EndNext](docs/MIGRATING.md).

### Changed

- Documented the CLI compatibility contract and added regression coverage for v1 and v2 reports and stable fingerprints. [PR #15](https://github.com/Minells/EndNext/pull/15)
- Shared the loopback request policy across planning and dispatch. The transport checks the scope and accepts bodyless GET requests. [PR #16](https://github.com/Minells/EndNext/pull/16)

### Fixed

- The resilience proxy emits its interrupted summary when launched with `SIGINT` ignored. [PR #16](https://github.com/Minells/EndNext/pull/16)
- Evaluate explicit fixture access expectations, validate structured JSON media types, and recognize bodyless HTTP responses.
