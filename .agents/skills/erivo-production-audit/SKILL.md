---
name: erivo-production-audit
description: Assess production readiness across Erivo subsystems and prioritize remediation with evidence. Use for a broad audit or stabilization plan.
---

# Production audit

Record `git rev-parse HEAD`, `git status --short --branch`, the target profile and scope. For a PR, confirm its base. Only attribute findings to a deployment when its image and relevant settings are known. Redact secrets.

Read `docs/specification.md` and the limitations in `docs/architecture.md`. Follow the linked procedures for the requested scope. Cover all rows for a full audit. Reuse results for identical inputs.

| Follow the path | Procedure |
| --- | --- |
| Request through DI, transaction and background work | [Architecture](../erivo-architecture-review/SKILL.md) |
| Role and token scope to visible records | [Security](../erivo-security-audit/SKILL.md) |
| SDK response to receipt, ACK or dead letter | [Delivery](../erivo-ingestion-reliability/SKILL.md) |
| Previous schema through upgrade and retention | [Database](../erivo-database-engineering/SKILL.md) |
| Workload to sustained throughput | [Performance](../erivo-performance-engineering/SKILL.md) |
| SDK emission to API readback | [Compatibility](../erivo-sdk-compatibility/SKILL.md) |
| Role failure to recovery | [Operations](../erivo-production-sre/SKILL.md) |
| Project setup to browser investigation | [Interface](../erivo-design-system/SKILL.md) |
| Telemetry to tool or external model | [AI and MCP](../erivo-ai-mcp-safety/SKILL.md) |

Run `make check` and, with Docker, `make integration`. Use disposable environments for writes. Cross-check boundaries where success means different things, such as acceptance, persistence and UI visibility.

## Report

Lead with data loss, unauthorized access and outages. Group by root cause. For each confirmed issue give the profile, reachable scenario, expected and actual behavior, file and line or log, smallest fix and acceptance test. Rank by impact and likelihood. List hypotheses, coverage gaps, commands, results and skips separately. For a specific release apply the [release gate](../erivo-release-gate/SKILL.md).
