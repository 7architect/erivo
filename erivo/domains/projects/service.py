from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from redis.asyncio import Redis

from erivo.api.errors import not_found
from erivo.core.db import Database
from erivo.domains.audit.models import AuditEvent, AuditField
from erivo.domains.audit.repository import AuditRepository
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.ingest.auth import ProjectKey, ProjectKeyCache
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.projects.models import Project
from erivo.domains.projects.models import ProjectKey as ProjectKeyModel
from erivo.domains.projects.ownership import OwnershipRepository
from erivo.domains.projects.repository import ProjectRepository
from erivo.domains.projects.schemas import OwnershipIn, OwnershipOut
from erivo.domains.projects.vcs import CommitInfo, VcsService
from erivo.domains.projects.visibility import project_scope


class ProjectKeyLoader:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def __call__(self, project_id: int, public_key: str) -> ProjectKey | None:
        async with self._database.session() as session:
            row = await ProjectRepository(session).find_key(project_id, public_key)
        if row is None:
            return None
        project, key = row
        return ProjectKey(
            project_id=project.id,
            active=project.is_active and key.is_active,
            count=key.rate_limit_count,
            window=key.rate_limit_window,
            settings=project.settings,
        )


class ProjectService:
    def __init__(
        self,
        database: Database,
        redis: Redis,
        key_cache: ProjectKeyCache,
        vcs: VcsService,
    ) -> None:
        self._database = database
        self._redis = redis
        self._key_cache = key_cache
        self._vcs = vcs

    async def list_projects(self, user: AuthenticatedUser, organization_ref: str) -> list[Project]:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            return await ProjectRepository(session).list_for_organization(
                project_scope(user, organization.organization.id)
            )

    async def list_ownership(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
    ) -> list[OwnershipOut]:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            return await OwnershipRepository(session).list_rules(project.id)

    async def create_ownership(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        body: OwnershipIn,
    ) -> OwnershipOut:
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
                write=True,
            )
            rule = await OwnershipRepository(session).create_manual(project.id, body)
            AuditRepository(session).record(
                user,
                project.organization_id,
                AuditEvent.OWNERSHIP_CREATED,
                rule.id,
                project_id=project.id,
            )
            return rule

    async def delete_ownership(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        rule_id: int,
    ) -> None:
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
                write=True,
            )
            await OwnershipRepository(session).delete_rule(project.id, rule_id)
            AuditRepository(session).record(
                user,
                project.organization_id,
                AuditEvent.OWNERSHIP_DELETED,
                rule_id,
                project_id=project.id,
            )

    async def create(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        *,
        name: str,
        slug: str,
        platform: str | None,
    ) -> tuple[Project, ProjectKeyModel]:
        async with self._database.transaction() as session:
            organization = await OrganizationAccess(session).require(
                user,
                organization_ref,
                write=True,
            )
            repository = ProjectRepository(session)
            project = await repository.create(
                organization.organization.id,
                name,
                slug,
                platform,
            )
            key = await repository.create_key(
                project_id=project.id,
                public_key=uuid4().hex,
                label="Default",
                is_active=True,
                rate_limit_count=0,
                rate_limit_window=60,
            )
            audit = AuditRepository(session)
            audit.record(
                user,
                project.organization_id,
                AuditEvent.PROJECT_CREATED,
                project.id,
                project_id=project.id,
            )
            audit.record(
                user,
                project.organization_id,
                AuditEvent.KEY_CREATED,
                key.id,
                project_id=project.id,
            )
        await self._invalidate(project.id)
        return project, key

    async def get(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
    ) -> Project:
        async with self._database.session() as session:
            return await ProjectAccess(session).require(user, organization_ref, project_ref)

    async def update(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        *,
        name: str | None,
        platform: str | None,
        settings: dict[str, Any] | None,
        is_active: bool | None,
        retention_days: int | None,
        clear_retention: bool = False,
    ) -> Project:
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
                write=True,
            )
            updated = await ProjectRepository(session).update(
                project.id,
                name=name,
                platform=platform,
                settings=settings,
                is_active=is_active,
                retention_days=retention_days,
                clear_retention=clear_retention,
            )
            if updated is None:
                raise not_found()
            fields = tuple(
                field
                for field, supplied in (
                    (AuditField.NAME, name is not None),
                    (AuditField.PLATFORM, platform is not None),
                    (AuditField.SETTINGS, settings is not None),
                    (AuditField.IS_ACTIVE, is_active is not None),
                    (AuditField.RETENTION_DAYS, retention_days is not None or clear_retention),
                )
                if supplied
            )
            if fields:
                AuditRepository(session).record(
                    user,
                    project.organization_id,
                    AuditEvent.PROJECT_UPDATED,
                    project.id,
                    project_id=project.id,
                    fields=fields,
                )
        await self._invalidate(project.id)
        return updated

    async def delete(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
    ) -> None:
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
                write=True,
            )
            if await ProjectRepository(session).delete(project.id):
                AuditRepository(session).record(
                    user,
                    project.organization_id,
                    AuditEvent.PROJECT_DELETED,
                    project.id,
                    project_id=project.id,
                )
        await self._invalidate(project.id)

    async def list_keys(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
    ) -> list[ProjectKeyModel]:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(user, organization_ref, project_ref)
            return await ProjectRepository(session).list_keys(project.id)

    async def create_key(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        *,
        label: str,
        is_active: bool,
        rate_limit_count: int,
        rate_limit_window: int,
    ) -> ProjectKeyModel:
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
                write=True,
            )
            key = await ProjectRepository(session).create_key(
                project_id=project.id,
                public_key=uuid4().hex,
                label=label,
                is_active=is_active,
                rate_limit_count=rate_limit_count,
                rate_limit_window=rate_limit_window,
            )
            AuditRepository(session).record(
                user,
                project.organization_id,
                AuditEvent.KEY_CREATED,
                key.id,
                project_id=project.id,
            )
        await self._invalidate(project.id)
        return key

    async def update_key(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        key_id: int,
        *,
        label: str,
        is_active: bool,
        rate_limit_count: int,
        rate_limit_window: int,
    ) -> ProjectKeyModel:
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
                write=True,
            )
            key = await ProjectRepository(session).update_key(
                project_id=project.id,
                key_id=key_id,
                label=label,
                is_active=is_active,
                rate_limit_count=rate_limit_count,
                rate_limit_window=rate_limit_window,
            )
            if key is None:
                raise not_found()
            AuditRepository(session).record(
                user,
                project.organization_id,
                AuditEvent.KEY_UPDATED,
                key.id,
                project_id=project.id,
            )
        await self._invalidate(project.id)
        return key

    async def delete_key(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        key_id: int,
    ) -> None:
        async with self._database.transaction() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
                write=True,
            )
            if await ProjectRepository(session).delete_key(project.id, key_id):
                AuditRepository(session).record(
                    user,
                    project.organization_id,
                    AuditEvent.KEY_DELETED,
                    key_id,
                    project_id=project.id,
                )
        await self._invalidate(project.id)

    def dsn(self, public_url: str, project_id: int, public_key: str) -> str:
        parts = urlsplit(public_url)
        path = parts.path.rstrip("/") + f"/{project_id}"
        return urlunsplit((parts.scheme, f"{public_key}@{parts.netloc}", path, "", ""))

    async def commit_info(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        project_ref: str,
        ref: str,
    ) -> CommitInfo:
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(
                user,
                organization_ref,
                project_ref,
            )
            return await self._vcs.commit(project, ref)

    async def _invalidate(self, project_id: int) -> None:
        self._key_cache.invalidate(project_id)
        await self._redis.publish("project:invalidate", str(project_id))
