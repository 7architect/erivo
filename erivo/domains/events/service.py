import asyncio
from typing import Any, cast
from uuid import UUID

import orjson
import zstandard

from erivo.api.errors import not_found
from erivo.core.db import Database
from erivo.domains.events.models import Attachment, Event
from erivo.domains.events.redaction import redact_event
from erivo.domains.events.repository import EventRepository
from erivo.domains.events.schemas import EventOut
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.issues.access import IssueAccess
from erivo.domains.projects.access import ProjectAccess


class EventService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def list_for_issue(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        organization_ref: str | None,
        limit: int,
    ) -> list[EventOut]:
        async with self._database.session() as session:
            await IssueAccess(session).require(user, issue_id, organization_ref)
            events = await EventRepository(session).list_for_issue(issue_id, limit)
        return [EventOut.from_event(event) for event in events]

    async def issue_event(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        event_ref: str,
        organization_ref: str | None,
    ) -> dict[str, Any]:
        async with self._database.session() as session:
            await IssueAccess(session).require(user, issue_id, organization_ref)
            repository = EventRepository(session)
            if event_ref in ("latest", "oldest"):
                event = await repository.find_for_issue(
                    issue_id,
                    None,
                    latest=event_ref == "latest",
                )
            else:
                try:
                    event_id = UUID(event_ref)
                except ValueError:
                    raise not_found() from None
                event = await repository.find_for_issue(issue_id, event_id, latest=True)
        return await self._detail(event)

    async def project_event(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        event_id: UUID,
    ) -> dict[str, Any]:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            event = await EventRepository(session).find_for_project(
                project.id,
                event_id,
            )
        return await self._detail(event)

    async def _detail(self, event: Event | None) -> dict[str, Any]:
        if event is None:
            raise not_found()
        payload = await asyncio.to_thread(self._decode, event.payload)
        return redact_event(payload | EventOut.from_event(event).model_dump(by_alias=True))

    @staticmethod
    def _decode(payload: bytes) -> dict[str, Any]:
        decompressed = zstandard.ZstdDecompressor().decompress(payload)
        data = cast("dict[str, Any]", orjson.loads(decompressed))
        return data

    async def attachments(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        event_id: UUID,
        stream_id: str | None = None,
    ) -> list[Attachment]:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(user, organization_ref, project_ref)
            return await EventRepository(session).attachments(project.id, event_id, stream_id)
