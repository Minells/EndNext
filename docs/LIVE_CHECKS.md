# Live checks against a local service

`endnext scan` sends the cases of a TOML plan to a service you are authorized to test and checks each response against the contract. This guide covers targets, credential profiles, write cases, values chained between cases, saved fixtures, and the transport limits. For a first run, start from the [README](../README.md#local-http-checks).

## Scope and targets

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

## Write cases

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

## Credential profiles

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

The [demo suite](../examples/authorization-plan.toml) already defines the loopback target, request budget, and profiles. Start the synthetic service in one terminal from the repository root with the virtual environment active.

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

The `security.authenticated_access` rule treats a 2xx response as allowed and a 403 as denied. With `deny_statuses = [403, 404]`, a 404 is also denied. A 401, ambiguous status, or partially read response yields `INCONCLUSIVE`. An unavailable credential or excluded case yields `SKIPPED`. Malformed credentials, failed token requests, timeouts, and transport failures yield `ERROR`. A case with an `auth_profile` and any of these three verdicts makes `scan` exit with code `2`. [Security policy](../SECURITY.md)

</details>
