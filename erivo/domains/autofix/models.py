from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from erivo.core.db import Base
from erivo.core.types import bigint_pk_type, json_type, uuid_type


class AutoFixConfig(Base):
    __tablename__ = "autofix_configs"

    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    mode: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    options: Mapped[dict[str, Any]] = mapped_column(json_type())
    encrypted_key: Mapped[str | None] = mapped_column(Text)


_active = text("status IN ('queued', 'running')")
_auto = text("trigger <> 'manual'")


class AutoFixRun(Base):
    __tablename__ = "autofix_runs"
    __table_args__ = (
        Index("autofix_history", "issue_id", "id"),
        Index("autofix_due", "status", "due_at"),
        Index(
            "autofix_active_issue",
            "issue_id",
            unique=True,
            postgresql_where=_active,
            sqlite_where=_active,
        ),
        Index(
            "autofix_signal",
            "project_id",
            "issue_id",
            "trigger",
            "event_id",
            unique=True,
            postgresql_where=_auto,
            sqlite_where=_auto,
        ),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE")
    )
    issue_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("issues.id", ondelete="CASCADE"))
    config_version: Mapped[int] = mapped_column(Integer)
    event_id: Mapped[UUID | None] = mapped_column(uuid_type())
    trigger: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="queued")
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Next eligibility for queued tasks, lease expiry for running tasks.
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[UUID | None] = mapped_column(uuid_type())
    state: Mapped[dict[str, Any]] = mapped_column(json_type(), default=dict)
    reason: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    pr_url: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
