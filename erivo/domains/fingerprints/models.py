from uuid import UUID

from sqlalchemy import BigInteger, ForeignKeyConstraint, Index, LargeBinary, Text
from sqlalchemy.orm import Mapped, mapped_column

from erivo.core.db import Base
from erivo.core.types import uuid_type


class FingerprintOccurrence(Base):
    __tablename__ = "issue_fingerprint_occurrences"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "event_id"],
            ["issue_occurrences.project_id", "issue_occurrences.event_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["project_id", "hash"],
            ["issue_fingerprints.project_id", "issue_fingerprints.hash"],
            ondelete="CASCADE",
        ),
        Index("issue_fingerprint_occurrences_hash", "project_id", "hash"),
    )

    project_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_id: Mapped[UUID] = mapped_column(uuid_type(), primary_key=True)
    hash: Mapped[bytes] = mapped_column(LargeBinary)
    strategy: Mapped[str] = mapped_column(Text)


class FingerprintRoute(Base):
    __tablename__ = "issue_fingerprint_routes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "hash"],
            ["issue_fingerprints.project_id", "issue_fingerprints.hash"],
            ondelete="CASCADE",
        ),
    )

    project_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    revision: Mapped[UUID] = mapped_column(uuid_type())
    # Only the last split can be retried. Another move invalidates that receipt.
    split_revision: Mapped[UUID | None] = mapped_column(uuid_type())
    split_source_short_id: Mapped[int | None] = mapped_column(BigInteger)
    # Lite must not reuse IDs removed by merge: their Redis sketches may still exist.
    retired_issue_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
