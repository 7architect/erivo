from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from erivo.core.db import Base
from erivo.core.types import bigint_pk_type, json_type, uuid_type


class CronMonitor(Base):
    __tablename__ = "cron_monitors"
    __table_args__ = (
        UniqueConstraint("project_id", "slug", "environment"),
        Index("cron_monitors_due", "missed_at"),
    )

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    slug: Mapped[str] = mapped_column(String(128))
    environment: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(128))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict[str, Any] | None] = mapped_column(json_type())
    config_source: Mapped[str] = mapped_column(String(8))
    config_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(8), default="unknown")
    streak: Mapped[int] = mapped_column(Integer, default=0)
    schedule_anchor_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_check_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    missed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_check_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_result_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CronRun(Base):
    __tablename__ = "cron_runs"
    __table_args__ = (
        UniqueConstraint("monitor_id", "check_in_id"),
        Index("cron_runs_history", "monitor_id", "id"),
        Index("cron_runs_due", "timeout_at", "monitor_id"),
    )

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    monitor_id: Mapped[int] = mapped_column(ForeignKey("cron_monitors.id", ondelete="CASCADE"))
    check_in_id: Mapped[UUID | None] = mapped_column(uuid_type())
    status: Mapped[str] = mapped_column(String(16))
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    timeout_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
