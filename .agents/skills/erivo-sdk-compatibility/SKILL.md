---
name: erivo-sdk-compatibility
description: Validate Erivo support for specific Sentry SDK versions, wire fixtures, sentry-cli uploads, source maps and native symbols.
---

# SDK contracts

Record SDK version, item type, transport, API observation and evidence source. Distinguish live SDK runs, recorded envelopes and synthetic fixtures. Check expectations in `examples/README.md` and `docs/specification.md`.

```bash
uv run --locked python -m pytest -q tests/test_sdk_matrix.py tests/test_sdk_batches.py tests/test_sdk_feedback.py tests/test_sdk_recordings.py tests/test_streamed_spans.py
uv run --locked python -m pytest -q tests/test_sourcemap.py tests/test_native.py
```

Use Node 24 and Chromium as in `.github/workflows/compatibility.yaml`. Check the Go and Java toolchain and JAR requirements separately.

```bash
(cd examples && npm ci && npx playwright install chromium)
uv run --locked python scripts/sdk_check.py
uv run --locked python scripts/sdk_languages.py both
```

- Verify DSN, framing, decompressed lengths, status and rate-limit headers. After HTTP 200 wait for processing and reconcile event_id, project, span and log links and redelivery through the management API. Check associated_event_id for feedback.
- Verify sentry-cli uploads restore the original React TSX line for the intended release. For native frames record the actual format, debug ID and lookup result. ELF coverage leaves PDB, PE and Breakpad unverified.
- Preserve a minimal sanitized fixture on mismatch. Trace the first divergence from envelope through DTO. After a fix rerun the original client and identify untested versions or formats.
