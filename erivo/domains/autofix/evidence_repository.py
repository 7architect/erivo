from sqlalchemy import Row, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.domains.autofix.models import AutoFixRun
from erivo.domains.events.models import Event
from erivo.domains.investigation.evidence import MAX_EVENT_BYTES
from erivo.domains.projects.models import Project
from erivo.domains.releases.models import Release, ReleaseProject


class EvidenceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def event(self, run: AutoFixRun) -> Row[Project, str | None, bytes] | None:
        return (
            await self._session.execute(
                select(Project, Event.release, Event.payload)
                .join(Event, Event.project_id == Project.id)
                .where(
                    Project.id == run.project_id,
                    Event.issue_id == run.issue_id,
                    Event.event_id == run.event_id,
                    func.length(Event.payload) <= MAX_EVENT_BYTES,
                )
                .order_by(Event.received_at.desc())
                .limit(1)
            )
        ).one_or_none()

    async def release_ref(self, project: Project, version: str) -> str | None:
        return await self._session.scalar(
            select(Release.ref)
            .join(ReleaseProject)
            .where(
                ReleaseProject.project_id == project.id,
                Release.organization_id == project.organization_id,
                Release.version == version,
            )
        )
