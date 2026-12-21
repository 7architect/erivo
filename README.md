# Erivo

[Documentation](https://yaroslavlky.github.io/erivo/docs/) · [Production guide](https://yaroslavlky.github.io/erivo/docs/production/) · [Move from Sentry](https://yaroslavlky.github.io/erivo/docs/migration/) · [Apache 2.0](LICENSE)

![Erivo is open-source, self-hosted error tracking compatible with Sentry SDKs. Triage issues, follow trace waterfalls, run Erivo Lite in one container, and query telemetry through MCP.](docs/assets/erivo-overview.webp)

Erivo is a self-hosted error tracker that accepts telemetry from existing Sentry SDKs. Point your SDK at Erivo by changing its DSN. You run the server and set your own limits. Erivo is free and open source, with no usage fees or outbound product telemetry.

## Quick start

### Lite

With Docker installed, run this on your computer. No checkout or environment file is required.

```sh
docker run -d --name erivo --restart unless-stopped -p 127.0.0.1:8000:8000 -v erivo-data:/data ghcr.io/yaroslavlky/erivo:latest
```

Open [localhost:8000](http://localhost:8000), create the administrator account, then create an organization and project. Use **Connect SDK** to check your first event. The first visitor can claim a fresh instance. Keep the port on loopback and complete setup on a trusted machine.

The named volume contains SQLite, files and the generated encryption key. Back up the entire volume while stopped, including hidden files. Resume with `docker start erivo`. Pending events in the in-memory queue can be lost on restart. [Lifecycle and upgrades](landing/content/en/installation.md).

For development from a checkout, use `docker compose -f compose.lite.yaml up -d --build`. This profile explicitly enables ordinary registration. Add `--profile demo` before `up` only on a private test machine.

### Pro

Pro uses PostgreSQL 17 and Valkey Streams. Compose runs migrations before starting `api`, `worker`, and `beat`.

```sh
cp .env.example .env
# Set SECRET_KEY, PUBLIC_URL, and POSTGRES_PASSWORD.
docker compose up -d --build
docker compose exec api python -m erivo create-admin --email admin@example.com
```

Open `http://localhost:8000/`. To run all roles in one process, use the single profile.

```sh
docker compose --profile single up -d --build all
```

For heavy analytics on PostgreSQL, you can add `pg_duckdb`.

```sh
docker compose -f compose.yaml -f compose.analytics.yaml --profile single up -d --build
```

### Versioned images

The image workflow checks the same revision before publishing to `ghcr.io/yaroslavlky/erivo`. Backend, documentation, interface, SDK and recovery checks must pass. Pushes to `main` update `latest` and `vX.Y.Z` tags publish version aliases. The same image runs Lite and Pro. Pin a compatible version or digest for repeatable deployments. Version 0.1.0 predates automatic Lite setup.

```sh
docker pull ghcr.io/yaroslavlky/erivo:0.1.0
ERIVO_IMAGE=ghcr.io/yaroslavlky/erivo:0.1.0 docker compose -f compose.lite.yaml up -d
```

`ERIVO_IMAGE` pins the image for Pro (`compose.yaml`) and Lite (`compose.lite.yaml`). Omit `--build` when running a pulled image. GHCR packages start private; make the package public in its GitHub settings if anonymous pulls are needed.

### Send a test event

Create a project and copy its DSN from the project settings or from `keys[0].dsn.public` in the API response. Replace the sample DSN below with yours.

Python:

```python
import sentry_sdk

sentry_sdk.init(dsn="http://PUBLIC_KEY@localhost:8000/1", release="app@1")
sentry_sdk.capture_message("Demo error")
sentry_sdk.flush(timeout=5)
```

JavaScript:

```js
import * as Sentry from "@sentry/browser";

Sentry.init({ dsn: "http://PUBLIC_KEY@localhost:8000/1", release: "app@1" });
Sentry.captureException(new Error("Demo error"));
```

The OpenAPI reference is at `http://localhost:8000/docs`.

## What you can do

- Triage incoming errors individually or in bulk. Set priority, assign a person or team, snooze by time or impact, and resolve in a release or commit. Inspect grouping rules, fingerprints and sample events; split merged groups when their history is attributable.
- Open **Analysis** for affected users, changes over time, similar issues, and GitHub or GitLab suspect commits. [Local investigations](docs/ai.md) work without an external model. Import a supported subset of CODEOWNERS after reviewing the proposed assignments.
- Follow a trace across accessible projects, including errors, logs, transactions and spans. Query errors, logs, transactions or metrics in **Discover**, compare time windows and save queries. Track performance issues and p95 regressions.
- Watch masked rrweb recordings, explore sampled profiles and profile chunks, compare release health and record deployments. Upload source maps and native debug files.
- Monitor scheduled jobs and uptime. Configure alert conditions, escalation and recovery, and deliver notifications through email, Slack, Telegram, webhooks, Jira Cloud, Linear or PagerDuty.
- Restrict private projects to teams, review administrative changes in the audit log and configure [OIDC, SAML and SCIM](docs/sso.md). Live updates use `/api/stream/{org}/`.

Issue search supports terms such as these, alongside project, environment, and time filters.

```text
is:unresolved level:error release:app@1.2 environment:production assigned:me has:user
browser:"Chrome 120" !tag:canary payment*
```

<details>
<summary>Interface screenshots</summary>

![Organization overview with an ingestion chart, recent issues, and latency percentiles](design/screenshots/04-overview.png)

![Dashboard editor with a live chart preview and a formula for the acceptance rate](design/screenshots/19-dashboard-edit.png)

![Issue search with tag suggestions and 24-hour activity charts](design/screenshots/55-issues-tag-values.png)

![Stack trace with Shiki syntax highlighting, the failing line, and frame variables](design/screenshots/56-stack-source.png)

</details>

[All interface screenshots](design/screenshots/README.md)

### Release uploads from CI

Create a scoped API token and point `sentry-cli` at Erivo. The SDK smoke test uses sentry-cli 3.8.4 with a real React build and verifies the recovered TSX line.

```sh
docker compose exec api python -m erivo create-token \
  --email admin@example.com --name ci \
  --scopes org:read,project:read,project:releases

export SENTRY_URL=http://localhost:8000
export SENTRY_AUTH_TOKEN=TOKEN_FROM_RESPONSE
export SENTRY_ORG=demo
export SENTRY_PROJECT=app
```

### MCP

Cursor, Claude Code, and other MCP clients can query issues, traces, logs, releases, and dashboards through the management API. The separate `python -m erivo mcp` process supports `streamable-http`, `stdio`, and `sse`. Set `MCP_ORG` and `MCP_PROJECT` to narrow access. Writes require `MCP_ENABLE_WRITES=true` and the corresponding API scopes. Issue context omits raw payloads and attachments, and excludes email, IP address, and request headers by default.

Use `get_latest_investigation` to read the last stored run without calling a model. [MCP setup](docs/architecture.md#mcp)

## How it works

```text
Sentry SDK → Starlette ingest → Valkey Streams → worker → PostgreSQL → API / SSE / MCP
```

Ingest accepts Sentry envelopes and legacy store requests, with per-key rate limits and quotas. It returns `200` after the buffer write, `429` on a rate limit, and `503` when the buffer is full. The worker scrubs and groups events before writing them. Durable receipts prevent duplicate counts on redelivery. By default, Erivo keeps 25 full payloads per issue per hour. Further events still update issue counts.

One image runs all roles. The worker handles the pipeline and alert delivery. The `beat` role handles maintenance, retention, and scheduled checks. Pro partitions events by day and can keep attachments and debug files on local disk or in S3-compatible storage. Lite uses SQLite and an in-process queue that resets on restart.

Erivo hashes passwords and API tokens, encrypts alert credentials, and can mask email and IP addresses per project. Health endpoints are available at `/health/live` and `/health/ready`. Prometheus metrics at `/metrics` require a bearer token. See the [operations guide](docs/operations.md) for dashboard setup, queue recovery, upgrade checks and backup drills.

## Benchmarks

For the latest constrained runs, read the [CPU affinity, API readback and worker recovery measurements](docs/scale.md). The following earlier measurements used one machine with 24 logical cores and 30 GB RAM, running `SERVER_ROLE=all`, PostgreSQL 17, and Valkey 8 in Docker.

| Workload | Throughput | Latency |
| --- | ---: | --- |
| Ingest, 5 clients | 866 requests/s | p50 5.1 ms, p99 16.7 ms |
| Pipeline, batch size 250 | 1,287 events/s | |
| Issues API, 20 concurrent requests | 267 requests/s | p99 168 ms |
| Issue detail API | 290 requests/s | p99 206 ms |
| Stats API | 413 requests/s | p99 101 ms |

| Profile | Ingest req/s | Issues req/s | Analytics on 300k rows | App RSS |
| --- | ---: | ---: | ---: | ---: |
| Lite | 706 | 254 | 274 ms | 200 MiB |
| Pro | 653 | 409 | 234 ms | 193 MiB |
| Pro + pg_duckdb | 679 | 412 | 141 ms | 193 MiB |

In this profile comparison, `pg_duckdb` sped up the heavy `GROUP BY` by about 1.7× and used more PostgreSQL memory. Plain PostgreSQL makes sense at smaller volumes. [Benchmark results](speed-test/README.md) · [Profile comparison](speed-test/profiles.md) · [GlitchTip comparison](speed-test/comparison/README.md)

## Compatibility and deployment

- The Sentry management API is partial. Teams, Discover and release health use Erivo contracts. `stats_v2` is incomplete. Profile chunks are supported, not all native trace formats.
- The [SDK checks](examples/README.md) run Python and JavaScript during CI and Go and Java weekly. Native tests cover ELF and synthetic Breakpad data. With Clang, LLD and Mozilla dump_syms installed, they also build and check PE, PDB and Breakpad files from the same x86_64 C program.
- Project retention affects cleanup. Optional `REPLAY_RETENTION_DAYS` and `PROFILE_RETENTION_DAYS` can shorten it for each data type. Test policy changes on a backup. Inspect orphaned attachments with `python -m erivo.domains.events.garbage` before using its deletion mode.
- The [multi-node deployment](deploy/ha/README.md) and [scale check](docs/scale.md) cover application replicas, not automatic failover of PostgreSQL or Valkey. MCP supports a configured token or a bearer token per request. OAuth and hosted multi-tenant MCP are pending.
- Before a public deployment, put Erivo behind a TLS reverse proxy, rotate secrets, restrict egress, verify SSRF protections, and load-test your setup.

[Verification and open limitations](docs/architecture.md#проверка-и-открытые-ограничения)

## Development

The backend uses Python 3.13, FastAPI, SQLAlchemy, and Alembic. Use a checkout containing `v0.1.0` for the upgrade tests. Run migrations and load tests only on disposable data.

```sh
make check        # format, lint, import-linter, pyright, tests
make test         # unit
make integration  # PostgreSQL 17 + Valkey 8 via Testcontainers
make migrate      # Alembic
make speed-test   # writes data to a disposable Pro demo stack
```

The admin UI in `frontend/` uses React 19, Rsbuild, and shadcn/ui. The dev server listens on port 3000 and proxies `/api` to `127.0.0.1:8000`. The build goes to `erivo/static` by default, where the backend serves it at `/`.

```sh
cd frontend
npm install
npm run dev
npm run build
npm run api:update  # refresh openapi.json and client types from create_app().openapi()
```

### Engineering documentation

Browse the [engineering guide](docs/index.md) and [agent setup](docs/agent-skills.md) directly on GitHub, or preview the searchable MkDocs site locally.

```sh
uvx --with mkdocs-mermaid2-plugin==1.2.3 mkdocs@1.6.1 serve
```

Replace `serve` with `build --strict` to validate the site and generate `site/`. The [public website](landing/README.md) has its own build.
