"""Per-project Kubernetes connections for AutoFix."""

import sqlalchemy as sa
from alembic import op

revision = "a6f43cdb2819"
down_revision = "501a320cd42a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "autofix_clusters",
        sa.Column("project_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("namespace", sa.Text(), nullable=False),
        sa.Column("service_account", sa.Text(), nullable=False),
        sa.Column("encrypted_credentials", sa.Text(), nullable=False),
        sa.Column("smoke_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_polled_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('checking', 'ready', 'failed')", name="autofix_cluster_status"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "autofix_cluster_poll", "autofix_clusters", ["status", "last_polled_at", "updated_at"]
    )


def downgrade() -> None:
    op.drop_table("autofix_clusters")
