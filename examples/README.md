# Compatibility checks

From the checkout root run the following with Node 24, Python 3.13 and uv installed.

```sh
uv sync --locked
npm ci --prefix examples
(cd examples && npx playwright install chromium)
uv run python scripts/sdk_check.py
```

The check runs a temporary Lite server and project, bundles a React error, uploads source maps via sentry-cli and verifies the original TSX line on a real Chromium event. It also checks event retrieval for the browser, Express and FastAPI examples. Set CHROMIUM_PATH to use a system Chromium. Go and Java are additional examples outside this test.

## Migration

Run `uv run python -m scripts.migrate_from_sentry --help` and read the [guide](../landing/content/en/migration.md). Start with an isolated target and a dry run. Imported resources are additive. No automatic rollback or full historical import is provided.
