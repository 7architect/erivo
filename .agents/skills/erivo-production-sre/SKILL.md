---
name: erivo-production-sre
description: Assess Erivo Lite, Pro and HA readiness, graceful shutdown, Docker deployment, backup, restore, upgrades and recovery objectives.
---

# Operations and recovery

Identify the profile and failure domain. Check `deploy/scripts/`, `deploy/ha/README.md`, `erivo/core/health.py` and build settings. Inventory database, queue, shared files, configuration and keys without printing secrets. Establish what the backup includes.

```bash
uv run --locked python -m pytest -q tests/test_deployment.py tests/test_lite_bootstrap.py
docker build -t erivo:smoke .
deploy/scripts/smoke-lite.sh erivo:smoke
deploy/scripts/smoke.sh erivo:smoke
deploy/ha/smoke.sh erivo:smoke
```

Select the relevant smoke scripts on an isolated Docker host. Check Traefik prerequisites for HA. Capture the first failing step and sanitized role logs.

1. Check API routing and /health/ready plus worker and beat heartbeat freshness. During shutdown verify traffic removal, batch completion and reclaim. Lite buffers in memory. Keep one active beat in HA.
2. Before upgrade create timestamped probes and an attachment. Restore into a separate clean stack. Verify migration, API reads, file contents, new ingestion and queue processing. Never point restore at the source instance.
3. Measure the gap from the last restored probe to failure against RPO. Compare elapsed time until the workflow succeeds again with RTO. Report probe resolution, targets and observations. If objectives are undefined, report observations alone.

HA smoke covers API removal and return over TLS and a shared directory. PostgreSQL, Valkey, external VIP and network filesystem failover each need separate operator evidence or an authorized drill.
