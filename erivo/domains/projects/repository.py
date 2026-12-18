from collections.abc import Iterable
from typing import Any

from sqlalchemy import (
    ColumnElement,
    SQLColumnExpression,
    String,
    cast,
    delete,
    exists,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.sql import is_sqlite
from erivo.domains.alerts.models import NotificationOutbox, NotificationTrigger
from erivo.domains.issues.models import Issue, IssueOccurrence, IssueTagValue
from erivo.domains.projects.models import OwnershipRule, Project, ProjectKey


def legacy_event_fallback_allowed(
    project_id: SQLColumnExpression[int] | int,
) -> ColumnElement[bool]:
    # Compare JSON representations, not unquoted strings: e.g. "false" is truthy
    # in the scrubber, whereas boolean false is represented as 0 by SQLite.
    scrub = Project.settings["scrub"]
    return (
        exists()
        .where(
            Project.id == project_id,
            func.coalesce(cast(scrub["deny_keys"], String), "null").in_(("null", "[]")),
            func.coalesce(cast(scrub["ip"], String), "null").in_(("null", "false", "0")),
            func.coalesce(cast(scrub["email"], String), "null").in_(("null", "false", "0")),
        )
        .correlate_except(Project)
    )


class ProjectRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_for_organization(self, organization_id: int) -> list[Project]:
        statement = (
            select(Project).where(Project.organization_id == organization_id).order_by(Project.id)
        )
        return list((await self._session.scalars(statement)).all())

    async def find_by_ref(self, organization_id: int, reference: str) -> Project | None:
        statement = select(Project).where(
            Project.organization_id == organization_id,
            or_(
                Project.slug == reference,
                cast(Project.id, String) == reference,
            ),
        )
        return await self._session.scalar(statement)

    async def settings_for(self, project_ids: Iterable[int]) -> dict[int, dict[str, Any]]:
        ids = sorted(set(project_ids))
        if not ids:
            return {}
        statement = select(Project.id, Project.settings).where(Project.id.in_(ids))
        rows = (await self._session.execute(statement)).all()
        return {row[0]: dict(row[1] or {}) for row in rows}

    async def lock_many(self, project_ids: Iterable[int]) -> dict[int, Project]:
        ids = sorted(set(project_ids))
        if not ids:
            return {}
        if is_sqlite(self._session):
            # SQLite ignores FOR UPDATE; take its write lock before reading settings.
            statement = (
                update(Project)
                .where(Project.id.in_(ids))
                .values(issue_counter=Project.issue_counter)
                .returning(Project)
            )
        else:
            statement = (
                select(Project).where(Project.id.in_(ids)).order_by(Project.id).with_for_update()
            )
        projects = (
            await self._session.scalars(statement.execution_options(populate_existing=True))
        ).all()
        return {project.id: project for project in projects}

    async def create(
        self,
        organization_id: int,
        name: str,
        slug: str,
        platform: str | None,
    ) -> Project:
        project = Project(
            organization_id=organization_id,
            name=name,
            slug=slug,
            platform=platform,
        )
        self._session.add(project)
        await self._session.flush()
        return project

    async def update(
        self,
        project_id: int,
        *,
        name: str | None,
        platform: str | None,
        settings: dict[str, Any] | None,
        is_active: bool | None,
        retention_days: int | None,
        clear_retention: bool = False,
    ) -> Project | None:
        values: dict[str, Any] = {}
        if name is not None:
            values["name"] = name
        if platform is not None:
            values["platform"] = platform
        if settings is not None:
            project = (await self.lock_many([project_id])).get(project_id)
            if project is None:
                return None
            if project.settings.get("scrub") != settings.get("scrub"):
                # Preserve fact identity and frequency counts, but discard old
                # event dimensions and issue tags without rewriting sampled payloads.
                await self._session.execute(
                    update(IssueOccurrence)
                    .where(IssueOccurrence.project_id == project_id)
                    .values(tags={}, release=None, environment=None)
                    .execution_options(synchronize_session=False)
                )
                await self._session.execute(
                    delete(IssueTagValue)
                    .where(
                        IssueTagValue.issue_id.in_(
                            select(Issue.id).where(Issue.project_id == project_id)
                        )
                    )
                    .execution_options(synchronize_session=False)
                )
                await self._session.execute(
                    delete(NotificationTrigger)
                    .where(
                        exists().where(
                            NotificationOutbox.id == NotificationTrigger.outbox_id,
                            NotificationOutbox.project_id == project_id,
                        )
                    )
                    .execution_options(synchronize_session=False)
                )
            values["settings"] = settings
        if is_active is not None:
            values["is_active"] = is_active
        if retention_days is not None or clear_retention:
            values["retention_days"] = retention_days
        if not values:
            return await self._session.get(Project, project_id)
        statement = (
            update(Project).where(Project.id == project_id).values(**values).returning(Project)
        )
        return await self._session.scalar(statement)

    async def delete(self, project_id: int) -> None:
        await self._session.execute(delete(Project).where(Project.id == project_id))

    async def next_issue_counter(self, project_id: int) -> int:
        statement = (
            update(Project)
            .where(Project.id == project_id)
            .values(issue_counter=Project.issue_counter + 1)
            .returning(Project.issue_counter)
        )
        counter = await self._session.scalar(statement)
        if counter is None:
            raise LookupError("project not found")
        return counter

    async def list_keys(self, project_id: int) -> list[ProjectKey]:
        statement = (
            select(ProjectKey).where(ProjectKey.project_id == project_id).order_by(ProjectKey.id)
        )
        return list((await self._session.scalars(statement)).all())

    async def create_key(
        self,
        project_id: int,
        public_key: str,
        label: str,
        is_active: bool,
        rate_limit_count: int,
        rate_limit_window: int,
    ) -> ProjectKey:
        key = ProjectKey(
            project_id=project_id,
            public_key=public_key,
            label=label,
            is_active=is_active,
            rate_limit_count=rate_limit_count,
            rate_limit_window=rate_limit_window,
        )
        self._session.add(key)
        await self._session.flush()
        return key

    async def update_key(
        self,
        project_id: int,
        key_id: int,
        *,
        label: str,
        is_active: bool,
        rate_limit_count: int,
        rate_limit_window: int,
    ) -> ProjectKey | None:
        statement = (
            update(ProjectKey)
            .where(ProjectKey.id == key_id, ProjectKey.project_id == project_id)
            .values(
                label=label,
                is_active=is_active,
                rate_limit_count=rate_limit_count,
                rate_limit_window=rate_limit_window,
            )
            .returning(ProjectKey)
        )
        return await self._session.scalar(statement)

    async def delete_key(self, project_id: int, key_id: int) -> None:
        statement = delete(ProjectKey).where(
            ProjectKey.project_id == project_id,
            ProjectKey.id == key_id,
        )
        await self._session.execute(statement)

    async def list_ownership(self, project_id: int) -> list[OwnershipRule]:
        statement = (
            select(OwnershipRule)
            .where(OwnershipRule.project_id == project_id)
            .order_by(OwnershipRule.id)
        )
        return list((await self._session.scalars(statement)).all())

    async def create_ownership(self, values: dict[str, Any]) -> OwnershipRule:
        rule = OwnershipRule(**values)
        self._session.add(rule)
        await self._session.flush()
        return rule

    async def find_ownership(self, rule_id: int) -> OwnershipRule | None:
        return await self._session.get(OwnershipRule, rule_id)

    async def delete_ownership(self, rule: OwnershipRule) -> None:
        await self._session.delete(rule)
        await self._session.flush()

    async def find_key(self, project_id: int, public_key: str) -> tuple[Project, ProjectKey] | None:
        statement = (
            select(Project, ProjectKey)
            .join(ProjectKey, ProjectKey.project_id == Project.id)
            .where(Project.id == project_id, ProjectKey.public_key == public_key)
        )
        row = (await self._session.execute(statement)).first()
        if row is None:
            return None
        project = row[0]
        key = row[1]
        return project, key
