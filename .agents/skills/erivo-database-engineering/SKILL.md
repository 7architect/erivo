---
name: erivo-database-engineering
description: Review Erivo schema changes, SQL, concurrency, partitions and retention across Alembic on PostgreSQL and Lite on SQLite.
---

# Database changes

Compare the model, repository query and `migrations/versions`. Inspect `erivo/runners/migrate.py`. Pro runs Alembic and provisions Procrastinate. Lite calls create_schema. Test upgrades of existing files separately from fresh SQLite creation.

- Check `uv run --locked alembic heads` and down_revision ancestry. Set DATABASE_URL and VALKEY_URL explicitly for a disposable environment. Run `make migrate` from empty storage, from a populated previous release and again after upgrade. Compare row counts, keys, defaults and old record reads. Record lock duration and recovery steps. Test restore before irreversible DDL.
- Race two transactions on the same key. Verify uniqueness and counters when the first commits and when it rolls back. Compare query plans and rows scanned on equivalent tenant and date distributions. EXPLAIN ANALYZE executes the statement, so use a disposable copy.
- Check UTC rollover, advisory locking and the longest project retention before partition removal in `erivo/domains/events/partitions.py`. Cover two retention periods, repeated cleanup, file references, receipts and occurrences. Verify row cleanup separately on Lite.

```bash
uv run --locked python -m pytest -q tests/test_sampling_partitions.py tests/test_reliability.py tests/test_lite_bootstrap.py tests/test_discover.py
make integration
```

Integration requires Docker. Report the exact upgrade paths tested. Correct the responsible constraint, query or migration and replay the same data.
