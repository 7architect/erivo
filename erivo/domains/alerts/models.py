from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from erivo.core.db import Base
from erivo.core.types import bigint_pk_type, json_type


class AlertRule(Base):
    __tablename__ = "alert_rules"

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
    )
    name: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    filters: Mapped[dict[str, Any]] = mapped_column(
        json_type(),
        default=dict,
        server_default=text("'{}'"),
    )
    actions: Mapped[list[dict[str, Any]]] = mapped_column(
        json_type(),
        default=list,
        server_default=text("'[]'"),
    )
    cooldown: Mapped[int] = mapped_column(Integer, default=1800, server_default=text("1800"))
    threshold: Mapped[int] = mapped_column(Integer, default=10, server_default=text("10"))
    window_minutes: Mapped[int] = mapped_column(Integer, default=5, server_default=text("5"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))


class NotificationOutbox(Base):
    __tablename__ = "notification_outbox"
    __table_args__ = (
        Index("notification_pending", "id", postgresql_where=text("processed_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
    )
    issue_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("issues.id", ondelete="CASCADE"),
    )
    kind: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NotificationTrigger(Base):
    __tablename__ = "notification_triggers"

    outbox_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("notification_outbox.id", ondelete="CASCADE"),
        primary_key=True,
    )
    outbox: Mapped[NotificationOutbox] = relationship()
    level: Mapped[str] = mapped_column(Text)
    environment: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[dict[str, str]] = mapped_column(json_type())


class AlertDelivery(Base):
    __tablename__ = "alert_deliveries"
    __table_args__ = (UniqueConstraint("rule_id", "outbox_id", "action_index"),)

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    rule_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("alert_rules.id", ondelete="CASCADE"),
    )
    outbox_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("notification_outbox.id", ondelete="CASCADE"),
    )
    action_index: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict[str, Any]] = mapped_column(json_type())
    status: Mapped[str] = mapped_column(Text, default="pending", server_default=text("'pending'"))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class AlertIncident(Base):
    __tablename__ = "alert_incidents"
    __table_args__ = (
        Index("alert_incidents_project_id", "project_id", "id"),
        Index(
            "alert_incidents_open_target",
            "rule_id",
            text("coalesce(issue_id, 0)"),
            unique=True,
            postgresql_where=text("recovered_at IS NULL"),
            sqlite_where=text("recovered_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE")
    )
    rule_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("alert_rules.id", ondelete="SET NULL"), index=True
    )
    rule_name: Mapped[str] = mapped_column(Text)
    # Snapshot ID, not an FK: removing or merging an issue must not erase its incident history.
    issue_id: Mapped[int | None] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(Text)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    escalation_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evaluation: Mapped[dict[str, Any]] = mapped_column(json_type())

    @property
    def status(self) -> str:
        return "recovered" if self.recovered_at is not None else "open"


class AlertIncidentTransition(Base):
    __tablename__ = "alert_incident_transitions"

    incident_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("alert_incidents.id", ondelete="CASCADE"), primary_key=True
    )
    type: Mapped[str] = mapped_column(Text, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(Text)
    evaluation: Mapped[dict[str, Any]] = mapped_column(json_type())
