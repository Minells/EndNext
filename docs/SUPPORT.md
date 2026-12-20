# EndNext support

| Surface | Supported inputs and distribution |
| --- | --- |
| Offline CLI and Python API | Python 3.12 or later. Main CI checks the CLI and Python API on Linux and macOS, with a separate offline wheel job on Windows. The source distribution is tested on Linux and macOS. |
| Contracts | Local OpenAPI 3.0 and 3.1 JSON or JSON-compatible YAML up to 16 MiB and 2,000,000 nodes. Bundle references from multiple files into a single document before importing. Saved responses stay limited to 1 MiB each. [Input formats](VALIDATOR.md) |
| Saved evidence | CLI and desktop read evidence v1, v2, and v3 up to 16 MiB. A suite accepts up to 256 cases and 32 MiB of fixtures. JSON run comparisons use the separate `baseline_diff` v1 format. [Compatibility and exit codes](../README.md#compatibility) |
| macOS desktop | The local Apple Silicon candidate uses ad hoc signing. Chromium verified the extracted app and a copied v1 archive. Developer ID signing, notarization and Gatekeeper verification are pending. [Packaging](DESKTOP_PACKAGING.md) · [Candidate evidence](VERIFICA_MATURITA.md) |
| Windows desktop | The installed offline flow passed on commit `a31c9d0`, whose tree was merged in `e91829a`. The current candidate awaits the Windows runner. [Historical Windows job](https://github.com/Minells/EndNext/actions/runs/47390800013) |
| Browser checks | Chromium 159 passed on macOS and WebKit 27.2 passed the critical desktop and offline dashboard flows on Ubuntu 24.04. [Candidate evidence](VERIFICA_MATURITA.md) |
| Live acquisition | EndNext limits live verification to selected cases on explicitly authorized literal loopback origins. GET runs by default; POST, PUT, PATCH and DELETE run only when the plan and the command allow writes. Saved responses support every operation. [Local HTTP checks](../README.md#local-http-checks) |

For a result that must open on another computer, export standalone HTML.
The [candidate verification record](RELEASE_CANDIDATE.md) contains the
historical framework corpus and the [maturity verification](VERIFICA_MATURITA.md)
records the checks of the current development branch.
