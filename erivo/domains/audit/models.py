from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Text
from sqlalchemy.orm import Mapped, mapped_column

from erivo.core.db import Base
from erivo.core.types import bigint_pk_type, json_type

MAX_ID = 2**63 - 1


class AuditEvent(StrEnum):
    ORGANIZATION_CREATED = "organization.created"
    ORGANIZATION_UPDATED = "organization.updated"
    MEMBER_INVITED = "member.invited"
    INVITATION_ACCEPTED = "invitation.accepted"
    MEMBER_ROLE_UPDATED = "member.role_updated"
    MEMBER_REMOVED = "member.removed"
    TEAM_CREATED = "team.created"
    TEAM_UPDATED = "team.updated"
    TEAM_DELETED = "team.deleted"
    TEAM_MEMBER_ADDED = "team.member_added"
    TEAM_MEMBER_REMOVED = "team.member_removed"
    PROJECT_TEAM_ADDED = "project.team_added"
    PROJECT_TEAM_REMOVED = "project.team_removed"
    PROJECT_PRIVACY_UPDATED = "project.privacy_updated"
    PROJECT_CREATED = "project.created"
    PROJECT_UPDATED = "project.updated"
    PROJECT_DELETED = "project.deleted"
    KEY_CREATED = "key.created"
    KEY_UPDATED = "key.updated"
    KEY_DELETED = "key.deleted"
    OWNERSHIP_CREATED = "ownership.created"
    OWNERSHIP_DELETED = "ownership.deleted"
    ALERT_CREATED = "alert.created"
    ALERT_UPDATED = "alert.updated"
    ALERT_DELETED = "alert.deleted"


class AuditField(StrEnum):
    NAME = "name"
    SLUG = "slug"
    SETTINGS = "settings"
    PLATFORM = "platform"
    IS_ACTIVE = "is_active"
    RETENTION_DAYS = "retention_days"


class AuditEntry(Base):
    __tablename__ = "audit_entries"
    __table_args__ = (
        Index("audit_entries_org_id", "organization_id", "id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(bigint_pk_type(), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("organizations.id", ondelete="CASCADE"),
    )
    # Historical identifiers, not foreign keys: deletion of a target is itself auditable.
    actor_id: Mapped[int] = mapped_column(BigInteger)
    target_id: Mapped[int] = mapped_column(BigInteger)
    project_id: Mapped[int | None] = mapped_column(BigInteger)
    event: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    detail: Mapped[dict[str, Any]] = mapped_column(json_type())
