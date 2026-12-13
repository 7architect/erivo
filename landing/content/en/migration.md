# Move from Sentry

## Plan a pilot

From the repository root, run `uv sync --locked`. Supply SENTRY_AUTH_TOKEN for read access to the source organization and ERIVO_TOKEN for the destination via your secret manager. Pre-create the destination organization when using a scoped project token. The slugs must match. Review existing projects with the same slugs. They will be reused.

## Transfer metadata

Run the preview below. Use `--source https://sentry.example.org` for self-hosted Sentry. Replace `--dry-run` with `--apply` after reviewing the plan. To export available issue summaries, notes and event summaries locally, add `--archive history.jsonl`. Even a preview writes this optional file. Protect it as personal data and verify the final complete marker. Historical events are not replayed. Recreate team access, ownership, rules and artifacts separately.

## Cut over

Change the DSN in staging first. Verify stack traces, release, environment and notification delivery. Roll out one service at a time. Keep Sentry available during the observation period. To roll back, restore its DSN and CI destination, then redeploy.

```bash
uv run python -m scripts.migrate_from_sentry --target https://errors.example.org --org shop --releases --dry-run
```
