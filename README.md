# Erivo

Self-hosted error tracking for applications that use Sentry SDKs. Group exceptions into issues, inspect the failing line and follow a request through traces and logs. You control where the data lives and how long to keep it.

[Website](https://yaroslavlky.github.io/erivo/) · [Documentation](https://yaroslavlky.github.io/erivo/docs/) · [Документация на русском](https://yaroslavlky.github.io/erivo/ru/docs/) · [Migration from Sentry](https://yaroslavlky.github.io/erivo/docs/migration/) · [License](LICENSE)

[![Erivo issue list with example errors, priorities, affected users and hourly activity](landing/public/assets/screens/queue.webp)](https://yaroslavlky.github.io/erivo/docs/features/)

## Run Erivo locally

With Docker running, start **Lite** on your own machine.

```sh
docker run -d --name erivo \
  --restart unless-stopped \
  -p 127.0.0.1:8000:8000 \
  -v erivo-data:/data \
  ghcr.io/yaroslavlky/erivo:latest
```

1. Open [localhost:8000](http://localhost:8000) and create the first administrator account. Keep the port private during setup.
2. Create an organization, then create a project under **Projects**.
3. Choose **Connect SDK** and copy your project DSN.

Already created the container? Run `docker start erivo`. To build from this checkout instead, run `docker compose -f compose.lite.yaml up -d --build`.

## Send your first error

Run this example on the same machine in a Python virtual environment. Replace the entire example DSN with the one from your project.

```sh
python -m pip install sentry-sdk
export SENTRY_DSN='http://PUBLIC_KEY@localhost:8000/1'
python - <<'PY'
import os
import sentry_sdk

sentry_sdk.init(dsn=os.environ["SENTRY_DSN"], environment="test", release="shop@1")
try:
    raise ValueError("Order total is missing")
except ValueError:
    sentry_sdk.capture_exception()
sentry_sdk.flush(timeout=5)
PY
```

Open **Issues** and search for `Order total`. Open the matching row to inspect the stack. Run the example again and refresh the list. The event count should increase on the same issue.

[Connect another SDK](https://yaroslavlky.github.io/erivo/docs/platforms/) · [Troubleshoot missing events](https://yaroslavlky.github.io/erivo/docs/troubleshooting/) · [SDK compatibility checks](examples/README.md)

## Choose a deployment

| | Lite | Pro |
| --- | --- | --- |
| Best for | Local development and small installations | Shared services and independent worker scaling |
| Storage | SQLite and files in one volume | PostgreSQL, local or S3-compatible file storage |
| Ingestion | In-memory buffer, pending events can be lost on restart | Valkey Streams with worker retries and delivery receipts |
| Setup | [One container](https://yaroslavlky.github.io/erivo/docs/installation/) | [Deploy behind HTTPS](https://yaroslavlky.github.io/erivo/docs/production/) |

Both profiles use the same image. For Lite, stop the container and back up the entire volume, including the hidden encryption key. For Pro, back up the database, files and secrets together. Pin a tested image version or digest before upgrading a shared instance.

## Investigate and respond

- **[Suggest a fix](docs/autofix/README.md).** Opt into a read-only GitHub snapshot and a model to get a downloadable patch in Analysis. Kubernetes is optional for isolated tests or Hermes. Draft PRs require separate write access.
- **Triage.** Compare affected users, assign owners and resolve issues in a release. Inspect [the stack trace](landing/public/assets/screens/stack.webp) and compare individual events. Counts can exceed the number of stored payloads because of sampling.
- **Trace a request.** Follow [spans across projects](landing/public/assets/screens/trace.webp), filter logs by trace ID and inspect related replays or profiles when available.
- **Monitor services.** Track errors, latency and SDK metrics on dashboards. Set up uptime checks, scheduled jobs and alert rules for your team.
- **Integrate.** Use the [management API](https://yaroslavlky.github.io/erivo/docs/api/) or open `/docs` on your instance for its OpenAPI reference. The separate [MCP server](docs/architecture.md#mcp) supports scoped access. Writes require explicit opt-in and matching token scopes.

Erivo supports a subset of Sentry protocols. Test your SDK version, source maps, alerts and release tooling in staging before switching a production DSN. The [migration tool](https://yaroslavlky.github.io/erivo/docs/migration/) can copy selected metadata. It does not replay historical events.

## Develop locally

Use Python 3.13, [uv](https://docs.astral.sh/uv/) and Node.js 24. From the repository root, build the SPA and start the API.

```sh
uv sync --locked
npm ci --prefix frontend
npm run build --prefix frontend
uv run python -m erivo run
```

For frontend development, run `npm run dev --prefix frontend` in another terminal. The development server proxies API calls to port 8000.

```sh
make check
make test
make integration  # requires Docker
```

[Architecture](docs/architecture.md) · [Storage and recovery](docs/operations.md) · [SSO and provisioning](docs/sso.md) · [Benchmarks](https://yaroslavlky.github.io/erivo/docs/benchmarks/) · [Website and docs development](landing/README.md)

Erivo is licensed under the [Apache License 2.0](LICENSE).
