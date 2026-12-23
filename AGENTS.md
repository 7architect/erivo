# Erivo

Read the [specification](docs/specification.md) and [architecture](docs/architecture.md) before adding features. Check their constraints, test requirements and known limitations. Follow the [SPA instructions](frontend/AGENTS.md) when working in `frontend/`.

## Backend

See [code style and checks](CODE_STYLE.md). Generate migrations with `make migration m="description"` and fix the ORM or generator if the result is incorrect.

- Python 3.13, uv, FastAPI, PostgreSQL and Valkey Streams. Lite uses SQLite and an in-memory buffer.
- `erivo/core` owns settings, pools and DI. `runners` starts roles, `domains` contains vertical modules, `tasks` runs Procrastinate jobs and `migrations` tracks schema changes.
- Ingest uses a key loader and cache. Keep SQL imports out of ingest. Decode event JSON only for legacy event_id extraction or explicitly enabled filters.
- ACK successful delivery only after commit. Durable receipts protect counters even when sampling discards the payload. On terminal failure persist the dead letter before ACK.
- Services own transactions. Repositories own SQL. Keep blocking I/O off the event loop. Do not introduce Kafka, Celery, ClickHouse or Elasticsearch or copy Sentry or Relay code.
- Run relevant checks from the repository root with `make check`, `make test` and `make integration`. Run `make migrate` on a disposable database for schema checks. Report deviations and unverified behavior.

## Engineering skills

Use the [audit map](.agents/skills/erivo-production-audit/SKILL.md) to select a focused procedure or run a full audit. Use the [release gate](.agents/skills/erivo-release-gate/SKILL.md) for a specific build. See [agent setup](docs/agent-skills.md) for optional upstream skills.

Return findings for reviews and audits. When asked to fix a defect, reproduce it on isolated data, add a regression check, fix the cause and repeat the check. Examples in upstream skills do not authorize commits, publishing, delegation or external actions.
