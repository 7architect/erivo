"""Store SDK session aggregate counters separately from individual sessions."""

import sqlalchemy as sa
from alembic import op

revision = "1af4c7c34824"
down_revision = "3f1e77d23e99"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "session_aggregates",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "project_id",
            sa.BigInteger(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("release", sa.Text(), nullable=False),
        sa.Column("environment", sa.Text()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("exited", sa.BigInteger(), nullable=False),
        sa.Column("errored", sa.BigInteger(), nullable=False),
        sa.Column("abnormal", sa.BigInteger(), nullable=False),
        sa.Column("unhandled", sa.BigInteger(), nullable=False),
        sa.Column("crashed", sa.BigInteger(), nullable=False),
    )
    op.create_index(
        "session_aggregates_project_release", "session_aggregates", ["project_id", "release"]
    )
    op.create_index(
        "session_aggregates_project_received", "session_aggregates", ["project_id", "received_at"]
    )


def downgrade():
    op.drop_table("session_aggregates")
