"""Workspace security, issue diagnosis and monitoring state"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e1d93ba054ca"
down_revision = "1af4c7c34824"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_entries",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("target_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=True),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "detail",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sqlite_autoincrement=True,
    )
    op.create_index(
        "audit_entries_org_id", "audit_entries", ["organization_id", "id"], unique=False
    )
    op.create_table(
        "scim_users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("user_name", sa.Text(), nullable=False),
        sa.Column("username_key", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column(
            "profile",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "external_id"),
        sa.UniqueConstraint("organization_id", "user_id"),
        sa.UniqueConstraint("organization_id", "username_key"),
    )
    op.create_index(op.f("ix_scim_users_user_id"), "scim_users", ["user_id"], unique=False)
    op.create_table(
        "cron_monitors",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False),
        sa.Column(
            "project_id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False
        ),
        sa.Column("slug", sa.String(length=128), nullable=False),
        sa.Column("environment", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "config",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
        ),
        sa.Column("config_source", sa.String(length=8), nullable=False),
        sa.Column("config_received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("streak", sa.Integer(), nullable=False),
        sa.Column("schedule_anchor_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_check_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("missed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_check_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_result_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "slug", "environment"),
    )
    op.create_index("cron_monitors_due", "cron_monitors", ["missed_at"], unique=False)
    op.create_table(
        "discover_saved_queries",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "query",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "discover_saved_queries_owner_project",
        "discover_saved_queries",
        ["user_id", "project_id", "id"],
        unique=False,
    )
    op.create_table(
        "extended_ownership_rules",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("matcher", sa.Text(), nullable=False),
        sa.Column("pattern", sa.Text(), nullable=False),
        sa.Column("assignee_user_id", sa.BigInteger(), nullable=True),
        sa.Column("assignee_team_id", sa.BigInteger(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=True),
        sa.CheckConstraint("(assignee_user_id IS NULL) <> (assignee_team_id IS NULL)"),
        sa.ForeignKeyConstraint(["assignee_team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["assignee_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "extended_ownership_rules_project",
        "extended_ownership_rules",
        ["project_id", "source", "position", "id"],
        unique=False,
    )
    op.create_table(
        "performance_checks",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("scanned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("regression_window_end", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("project_id"),
    )
    op.create_table(
        "private_projects",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("project_id"),
    )
    op.create_table(
        "release_deploys",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False),
        sa.Column("release_id", sa.BigInteger(), nullable=False),
        sa.Column("environment", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("date_started", sa.DateTime(timezone=True), nullable=True),
        sa.Column("date_finished", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["release_id"], ["releases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "release_deploys_release_finished",
        "release_deploys",
        ["release_id", "date_finished", "id"],
        unique=False,
    )
    op.create_table(
        "scim_groups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("team_id", sa.BigInteger(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "external_id"),
        sa.UniqueConstraint("team_id"),
    )
    op.create_table(
        "sso_bindings",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("protocol", sa.String(length=4), nullable=False),
        sa.Column("issuer", sa.String(length=512), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("approved", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["memberships.organization_id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("protocol", "issuer", "subject"),
    )
    op.create_index(
        op.f("ix_sso_bindings_organization_id"), "sso_bindings", ["organization_id"], unique=False
    )
    op.create_index(op.f("ix_sso_bindings_user_id"), "sso_bindings", ["user_id"], unique=False)
    op.create_table(
        "alert_incidents",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("rule_id", sa.BigInteger(), nullable=True),
        sa.Column("rule_name", sa.Text(), nullable=False),
        sa.Column("issue_id", sa.BigInteger(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recovered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalation_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "evaluation",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["rule_id"], ["alert_rules.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "alert_incidents_open_target",
        "alert_incidents",
        ["rule_id", sa.literal_column("coalesce(issue_id, 0)")],
        unique=True,
        postgresql_where=sa.text("recovered_at IS NULL"),
        sqlite_where=sa.text("recovered_at IS NULL"),
    )
    op.create_index(
        "alert_incidents_project_id", "alert_incidents", ["project_id", "id"], unique=False
    )
    op.create_index(
        op.f("ix_alert_incidents_rule_id"), "alert_incidents", ["rule_id"], unique=False
    )
    op.create_table(
        "cron_runs",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False),
        sa.Column(
            "monitor_id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False
        ),
        sa.Column("check_in_id", sa.Uuid().with_variant(sa.UUID(), "postgresql"), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("timeout_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["monitor_id"], ["cron_monitors.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("monitor_id", "check_in_id"),
    )
    op.create_index("cron_runs_due", "cron_runs", ["timeout_at", "monitor_id"], unique=False)
    op.create_index("cron_runs_history", "cron_runs", ["monitor_id", "id"], unique=False)
    op.create_table(
        "issue_investigation_runs",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False),
        sa.Column("issue_id", sa.BigInteger(), nullable=False),
        sa.Column("trigger", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "report",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(["issue_id"], ["issues.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "issue_investigation_history", "issue_investigation_runs", ["issue_id", "id"], unique=False
    )
    op.create_index(
        "issue_investigation_running",
        "issue_investigation_runs",
        ["issue_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
        sqlite_where=sa.text("status = 'running'"),
    )
    op.create_table(
        "issue_team_assignments",
        sa.Column("issue_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("team_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["issue_id"], ["issues.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["project_id", "team_id"],
            ["project_teams.project_id", "project_teams.team_id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("issue_id"),
    )
    op.create_index(
        "issue_team_assignments_project_team",
        "issue_team_assignments",
        ["project_id", "team_id"],
        unique=False,
    )
    op.create_table(
        "performance_regressions",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("issue_id", sa.BigInteger(), nullable=True),
        sa.Column("fingerprint", sa.LargeBinary(), nullable=False),
        sa.Column("transaction", sa.Text(), nullable=False),
        sa.Column("environment", sa.Text(), nullable=True),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("baseline_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("current_p95_ms", sa.BigInteger(), nullable=False),
        sa.Column("baseline_p95_ms", sa.BigInteger(), nullable=False),
        sa.Column("current_count", sa.BigInteger(), nullable=False),
        sa.Column("baseline_count", sa.BigInteger(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recovered_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["issue_id"], ["issues.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "performance_regressions_project_recovered",
        "performance_regressions",
        ["project_id", "recovered_at"],
        unique=False,
    )
    op.create_index(
        "performance_regressions_project_window",
        "performance_regressions",
        ["project_id", "window_end", "id"],
        unique=False,
    )
    op.create_table(
        "release_deploy_projects",
        sa.Column("deploy_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["deploy_id"], ["release_deploys.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("deploy_id", "project_id"),
    )
    op.create_table(
        "release_file_projects",
        sa.Column("release_file_id", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["release_file_id"], ["release_files.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("release_file_id", "project_id"),
    )
    op.create_table(
        "release_issue_fixes",
        sa.Column("release_id", sa.BigInteger(), nullable=False),
        sa.Column("issue_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "fixed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(["issue_id"], ["issues.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["release_id"], ["releases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("release_id", "issue_id"),
    )
    op.create_table(
        "scim_group_members",
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("scim_user_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["group_id"], ["scim_groups.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["scim_user_id"], ["scim_users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("group_id", "scim_user_id"),
    )
    op.create_index(
        op.f("ix_scim_group_members_scim_user_id"),
        "scim_group_members",
        ["scim_user_id"],
        unique=False,
    )
    op.create_table(
        "uptime_check_details",
        sa.Column("check_in_id", sa.Uuid().with_variant(sa.UUID(), "postgresql"), nullable=False),
        sa.Column("monitor_id", sa.BigInteger(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["check_in_id"], ["check_ins.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["monitor_id"], ["uptime_monitors.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("check_in_id"),
    )
    op.create_index(
        op.f("ix_uptime_check_details_monitor_id"),
        "uptime_check_details",
        ["monitor_id"],
        unique=False,
    )
    op.create_table(
        "uptime_monitor_options",
        sa.Column("monitor_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "expected_statuses",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
        ),
        sa.Column("max_latency_ms", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["monitor_id"], ["uptime_monitors.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("monitor_id"),
    )
    op.create_table(
        "alert_incident_transitions",
        sa.Column("incident_id", sa.BigInteger(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "evaluation",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["incident_id"], ["alert_incidents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("incident_id", "type"),
    )
    op.create_table(
        "issue_fingerprint_occurrences",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("event_id", sa.Uuid().with_variant(sa.UUID(), "postgresql"), nullable=False),
        sa.Column("hash", sa.LargeBinary(), nullable=False),
        sa.Column("strategy", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id", "event_id"],
            ["issue_occurrences.project_id", "issue_occurrences.event_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "hash"],
            ["issue_fingerprints.project_id", "issue_fingerprints.hash"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("project_id", "event_id"),
    )
    op.create_index(
        "issue_fingerprint_occurrences_hash",
        "issue_fingerprint_occurrences",
        ["project_id", "hash"],
        unique=False,
    )
    op.create_table(
        "issue_fingerprint_routes",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("hash", sa.LargeBinary(), nullable=False),
        sa.Column("revision", sa.Uuid().with_variant(sa.UUID(), "postgresql"), nullable=False),
        sa.Column("split_revision", sa.Uuid().with_variant(sa.UUID(), "postgresql"), nullable=True),
        sa.Column("split_source_short_id", sa.BigInteger(), nullable=True),
        sa.Column("retired_issue_id", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["project_id", "hash"],
            ["issue_fingerprints.project_id", "issue_fingerprints.hash"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("project_id", "hash"),
    )
    op.create_index(
        op.f("ix_issue_fingerprint_routes_retired_issue_id"),
        "issue_fingerprint_routes",
        ["retired_issue_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_issue_fingerprint_routes_retired_issue_id"), table_name="issue_fingerprint_routes"
    )
    op.drop_table("issue_fingerprint_routes")
    op.drop_index("issue_fingerprint_occurrences_hash", table_name="issue_fingerprint_occurrences")
    op.drop_table("issue_fingerprint_occurrences")
    op.drop_table("alert_incident_transitions")
    op.drop_table("uptime_monitor_options")
    op.drop_index(op.f("ix_uptime_check_details_monitor_id"), table_name="uptime_check_details")
    op.drop_table("uptime_check_details")
    op.drop_index(op.f("ix_scim_group_members_scim_user_id"), table_name="scim_group_members")
    op.drop_table("scim_group_members")
    op.drop_table("release_issue_fixes")
    op.drop_table("release_file_projects")
    op.drop_table("release_deploy_projects")
    op.drop_index("performance_regressions_project_window", table_name="performance_regressions")
    op.drop_index("performance_regressions_project_recovered", table_name="performance_regressions")
    op.drop_table("performance_regressions")
    op.drop_index("issue_team_assignments_project_team", table_name="issue_team_assignments")
    op.drop_table("issue_team_assignments")
    op.drop_index(
        "issue_investigation_running",
        table_name="issue_investigation_runs",
        postgresql_where=sa.text("status = 'running'"),
        sqlite_where=sa.text("status = 'running'"),
    )
    op.drop_index("issue_investigation_history", table_name="issue_investigation_runs")
    op.drop_table("issue_investigation_runs")
    op.drop_index("cron_runs_history", table_name="cron_runs")
    op.drop_index("cron_runs_due", table_name="cron_runs")
    op.drop_table("cron_runs")
    op.drop_index(op.f("ix_alert_incidents_rule_id"), table_name="alert_incidents")
    op.drop_index("alert_incidents_project_id", table_name="alert_incidents")
    op.drop_index(
        "alert_incidents_open_target",
        table_name="alert_incidents",
        postgresql_where=sa.text("recovered_at IS NULL"),
        sqlite_where=sa.text("recovered_at IS NULL"),
    )
    op.drop_table("alert_incidents")
    op.drop_index(op.f("ix_sso_bindings_user_id"), table_name="sso_bindings")
    op.drop_index(op.f("ix_sso_bindings_organization_id"), table_name="sso_bindings")
    op.drop_table("sso_bindings")
    op.drop_table("scim_groups")
    op.drop_index("release_deploys_release_finished", table_name="release_deploys")
    op.drop_table("release_deploys")
    op.drop_table("private_projects")
    op.drop_table("performance_checks")
    op.drop_index("extended_ownership_rules_project", table_name="extended_ownership_rules")
    op.drop_table("extended_ownership_rules")
    op.drop_index("discover_saved_queries_owner_project", table_name="discover_saved_queries")
    op.drop_table("discover_saved_queries")
    op.drop_index("cron_monitors_due", table_name="cron_monitors")
    op.drop_table("cron_monitors")
    op.drop_index(op.f("ix_scim_users_user_id"), table_name="scim_users")
    op.drop_table("scim_users")
    op.drop_index("audit_entries_org_id", table_name="audit_entries")
    op.drop_table("audit_entries")
