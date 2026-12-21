# Agent skills

Erivo ships eleven project skills in `.agents/skills/`. A checkout is enough for agents that discover skills there. Each directory contains a readable `SKILL.md` with the scope, checks and expected evidence.

## Choose a workflow

| Goal | Example request |
| --- | --- |
| Assess a checkout | `$erivo-production-audit Review Pro at HEAD. Rank confirmed risks and list missing evidence. Leave the tree unchanged.` |
| Verify redelivery | `$erivo-ingestion-reliability Check replay after commit when sampling discarded the payload.` |
| Decide on a release | `$erivo-release-gate Assess Lite against CI results for this revision.` |

The [audit map](https://github.com/yaroslavlky/erivo/blob/main/.agents/skills/erivo-production-audit/SKILL.md) links to the specialist procedures. Run backend checks from the repository root after `uv sync --locked`. Integration tests require Docker.

## Restore optional skills

The [project lockfile](https://github.com/yaroslavlky/erivo/blob/main/skills-lock.json) records the source commit, path and content hash of each upstream skill. To restore the selection for Codex, run this from the repository root with Node.js and npm installed.

```sh
npx skills@1.11.0 install --agent codex --frozen-lockfile
```

The CLI installs local copies alongside the Erivo skills. Git tracks the lockfile and the `erivo-*` directories. For another supported agent, change the agent name. Use `--dry-run` to preview the restore.

| Area | Sources |
| --- | --- |
| Planning, debugging, test-driven development, review and verification | Superpowers |
| Threat modeling, security practices and GitHub Actions | OpenAI |
| Differential review, variant analysis and property-based tests | Trail of Bits |
| API contracts and PostgreSQL | FastAPI and Supabase |
| React, accessibility, design and browser checks | Vercel and Anthropic |

Review changes to upstream instructions and executable files before accepting a lockfile update. Use React guidance that applies to Rsbuild. The OpenAI skills do not provision a Codex Security service.
