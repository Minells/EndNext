# Verify dependency recovery

## Reproduce a dependency retry

The [resilience scenario](../examples/resilience-retry.toml) scripts HTTP 503, 429, then 200 for `GET /dependency`. It expects the client to reach HTTP 200 in exactly three attempts and within 250 ms of simulated latency.

sh
endnext resilience examples/resilience-retry.toml --client retry --format json > baseline.json
endnext resilience examples/resilience-retry.toml --client single --format json > current.json
endnext report current.json
endnext diff baseline.json current.json


The `retry` client reaches HTTP 200 in three attempts and 200 simulated milliseconds. The `single` client stops on HTTP 503. Its final status and attempt count fail, and its recovery time is skipped. Both the `single` run and the comparison exit with code `1`. A simulation error or a run with no observed dependency attempts exits with code `2`.

Set `outcome` in each `[[steps]]` table to an HTTP status from 200 to 599, `"timeout"`, or `"disconnect"`. An optional `delay_ms` adds to the simulated clock. A scenario uses at most 20 steps, with up to 5000 ms per step and 60000 ms total. The demo's `retry` client allows up to three attempts and retries HTTP 429, HTTP 503, and both simulated transport errors. The ordered steps and input digest make a run replayable. The JSON report includes the outcome and accumulated simulated latency for each attempt.

