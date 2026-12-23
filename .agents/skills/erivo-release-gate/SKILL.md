---
name: erivo-release-gate
description: Decide whether a specific Erivo revision is ready for Lite, Pro or HA release based on CI, migration, build and restore evidence. Does not publish artifacts.
---

# Release decision

Record revision, working tree state, previous release, target profiles, image architectures and required guarantees. Match CI evidence to the revision and current workflows in `.github/workflows/`. Reuse earlier checks only for unchanged inputs. Identify locally modified builds.

| Area | Evidence |
| --- | --- |
| Backend | `uv sync --locked`, `make check`, `make integration` with Docker. Account for skips and failures |
| Schema | [Upgrade from previous release](../erivo-database-engineering/SKILL.md), repeat run, data integrity and tested recovery |
| API and UI | In a clean checkout run `(cd frontend && npm ci && npm run api:update && git diff --exit-code -- openapi.json src/shared/api/schema.ts && npm run build)`. Check frontend.yaml browser results and landing build |
| Compatibility | [SDK matrix](../erivo-sdk-compatibility/SKILL.md) from compatibility.yaml plus runs for any additional SDK claims |
| Security | [Tenant isolation](../erivo-security-audit/SKILL.md), revocation and production settings. Check [AI egress](../erivo-ai-mcp-safety/SKILL.md) when applicable |
| Supply chain | Compare Dockerfile, lockfiles, image.yaml, target platforms, digest, scan results, SBOM and signatures. Identify missing evidence |
| Operations | [Smoke and restore](../erivo-production-sre/SKILL.md) for each profile. Compare upgrade instructions, settings and stated guarantees with results |

For queue changes include [redelivery](../erivo-ingestion-reliability/SKILL.md). Support performance claims with [measurements](../erivo-performance-engineering/SKILL.md). The image workflow publishes independently on pushes to main or release tags. Verify artifact identity without triggering publication.

Decide per profile. Use **blocked** for a confirmed mandatory failure, **insufficient evidence** for missing required proof and **ready** when applicable requirements pass. For gaps report impact and the shortest repeatable check. Keep optional improvements separate.
