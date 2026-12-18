from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.api.pagination import Cursor
from erivo.domains.audit.models import AuditEntry, AuditEvent, AuditField
from erivo.domains.identity.entities import AuthenticatedUser


class AuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def record(
        self,
        user: AuthenticatedUser,
        organization_id: int,
        event: AuditEvent,
        target_id: int,
        *,
        project_id: int | None = None,
        fields: tuple[AuditField, ...] = (),
        role: str | None = None,
        member_id: int | None = None,
        is_private: bool | None = None,
    ) -> None:
        # Never pass request/ORM data through to the journal. Only registered field names,
        # fixed role values, identifiers and a privacy flag can enter the excerpt.
        detail: dict[str, Any] = {}
        if fields:
            detail["fields"] = [AuditField(field).value for field in fields]
        if role in ("owner", "manager", "member"):
            detail["role"] = role
        if member_id is not None:
            detail["member_id"] = member_id
        if is_private is not None:
            detail["is_private"] = is_private
        self._session.add(
            AuditEntry(
                organization_id=organization_id,
                actor_id=user.id,
                event=AuditEvent(event).value,
                target_id=target_id,
                project_id=project_id,
                created_at=datetime.now(UTC),
                detail=detail,
            )
        )

    async def list_entries(
        self,
        organization_id: int,
        *,
        event: AuditEvent | None,
        actor: int | None,
        start: datetime | None,
        end: datetime | None,
        cursor: Cursor[int] | None,
        limit: int,
    ) -> list[AuditEntry]:
        statement = select(AuditEntry).where(AuditEntry.organization_id == organization_id)
        if event is not None:
            statement = statement.where(AuditEntry.event == event.value)
        if actor is not None:
            statement = statement.where(AuditEntry.actor_id == actor)
        if start is not None:
            statement = statement.where(AuditEntry.created_at >= start)
        if end is not None:
            statement = statement.where(AuditEntry.created_at <= end)
        if cursor is not None and cursor.previous:
            statement = statement.where(AuditEntry.id > cursor.identifier).order_by(AuditEntry.id)
        else:
            if cursor is not None:
                statement = statement.where(AuditEntry.id < cursor.identifier)
            statement = statement.order_by(AuditEntry.id.desc())
        return list((await self._session.scalars(statement.limit(limit + 1))).all())
