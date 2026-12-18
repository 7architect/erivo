from datetime import UTC, datetime

from erivo.api.errors import DomainError
from erivo.api.pagination import decode, encode
from erivo.core.db import Database
from erivo.domains.audit.models import MAX_ID, AuditEvent
from erivo.domains.audit.repository import AuditRepository
from erivo.domains.audit.schemas import AuditLog, AuditRow
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.organizations.access import OrganizationAccess


class AuditService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def list_entries(
        self,
        user: AuthenticatedUser,
        org: str,
        *,
        event: AuditEvent | None = None,
        actor: int | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> tuple[AuditLog, str | None, str | None]:
        user.require_scope("org:write", "org:admin")
        if start is not None and end is not None and start > end:
            raise DomainError(400, "invalid_period", "Start must not be after end")
        position = decode(cursor, int) if cursor is not None else None
        if position is not None and not 1 <= position.identifier <= MAX_ID:
            raise DomainError(400, "invalid_cursor", "Invalid cursor")

        async with self._database.session() as session:
            access = await OrganizationAccess(session).require(user, org, write=True)
            entries = await AuditRepository(session).list_entries(
                access.organization.id,
                event=event,
                actor=actor,
                start=start.astimezone(UTC) if start is not None else None,
                end=end.astimezone(UTC) if end is not None else None,
                cursor=position,
                limit=limit,
            )

        more = len(entries) > limit
        entries = entries[:limit]
        backwards = position is not None and position.previous
        if backwards:
            entries.reverse()
        previous = next_cursor = None
        if entries:
            if (backwards and more) or (not backwards and position is not None):
                previous = encode(0, entries[0].id, previous=True)
            if backwards or more:
                next_cursor = encode(0, entries[-1].id)
        return (
            AuditLog(
                rows=[AuditRow.model_validate(entry) for entry in entries], options=list(AuditEvent)
            ),
            previous,
            next_cursor,
        )
