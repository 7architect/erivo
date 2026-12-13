from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.domains.events.models import Attachment, Event


class EventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_for_issue(self, issue_id: int, limit: int) -> list[Event]:
        statement = (
            select(Event)
            .where(Event.issue_id == issue_id)
            .order_by(Event.received_at.desc(), Event.event_id.desc())
            .limit(limit)
        )
        return list((await self._session.scalars(statement)).all())

    async def find_for_issue(
        self,
        issue_id: int,
        event_id: UUID | None,
        *,
        latest: bool = False,
    ) -> Event | None:
        statement = select(Event).where(Event.issue_id == issue_id)
        if event_id is not None:
            statement = statement.where(Event.event_id == event_id)
        order = Event.received_at.desc() if latest else Event.received_at.asc()
        return await self._session.scalar(statement.order_by(order).limit(1))

    async def find_for_project(self, project_id: int, event_id: UUID) -> Event | None:
        statement = (
            select(Event)
            .where(Event.project_id == project_id, Event.event_id == event_id)
            .order_by(Event.received_at.desc())
            .limit(1)
        )
        return await self._session.scalar(statement)

    async def attachments(
        self, project_id: int, event_id: UUID, stream_id: str | None
    ) -> list[Attachment]:
        statement = select(Attachment).where(
            Attachment.project_id == project_id, Attachment.event_id == event_id
        )
        if stream_id is not None:
            statement = statement.where(Attachment.stream_id == stream_id)
        return list((await self._session.scalars(statement.order_by(Attachment.stream_id))).all())
