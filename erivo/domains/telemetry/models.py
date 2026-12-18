from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from erivo.core.db import Base
from erivo.core.types import bigint_pk_type, json_type, uuid_type


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        Index("transactions_project_started", "project_id", "started_at"),
        Index("transactions_trace", "trace_id"),
    )

    id: Mapped[UUID] = mapped_column(uuid_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
    )
    trace_id: Mapped[UUID | None] = mapped_column(uuid_type())
    span_id: Mapped[str | None] = mapped_column(Text)
    parent_span_id: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    op: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    platform: Mapped[str | None] = mapped_column(Text)
    release: Mapped[str | None] = mapped_column(Text)
    environment: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[dict[str, Any]] = mapped_column(
        json_type(),
        default=dict,
        server_default=text("'{}'"),
    )
    measurements: Mapped[dict[str, Any]] = mapped_column(
        json_type(),
        default=dict,
        server_default=text("'{}'"),
    )
    spans: Mapped[list[dict[str, Any]]] = mapped_column(
        json_type(),
        default=list,
        server_default=text("'[]'"),
    )
    payload: Mapped[dict[str, Any]] = mapped_column(json_type())
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class LogRecord(Base):
    __tablename__ = "logs"
    __table_args__ = (
        Index("logs_project_timestamp", "project_id", "timestamp"),
        Index("logs_level_timestamp", "level", "timestamp"),
    )

    id: Mapped[UUID] = mapped_column(uuid_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
    )
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    level: Mapped[str] = mapped_column(Text, default="info")
    body: Mapped[str] = mapped_column(Text)
    trace_id: Mapped[UUID | None] = mapped_column(uuid_type())
    span_id: Mapped[str | None] = mapped_column(Text)
    attributes: Mapped[dict[str, Any]] = mapped_column(
        json_type(),
        default=dict,
        server_default=text("'{}'"),
    )
    payload: Mapped[dict[str, Any]] = mapped_column(json_type())
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class CheckIn(Base):
    __tablename__ = "check_ins"
    __table_args__ = (Index("check_ins_project_timestamp", "project_id", "timestamp"),)

    id: Mapped[UUID] = mapped_column(uuid_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
    )
    monitor_slug: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, Any]] = mapped_column(json_type())
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class UserReport(Base):
    __tablename__ = "user_reports"
    __table_args__ = (Index("user_reports_project_timestamp", "project_id", "timestamp"),)

    id: Mapped[UUID] = mapped_column(uuid_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
    )
    event_id: Mapped[UUID | None] = mapped_column(uuid_type())
    name: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    comments: Mapped[str] = mapped_column(Text)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, Any]] = mapped_column(json_type())
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class Session(Base):
    __tablename__ = "sessions"
    __table_args__ = (Index("sessions_project_started", "project_id", "started_at"),)

    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
        primary_key=True,
    )
    sid: Mapped[str] = mapped_column(Text, primary_key=True)
    did: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text)
    errors: Mapped[int] = mapped_column(BigInteger, default=0)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    release: Mapped[str | None] = mapped_column(Text)
    environment: Mapped[str | None] = mapped_column(Text)
    attributes: Mapped[dict[str, Any]] = mapped_column(
        json_type(),
        default=dict,
        server_default=text("'{}'"),
    )
    payload: Mapped[dict[str, Any]] = mapped_column(json_type())
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class SessionAggregate(Base):
    __tablename__ = "session_aggregates"
    __table_args__ = (
        Index("session_aggregates_project_release", "project_id", "release"),
        Index("session_aggregates_project_received", "project_id", "received_at"),
    )

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE")
    )
    release: Mapped[str] = mapped_column(Text)
    environment: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    exited: Mapped[int] = mapped_column(BigInteger)
    errored: Mapped[int] = mapped_column(BigInteger)
    abnormal: Mapped[int] = mapped_column(BigInteger)
    unhandled: Mapped[int] = mapped_column(BigInteger)
    crashed: Mapped[int] = mapped_column(BigInteger)


class ReplaySegment(Base):
    __tablename__ = "replay_segments"
    __table_args__ = (Index("replay_segments_replay", "project_id", "replay_id"),)

    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
        primary_key=True,
    )
    replay_id: Mapped[UUID] = mapped_column(uuid_type(), primary_key=True)
    segment_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, Any]] = mapped_column(json_type())
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class ProfileRecord(Base):
    __tablename__ = "profiles"
    __table_args__ = (Index("profiles_project_timestamp", "project_id", "timestamp"),)

    id: Mapped[UUID] = mapped_column(uuid_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
    )
    transaction_id: Mapped[UUID | None] = mapped_column(uuid_type())
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    platform: Mapped[str | None] = mapped_column(Text)
    release: Mapped[str | None] = mapped_column(Text)
    environment: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(json_type())
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class MetricPoint(Base):
    __tablename__ = "metric_points"
    __table_args__ = (Index("metric_points_project_name", "project_id", "name", "timestamp"),)

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
    )
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    metric_type: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    value: Mapped[float] = mapped_column(Double)
    unit: Mapped[str | None] = mapped_column(Text)
    trace_id: Mapped[UUID | None] = mapped_column(uuid_type())
    span_id: Mapped[str | None] = mapped_column(Text)
    attributes: Mapped[dict[str, Any]] = mapped_column(
        json_type(),
        default=dict,
        server_default=text("'{}'"),
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class UptimeMonitor(Base):
    __tablename__ = "uptime_monitors"
    __table_args__ = (
        UniqueConstraint("project_id", "slug"),
        Index("uptime_monitors_due", "is_active", "last_checked_at"),
    )

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
    )
    slug: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    interval_seconds: Mapped[int] = mapped_column(Integer, default=300)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=10)
    expected_status: Mapped[int] = mapped_column(Integer, default=200)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class UptimeMonitorOptions(Base):
    __tablename__ = "uptime_monitor_options"

    monitor_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("uptime_monitors.id", ondelete="CASCADE"), primary_key=True
    )
    expected_statuses: Mapped[list[int] | None] = mapped_column(json_type())
    max_latency_ms: Mapped[int | None] = mapped_column(Integer)


class UptimeCheckDetails(Base):
    __tablename__ = "uptime_check_details"

    check_in_id: Mapped[UUID] = mapped_column(
        uuid_type(), ForeignKey("check_ins.id", ondelete="CASCADE"), primary_key=True
    )
    monitor_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("uptime_monitors.id", ondelete="SET NULL"), index=True
    )
    reason: Mapped[str | None] = mapped_column(Text)
    http_status: Mapped[int | None] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer)
