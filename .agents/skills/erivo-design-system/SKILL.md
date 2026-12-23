---
name: erivo-design-system
description: Design or review the Erivo SPA and landing site, including dense tables, Logs, Trace, Replay, onboarding, responsive behavior, accessibility and localization.
---

# Interface checks

Pick a user journey and realistic data. For example, open an issue, inspect an event, follow its trace and navigate back. Compare URL, filters, cursor and selection before and after. For onboarding follow project creation through the first visible event.

1. Read `frontend/AGENTS.md`. Compare nearby routes in `frontend/src/pages`, components in `frontend/src/components` and primitives in `frontend/src/shared/ui`. Preserve the shadcn theme, Solar icons and layer boundaries. Use TanStack Query with the typed apiClient. Switch projects and organizations and check for stale data.
2. Cover loading, no data, empty filtered results, access denial, network retry and long values. Exercise scrolling, copying and selection on large Logs and Trace datasets. Verify replay isolation and masking.
3. Check keyboard navigation, accessible names, focus restoration after dialogs, status cues independent of color and narrow viewport actions. Verify all dictionaries against `tests/test_translations.py`, longer translations and language persistence.

```bash
uv run --locked python -m pytest -q tests/test_translations.py
(cd frontend && npm run typecheck && npm run build)
```

Run npm ci in the relevant app if needed. For landing use `(cd landing && npm run build)`. For SPA smoke reproduce the fresh SQLite server setup in `.github/workflows/frontend.yaml`, wait for readiness and run `uv run --with playwright==1.56.0 python scripts/ui_smoke.py`. Exercise any changed route outside smoke coverage separately. Report viewport, locale and sanitized screenshots or reproduction steps.
