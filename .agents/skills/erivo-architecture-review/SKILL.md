---
name: erivo-architecture-review
description: Review Erivo backend changes that cross FastAPI, Dishka, domain services, repositories or Procrastinate task boundaries.
---

# Ownership and transactions

1. Trace a comparable flow from `erivo/runners` and `erivo/core/container.py` through the controller, service, repository and task. Match provider scope to resource lifetime. Check cleanup on failure and cancellation.
2. Locate `Database.transaction()`. Identify writes and audit records that must roll back together. Check for independent commits in repositories. For external effects, consider failure on either side of commit, task retry and locks held during I/O.
3. Follow an ingest cache miss through the key loader. Only legacy event_id extraction and explicitly enabled filters may decode event JSON here. Compare blocking file or network calls in async paths with FileStorage adapters.
4. Keep SQL in repositories, transaction ownership in services and registration in DI. Justify new abstractions with concrete divergent behavior. For DTO changes check clients and type generation in `frontend/AGENTS.md`.

Run `uv run --locked lint-imports`, `make typecheck` and a focused failure and retry test. Import-linter catches direct ingest imports of sqlalchemy and asyncpg. Check indirect calls on the execution path. Report the observable impact and location of any violation.
