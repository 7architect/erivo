# Compatibility checks

From the checkout root run the following with Node 24, Python 3.13 and uv installed.

```sh
uv sync --locked
npm ci --prefix examples
(cd examples && npx playwright install chromium)
uv run python scripts/sdk_check.py
```

The smoke starts a fresh Erivo Lite server and project on loopback, sends SDK data through
HTTP and the worker, and verifies management API responses. The examples do not use a Sentry
account. Set `CHROMIUM_PATH` to an already installed Chromium if needed.

| Scenario | Producer | Checked through the API |
| --- | --- | --- |
| Browser and React errors; session replay | `@sentry/browser` and `@sentry/react` 11.27.0 in Chromium; `@sentry/cli` 3.8.4 for source maps | Error stack, original React TSX line, replay metadata and a playable rrweb snapshot |
| Express error, logs, cron and classic transaction | `@sentry/node` 11.27.0 | Error, typed log attributes and trace linkage, completed check-in, parent/child spans |
| FastAPI error, attachment, spans, logs, metrics, sessions, cron and CPU profile | `sentry-sdk` 3.0.1 | Binary attachment download, streamed trace, typed logs, counter/gauge/distribution, individual and aggregate release health, completed check-in, v2 profile samples resolving to a real Python frame |
| Breakpad | Synthetic x86_64 symbols and native envelope | Matching function, source file and line after HTTP upload and worker symbolication |
| Legacy store, CSP security report, user feedback and classic profile | Synthetic fixtures, not SDK captures | Error, CSP issue with private URL omitted, legacy `user_report` linked to the issue, v1 samples linked to a transaction |

Run `uv run --locked python -m pytest -q -rs tests/test_native.py` to check compiled symbols.
The ELF test uses GCC and nm. The Windows tests use Clang and lld-link on the host to build
an x86_64 PE executable and its PDB from a small C function. Mozilla's `dump_syms` generates
the corresponding Breakpad file. Put these tools on `PATH` to run all cases. Missing optional
tools are reported as skips. The tests compare the PE export with the source file and line
resolved from each symbol file. They never run the Windows executable.

For the Docker-free pytest matrix, run `uv run python -m pytest -q tests/test_sdk_matrix.py`.
It captures real Python SDK envelopes with an in-memory transport, sends them through the Erivo
ASGI HTTP interface (gzip and plain), processes the resulting deliveries with the same worker as
the smoke, and reads the management API. The test checks HTTP retries and commit-before-ACK
redelivery, including a sampled-out error. A second test uses synthetic legacy payloads and
compressed rrweb / continuous chunk fixtures, including chunk retransmission without a stable
envelope ID. It does not launch a browser or external services.

This is coverage of the listed scenarios, not a claim of support for every SDK version, native
profile format, or standalone feedback. `tests/test_sdk_feedback.py` separately replays a browser
SDK capture for `feedback` linked via `associated_event_id`. To refresh the capture, run
`node tests/fixtures/sdk_feedback.mjs > tests/fixtures/envelopes/browser-feedback.json` from
the repository root with the example dependencies and Playwright Chromium installed.

## Go and Java error smoke

The weekly Extended compatibility workflow and its manual trigger run both examples. This separate check uses `sentry-go` 0.50.1 and Sentry Java 8.69.0. It runs the examples against
a fresh loopback Erivo Lite instance and verifies the stored exception, stack trace, environment,
and SDK metadata by event ID. No Node or browser setup is needed. With the Python environment
ready, use Go 1.26.12 or newer and a JDK (17 or newer) on `PATH`:

```sh
(cd examples/go && GOWORK=off GOTOOLCHAIN=local go mod download)
jar=/tmp/sentry-8.69.0.jar
curl -fsSL https://repo.maven.apache.org/maven2/io/sentry/sentry/8.69.0/sentry-8.69.0.jar -o "$jar"
.venv/bin/python scripts/sdk_languages.py --java-jar "$jar"
```

The runner checks the JAR's pinned SHA-256 before starting and uses cached Go modules. To run
only one example, pass `go` (no JAR or JDK needed) or `java --java-jar "$jar"` (no Go needed).

## Migration

Run `uv run python -m scripts.migrate_from_sentry --help` and read the [guide](../landing/content/en/migration.md). Start with an isolated target and a dry run. Imported resources are additive. No automatic rollback or full historical import is provided.
