# Move from Sentry

Start with one staging application. Keep the old DSN and source account available until you verify new events, alerts and access in Erivo.

## What moves

| Data | Action |
| --- | --- |
| Organization and projects | The script creates missing entries and leaves existing slugs in place. Review skipped or conflicting names. |
| Release metadata | Add `--releases` to include eligible releases. Upload build artifacts separately. |
| Issues, event summaries and comments | Optional local JSONL export. Erivo does not import historical issues. |
| Membership, permissions, alerts and integrations | Recreate and test manually. |

## Preview changes

From the repository root, with the project Python dependencies installed, provide `SENTRY_AUTH_TOKEN` for the source and `ERIVO_TOKEN` for the destination through a secret store. Use separate origins. Replace `shop` and the target URL. For self-hosted Sentry, add `--source https://sentry.example.org`.

```bash
python scripts/migrate_from_sentry.py --org shop \
  --target https://errors.example.org --dry-run
```

Read every operation. Use `--apply` instead of `--dry-run` only after reviewing the destination organization and existing slugs.

!!! warning "An archive writes local data even in preview mode"
    `--archive history.jsonl` creates a new file containing potentially sensitive records. Keep it private. Verify that the last record is `{"complete": true}`. An interrupted export needs a new filename.

## Cut over gradually

1. Configure a new Erivo DSN in staging. Rebuild the application if the DSN is embedded in the bundle.
2. [Send an exception](platforms.md), verify the source location, and test the alert route.
3. Switch one production service. Compare delivery, grouping and error volume before moving the rest.
4. To roll back, restore the previous DSN and redeploy. Events already delivered to Erivo remain there.
