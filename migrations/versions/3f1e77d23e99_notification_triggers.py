"""snapshot trigger metadata for issue alerts"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "3f1e77d23e99"
down_revision = "22af7cc1f231"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "notification_triggers",
        sa.Column(
            "outbox_id",
            sa.BigInteger(),
            sa.ForeignKey("notification_outbox.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("level", sa.Text(), nullable=False),
        sa.Column("environment", sa.Text()),
        sa.Column("tags", postgresql.JSONB(), nullable=False),
    )


def downgrade():
    op.drop_table("notification_triggers")