For a sequential Python client under test, load `endnext.resilience.Scenario` and pass a callable to `endnext.resilience.run_scenario`. The callable receives an in-process HTTPX client for `GET /dependency` and returns a final HTTP status or `None`. The adapter opens no sockets. The timing assertion measures scripted dependency latency. [HTTPX mock transports](https://www.python-httpx.org/advanced/transports/#mock-transports)

### Generate and replay a seeded scenario

In a [scenario template](../examples/resilience-template.toml), a step can list two to twenty `alternatives`. Each alternative is a step with `outcome` and an optional `delay_ms`. Fixed steps use their existing syntax. Generate the concrete file offline, then use that file when comparing two runs.

sh
replay_dir=$(mktemp -d)
endnext resilience-generate examples/resilience-template.toml --seed 42 > "$replay_dir/scenario.toml"
endnext resilience "$replay_dir/scenario.toml" --client retry --format json > baseline.json
endnext resilience "$replay_dir/scenario.toml" --client single --format json > current.json
endnext diff baseline.json current.json


Seed `42` selects HTTP 503, 429, and 200 for this template. Seed `7` selects a disconnect, HTTP 503, and HTTP 200. The same template bytes and seed produce the same concrete file byte for byte. `generation` records the seed, algorithm, and template digest, and `scenario_digest` identifies the concrete file in the evidence. Keep that file or regenerate it from the recorded template and seed when reproducing a finding.

`resilience-proxy` and `resilience-check` also accept the concrete file. Use a fixed `outcome = "forward"` in the template when a step should contact the authorized loopback dependency. Pass `--scenario` to the live demo to use the generated file. The proxy `ready` event and resilience JSON reports carry the same generation metadata.

### Exercise a local dependency over HTTP/1.1

Start a synthetic dependency on loopback in one terminal.

sh
demo_dir=$(mktemp -d)
printf 'healthy dependency\n' > "$demo_dir/dependency"
python -m http.server 8767 --bind 127.0.0.1 --directory "$demo_dir"


In a second terminal, start the proxy with the [forwarding scenario](../examples/resilience-proxy.toml).

sh
endnext resilience-proxy examples/resilience-proxy.toml \
  --upstream http://127.0.0.1:8767 --authorized


The `ready` event shows the listener origin. In a third terminal, run the following command three times.

sh
curl -i http://127.0.0.1:8766/dependency


The client receives HTTP 503, HTTP 429, then the upstream HTTP 200 with `healthy dependency`. The proxy emits a JSON Lines event per step, recording the chosen response status and elapsed time since listener startup. Its final event shows three attempts and one upstream request. The proxy exits automatically at the end of the sequence. A replay cut short by an upstream error, a deadline, or Ctrl-C exits with code `2`.

The proxy accepts only HTTP/1.1 `GET /dependency` on `127.0.0.1`. The upstream must be a literal loopback origin with an explicit port. Port `0` chooses a free listener port. The proxy uses the scenario's ordered steps. A `forward` step fetches the fixed route from the upstream. Each `delay_ms` is applied in real time. A `disconnect` step closes the connection, and a `timeout` step holds it open for a positive `delay_ms` before closing. Set the test client's read timeout below that delay to observe a timeout.

One connection is handled at a time. The replay has a 60-second deadline and uses the scan transport's bounded upstream requests and response reads. Each upstream request is constructed by EndNext. Forwarded replies carry only the status, media type, and bounded body, including for redirect responses. Every record in the JSON Lines trace carries the proxy run ID.

### Compare real client recovery

With the synthetic dependency running on port 8767, capture separate HTTP/1.1 runs for the two demo clients. Each run uses its own listener and the same scenario file.

sh
python examples/resilience_live_demo.py retry live-retry
python examples/resilience_live_demo.py single live-single
endnext resilience-check examples/resilience-proxy.toml live-retry/proxy.jsonl live-retry/client.json --format json > baseline.json
endnext resilience-check examples/resilience-proxy.toml live-single/proxy.jsonl live-single/client.json --format json > current.json
endnext report current.json
endnext diff baseline.json current.json


The retrying client reaches HTTP 200 in three attempts against a two-second recovery budget. The single-attempt client stops at HTTP 503. Its report has two failures and a skipped recovery-time check. The second `resilience-check` and `diff` exit with code `1`.

To use your own client, start `resilience-proxy` with `--observation client.json`. After the client finishes, atomically publish a JSON object with `run_id` from the `ready` event, `status` as the client's final HTTP status or `null`, and `elapsed_ms` as the client's total elapsed time in milliseconds. The proxy waits for the matching observation within the run deadline. It can finish early when the client stops before the sequence ends. A request beyond the scripted sequence before the observation is recorded ends the run with an execution error.

`resilience-check` loads both files offline. It verifies the run ID and the digests of the scenario and client measurement. It counts dependency attempts from the trace and uses the client measurement for final status and recovery time. An unconfirmed client completion, an interrupted run, or a run without observed attempts yields `INCONCLUSIVE`. A reported proxy execution error yields `ERROR`. Both exit with code `2`. Assessment requires a versioned proxy trace with run IDs.

### Link scan findings to a proxy run

Start the synthetic upstream on port 8767 as above. Start the proxy in a second terminal from the checkout, using a fresh directory for this run. Use the same paths when collecting evidence.

sh
run_dir=$(mktemp -d)
printf '%s\n' "$run_dir"
endnext resilience-proxy examples/resilience-proxy.toml \
  --upstream http://127.0.0.1:8767 --authorized \
  --observation "$run_dir/client.json" > "$run_dir/proxy.jsonl"


In another terminal, run `python ../examples/resilience_api_demo.py`. The API listens on port 8768 and uses the proxy for its dependency. Once it is ready, run the following commands from the checkout and substitute the directory printed by the proxy terminal.

sh
run_dir=/path/printed/by/proxy/terminal
endnext scan examples/items.openapi.json examples/resilience-scan.toml \
  --proxy-trace "$run_dir/proxy.jsonl" --proxy-observation "$run_dir/client.json" \
  --format json > "$run_dir/scan.json"
endnext resilience-check examples/resilience-proxy.toml "$run_dir/proxy.jsonl" \
  "$run_dir/client.json" --format json > "$run_dir/resilience.json"
endnext correlate "$run_dir/scan.json" "$run_dir/resilience.json"


Wait for the proxy to finish before running `resilience-check`. In this demo, the API returns HTTP 503 after one dependency attempt. Both check commands return `1` and write evidence. `correlate` joins the scan's status findings with the resilience assertions and displays the same scan fingerprints used by `diff`.

The two scan options require exactly one eligible live request. The scan measures the HTTP acquisition and publishes the observation atomically for the proxy to read. The offline join verifies the shared run ID, scenario digest, and measurement digest. It exits with `0` for a successful join and `2` when the files are missing, incompatible, or describe an incomplete resilience assessment.

