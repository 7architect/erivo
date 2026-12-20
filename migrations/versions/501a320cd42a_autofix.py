"""Configuration, durable signals and execution leases for AutoFix."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "501a320cd42a"
down_revision = "e1d93ba054ca"
branch_labels = None
depends_on = None


def upgrade() -> None:
    json = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    op.create_table(
        "autofix_configs",
        sa.Column("project_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("options", json, nullable=False),
        sa.Column("encrypted_key", sa.Text()),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
    )
    op.create_table(
        "autofix_runs",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("issue_id", sa.BigInteger(), nullable=False),
        sa.Column("config_version", sa.Integer(), nullable=False),
        sa.Column("event_id", sa.Uuid()),
        sa.Column("trigger", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        sa.Column("lease_token", sa.Uuid()),
        sa.Column("state", json, nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column("summary", sa.Text()),
        sa.Column("pr_url", sa.Text()),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["issue_id"], ["issues.id"], ondelete="CASCADE"),
        sqlite_autoincrement=True,
    )
    op.create_index("autofix_history", "autofix_runs", ["issue_id", "id"])
    op.create_index("autofix_due", "autofix_runs", ["status", "due_at"])
    active = sa.text("status IN ('queued', 'running')")
    auto = sa.text("trigger <> 'manual'")
    op.create_index(
        "autofix_active_issue",
        "autofix_runs",
        ["issue_id"],
        unique=True,
        postgresql_where=active,
        sqlite_where=active,
    )
    op.create_index(
        "autofix_signal",
        "autofix_runs",
        ["project_id", "issue_id", "trigger", "event_id"],
        unique=True,
        postgresql_where=auto,
        sqlite_where=auto,
    )


def downgrade() -> None:
    op.drop_table("autofix_runs")
    op.drop_table("autofix_configs")
