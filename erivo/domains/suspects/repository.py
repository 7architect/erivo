from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.domains.projects.models import ExtendedOwnershipRule, Project
from erivo.domains.releases.models import Release, ReleaseProject

# The configured repository has one CODEOWNERS import slot per project.
CODEOWNERS_SOURCE = "suspects:CODEOWNERS"


class SuspectsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def project(self, project_id: int) -> Project | None:
        return await self._session.get(Project, project_id)

    async def releases(
        self, project_id: int, version: str
    ) -> tuple[Release | None, Release | None]:
        query = (
            select(Release)
            .join(ReleaseProject, Release.id == ReleaseProject.release_id)
            .where(ReleaseProject.project_id == project_id)
        )
        current = await self._session.scalar(query.where(Release.version == version))
        if current is None:
            return None, None
        date = func.coalesce(Release.date_released, Release.date_created)
        previous_date: datetime = current.date_released or current.date_created
        previous = await self._session.scalar(
            query.where(date < previous_date).order_by(date.desc(), Release.id.desc()).limit(1)
        )
        return current, previous

    async def managed_rules(
        self, project_id: int, *, lock: bool = False
    ) -> list[ExtendedOwnershipRule]:
        query = (
            select(ExtendedOwnershipRule)
            .where(
                ExtendedOwnershipRule.project_id == project_id,
                ExtendedOwnershipRule.source == CODEOWNERS_SOURCE,
                ExtendedOwnershipRule.is_active.is_(True),
            )
            .order_by(ExtendedOwnershipRule.position, ExtendedOwnershipRule.id)
        )
        if lock:
            query = query.with_for_update()
        return list(await self._session.scalars(query))
