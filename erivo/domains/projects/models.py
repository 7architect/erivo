from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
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
from erivo.core.types import bigint_pk_type, json_type


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("organization_id", "slug"),)

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="CASCADE"),
    )
    slug: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    platform: Mapped[str | None] = mapped_column(Text)
    issue_counter: Mapped[int] = mapped_column(
        BigInteger,
        default=0,
        server_default=text("0"),
    )
    retention_days: Mapped[int | None] = mapped_column(Integer)
    settings: Mapped[dict[str, Any]] = mapped_column(
        json_type(),
        default=dict,
        server_default=text("'{}'"),
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class ProjectKey(Base):
    __tablename__ = "project_keys"

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
    )
    public_key: Mapped[str] = mapped_column(Text, unique=True)
    label: Mapped[str] = mapped_column(Text, default="Default", server_default=text("'Default'"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    rate_limit_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    rate_limit_window: Mapped[int] = mapped_column(Integer, default=60, server_default=text("60"))


class OwnershipRule(Base):
    __tablename__ = "ownership_rules"
    __table_args__ = (Index("ownership_rules_project", "project_id", "id"),)

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
    )
    matcher: Mapped[str] = mapped_column(Text)
    pattern: Mapped[str] = mapped_column(Text)
    assignee_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class ProjectTeam(Base):
    __tablename__ = "project_teams"

    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
        primary_key=True,
    )
    team_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("teams.id", ondelete="CASCADE"),
        primary_key=True,
    )


class ExtendedOwnershipRule(Base):
    __tablename__ = "extended_ownership_rules"
    __table_args__ = (
        CheckConstraint("(assignee_user_id IS NULL) <> (assignee_team_id IS NULL)"),
        Index("extended_ownership_rules_project", "project_id", "source", "position", "id"),
    )

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE")
    )
    matcher: Mapped[str] = mapped_column(Text)
    pattern: Mapped[str] = mapped_column(Text)
    assignee_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE")
    )
    assignee_team_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("teams.id", ondelete="CASCADE")
    )
    is_active: Mapped[bool] = mapped_column(Boolean)
    source: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int | None] = mapped_column(Integer)
