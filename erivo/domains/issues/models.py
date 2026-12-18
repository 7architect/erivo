from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from erivo.core.db import Base
from erivo.core.types import bigint_pk_type, json_type, uuid_type

IssuePriority = Literal["high", "medium", "low"]
DEFAULT_PRIORITY: IssuePriority = "medium"
TRIAGE_STATE_KEY = "_triage"


class Issue(Base):
    __tablename__ = "issues"
    __table_args__ = (
        UniqueConstraint("project_id", "short_id"),
        Index(
            "issues_project_status_seen",
            "project_id",
            "status",
            text("last_seen DESC"),
            text("id DESC"),
        ),
        Index(
            "issues_title_trgm",
            "title",
            postgresql_using="gin",
            postgresql_ops={"title": "gin_trgm_ops"},
        ),
        Index(
            "issues_culprit_trgm",
            "culprit",
            postgresql_using="gin",
            postgresql_ops={"culprit": "gin_trgm_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
    )
    short_id: Mapped[int] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(Text)
    culprit: Mapped[str] = mapped_column(Text)
    level: Mapped[str] = mapped_column(Text)
    platform: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", json_type())
    status: Mapped[str] = mapped_column(
        Text,
        default="unresolved",
        server_default=text("'unresolved'"),
    )
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    times_seen: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    user_count: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    first_release: Mapped[str | None] = mapped_column(Text)
    last_release: Mapped[str | None] = mapped_column(Text)
    resolved_in_release: Mapped[str | None] = mapped_column(Text)
    assigned_to_user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
    )


class IssueTeamAssignment(Base):
    __tablename__ = "issue_team_assignments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "team_id"],
            ["project_teams.project_id", "project_teams.team_id"],
            ondelete="CASCADE",
        ),
        Index("issue_team_assignments_project_team", "project_id", "team_id"),
    )

    issue_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("issues.id", ondelete="CASCADE"), primary_key=True
    )
    project_id: Mapped[int] = mapped_column(BigInteger)
    team_id: Mapped[int] = mapped_column(BigInteger)


class IssueFingerprint(Base):
    __tablename__ = "issue_fingerprints"

    project_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("projects.id", ondelete="CASCADE"),
        primary_key=True,
    )
    hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    issue_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("issues.id", ondelete="CASCADE"),
    )


class IssueOccurrence(Base):
    __tablename__ = "issue_occurrences"
    __table_args__ = (
        Index("issue_occurrences_issue_timestamp", "issue_id", "timestamp"),
        Index("issue_occurrences_project_received", "project_id", "received_at"),
    )

    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    event_id: Mapped[UUID] = mapped_column(uuid_type(), primary_key=True)
    issue_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("issues.id", ondelete="CASCADE"))
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    level: Mapped[str] = mapped_column(Text)
    platform: Mapped[str] = mapped_column(Text)
    release: Mapped[str | None] = mapped_column(Text)
    environment: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[dict[str, str]] = mapped_column(json_type())


class IssueTagValue(Base):
    __tablename__ = "issue_tag_values"
    __table_args__ = (Index("tag_search", "key", "value", "issue_id"),)

    issue_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("issues.id", ondelete="CASCADE"),
        primary_key=True,
    )
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text, primary_key=True)
    count: Mapped[int] = mapped_column(BigInteger)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IssueStatBucket(Base):
    __tablename__ = "issue_stat_buckets"

    issue_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("issues.id", ondelete="CASCADE"),
        primary_key=True,
    )
    bucket: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    count: Mapped[int] = mapped_column(BigInteger)


class IssueView(Base):
    __tablename__ = "issue_views"
    __table_args__ = (Index("issue_views_org", "organization_id", "name"),)

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="CASCADE"),
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
    )
    name: Mapped[str] = mapped_column(Text)
    query: Mapped[str] = mapped_column(Text)
    sort: Mapped[str] = mapped_column(Text, default="date", server_default=text("'date'"))
    period: Mapped[str | None] = mapped_column(Text)
    project_slug: Mapped[str | None] = mapped_column(Text)
    filters: Mapped["IssueViewFilters | None"] = relationship(
        lazy="selectin", cascade="all, delete-orphan", passive_deletes=True
    )
    shared: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    @property
    def project_slugs(self) -> list[str]:
        if self.filters is not None:
            return self.filters.project_slugs
        return [self.project_slug] if self.project_slug else []

    @property
    def environments(self) -> list[str]:
        return self.filters.environments if self.filters is not None else []


class IssueViewFilters(Base):
    __tablename__ = "issue_view_filters"

    view_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("issue_views.id", ondelete="CASCADE"), primary_key=True
    )
    project_slugs: Mapped[list[str]] = mapped_column(json_type())
    environments: Mapped[list[str]] = mapped_column(json_type())


class IssueComment(Base):
    __tablename__ = "issue_comments"
    __table_args__ = (Index("issue_comments_issue_created", "issue_id", "created_at"),)

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    issue_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("issues.id", ondelete="CASCADE"),
    )
    user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
    )
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
