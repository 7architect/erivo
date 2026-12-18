import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "22af7cc1f231"
down_revision = "3d24c417a085"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "issue_occurrences",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("issue_id", sa.BigInteger(), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("level", sa.Text(), nullable=False),
        sa.Column("platform", sa.Text(), nullable=False),
        sa.Column("release", sa.Text()),
        sa.Column("environment", sa.Text()),
        sa.Column("tags", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["issue_id"], ["issues.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("project_id", "event_id"),
    )
    op.create_index(
        "issue_occurrences_issue_timestamp", "issue_occurrences", ["issue_id", "timestamp"]
    )
    op.create_index(
        "issue_occurrences_project_received", "issue_occurrences", ["project_id", "received_at"]
    )


def downgrade() -> None:
    op.drop_table("issue_occurrences")
