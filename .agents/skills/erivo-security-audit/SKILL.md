---
name: erivo-security-audit
description: Verify Erivo access controls and privacy guarantees across tenants, SSO, SCIM, telemetry handling and outbound integrations.
---

# Verify protective controls

Derive the access matrix from the specification. Compare it with server behavior using test organizations, synthetic markers and mocked outbound calls.

- For private projects cover owners, managers, members with and without a linked team, outsiders and tokens lacking scope. Compare ProjectAccess and IssueAccess with lists, aggregates, release files and Live after revocation. Removing the last team must preserve privacy. Verify denied writes leave state unchanged.
- Check subject binding, single-use exchange and MFA against `docs/sso.md`. SCIM requires organization scope and current owner membership. Deactivation preserves the global account and other memberships.
- Trace a synthetic PII marker through scrubbing, typed attributes, search projections, outbox, audit and DTOs. Distinguish projection cleanup from historical payload retention. Check text rendering for logs and stacks and masking and active content restrictions for replay.
- Check outbound address policy for webhooks and uptime at every allowed redirect using mocks. Use small fixtures to check decompressed size boundaries.

```bash
uv run --locked python -m pytest -q tests/test_project_privacy.py tests/test_trace_scope.py tests/test_release_privacy.py tests/test_teams.py
uv run --locked python -m pytest -q tests/test_sso.py tests/test_scim.py tests/test_scim_revocation.py tests/test_account_security.py
uv run --locked python -m pytest -q tests/test_network.py tests/test_typed_scrub.py tests/test_redaction.py tests/test_batch_limits.py
```

For a mismatch, add allow and deny cases, correct the shared server control and rerun affected paths. Omit tokens and original user data from the report.
