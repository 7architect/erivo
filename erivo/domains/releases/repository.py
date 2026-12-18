from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, literal, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.sql import insert_for, is_sqlite
from erivo.domains.projects.models import Project
from erivo.domains.releases.models import (
    ArtifactBundle,
    DebugFile,
    FileBlob,
    Release,
    ReleaseFile,
    ReleaseProject,
)
from erivo.domains.telemetry.models import Session, SessionAggregate


class ReleaseRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def debug_files(self, project_id: int, debug_ids: list[str]) -> list[DebugFile]:
        if not debug_ids:
            return []
        statement = select(DebugFile).where(
            DebugFile.project_id == project_id,
            DebugFile.debug_id.in_(debug_ids),
        )
        return list((await self._session.scalars(statement)).all())

    async def all_debug_files(self, project_id: int) -> list[DebugFile]:
        statement = (
            select(DebugFile)
            .where(DebugFile.project_id == project_id)
            .order_by(DebugFile.created_at.desc())
        )
        return list((await self._session.scalars(statement)).all())

    async def find_debug_file(self, project_id: int, file_id: int) -> DebugFile | None:
        statement = select(DebugFile).where(
            DebugFile.project_id == project_id,
            DebugFile.id == file_id,
        )
        return await self._session.scalar(statement)

    async def delete_debug_file(self, file: DebugFile) -> None:
        await self._session.delete(file)
        await self._session.flush()

    async def find(self, organization_id: int, version: str) -> Release | None:
        statement = select(Release).where(
            Release.organization_id == organization_id,
            Release.version == version,
        )
        return await self._session.scalar(statement)

    async def list_releases(self, organization_id: int, limit: int = 100) -> list[Release]:
        statement = (
            select(Release)
            .where(Release.organization_id == organization_id)
            .order_by(Release.date_created.desc())
            .limit(limit)
        )
        return list((await self._session.scalars(statement)).all())

    async def create(
        self,
        organization_id: int,
        version: str,
        ref: str | None,
        date_released: datetime | None,
    ) -> Release:
        statement = (
            insert_for(self._session, Release)
            .values(
                organization_id=organization_id,
                version=version,
                ref=ref,
                date_released=date_released,
            )
            .on_conflict_do_nothing()
            .returning(Release)
        )
        release = await self._session.scalar(statement)
        if release is not None:
            return release
        existing = await self.find(organization_id, version)
        if existing is None:
            raise LookupError("release not found")
        return existing

    async def update(
        self,
        organization_id: int,
        version: str,
        *,
        ref: str | None,
        date_released: datetime | None,
    ) -> Release | None:
        values: dict[str, Any] = {}
        if ref is not None:
            values["ref"] = ref
        if date_released is not None:
            values["date_released"] = date_released
        statement = select(Release).where(
            Release.organization_id == organization_id,
            Release.version == version,
        )
        release = await self._session.scalar(statement)
        if release is None:
            return None
        if values:
            await self._session.execute(
                update(Release).where(Release.id == release.id).values(**values)
            )
            await self._session.refresh(release)
        return release

    async def projects(self, release_id: int) -> list[Project]:
        statement = (
            select(Project)
            .join(ReleaseProject, ReleaseProject.project_id == Project.id)
            .where(ReleaseProject.release_id == release_id)
            .order_by(Project.id)
        )
        return list((await self._session.scalars(statement)).all())

    async def session_counts(self, project_id: int, version: str) -> tuple[int, int, int, int, int]:
        from erivo.domains.pipeline.scrub import FILTERED

        crashed = Session.status == "crashed"
        known_user = func.nullif(func.nullif(Session.did, ""), FILTERED).distinct()
        # SQLite's integer SUM can overflow even with individually valid SDK counters.
        sqlite = is_sqlite(self._session)
        errors = func.total(Session.errors) if sqlite else func.sum(Session.errors)
        sid_type = (
            func.json_type(Session.payload, "$.sid")
            if sqlite
            else func.jsonb_typeof(Session.payload["sid"])
        )
        statement = select(
            func.count(),
            func.count().filter(crashed),
            func.count(known_user),
            func.count(known_user).filter(crashed),
            func.coalesce(errors.filter(Session.errors > 0), 0),
        ).where(
            Session.project_id == project_id,
            Session.release == version,
            Session.status.in_(("ok", "exited", "crashed", "abnormal")),
            # Older ingestion could generate a SID for payloads that had none.
            sid_type == ("text" if sqlite else "string"),
            Session.payload["sid"].as_string() == Session.sid,
        )
        sessions, crashed_sessions, users, crashed_users, error_count = (
            await self._session.execute(statement)
        ).one()
        return sessions, crashed_sessions, users, crashed_users, int(error_count)

    async def aggregate_session_counts(self, project_id: int, version: str) -> tuple[int, int]:
        row = SessionAggregate
        total = row.exited + row.errored + row.abnormal + row.unhandled + row.crashed
        statement = select(
            func.coalesce(func.sum(total), 0),
            func.coalesce(func.sum(row.crashed), 0),
        ).where(row.project_id == project_id, row.release == version)
        sessions, crashed = (await self._session.execute(statement)).one()
        return int(sessions), int(crashed)

    async def set_projects(
        self,
        release_id: int,
        organization_id: int,
        slugs: list[str],
    ) -> None:
        if not slugs:
            return
        statement = (
            insert_for(self._session, ReleaseProject)
            .from_select(
                ["release_id", "project_id"],
                select(literal(release_id), Project.id).where(
                    Project.organization_id == organization_id,
                    Project.slug.in_(slugs),
                ),
            )
            .on_conflict_do_nothing()
        )
        await self._session.execute(statement)

    async def files(self, release_id: int) -> list[ReleaseFile]:
        statement = (
            select(ReleaseFile).where(ReleaseFile.release_id == release_id).order_by(ReleaseFile.id)
        )
        return list((await self._session.scalars(statement)).all())

    async def upsert_file(
        self,
        organization_id: int,
        release_id: int | None,
        debug_id: str | None,
        name: str,
        dist: str,
        sha1: str,
        headers: dict[str, Any],
    ) -> ReleaseFile:
        statement = (
            insert_for(self._session, ReleaseFile)
            .values(
                organization_id=organization_id,
                release_id=release_id,
                debug_id=debug_id,
                name=name,
                dist=dist,
                sha1=sha1,
                headers=headers,
            )
            .on_conflict_do_update(
                index_elements=[
                    ReleaseFile.organization_id,
                    ReleaseFile.release_id,
                    ReleaseFile.debug_id,
                    ReleaseFile.name,
                    ReleaseFile.dist,
                ],
                set_={"sha1": sha1, "headers": headers},
            )
            .returning(ReleaseFile)
        )
        row = await self._session.scalar(statement)
        if row is None:
            raise RuntimeError("release file was not saved")
        return row

    async def find_blobs(self, organization_id: int, shas: list[str]) -> list[FileBlob]:
        if not shas:
            return []
        statement = select(FileBlob).where(
            FileBlob.organization_id == organization_id,
            FileBlob.sha1.in_(shas),
        )
        return list((await self._session.scalars(statement)).all())

    async def upsert_blob(
        self,
        organization_id: int,
        sha1: str,
        size: int,
        storage_key: str,
    ) -> None:
        statement = (
            insert_for(self._session, FileBlob)
            .values(
                organization_id=organization_id,
                sha1=sha1,
                size=size,
                storage_key=storage_key,
            )
            .on_conflict_do_nothing()
        )
        await self._session.execute(statement)

    async def artifact_state(self, organization_id: int, checksum: str) -> str | None:
        statement = select(ArtifactBundle.state).where(
            ArtifactBundle.organization_id == organization_id,
            ArtifactBundle.checksum == checksum,
        )
        return await self._session.scalar(statement)

    async def mark_artifact(self, organization_id: int, checksum: str) -> None:
        statement = (
            insert_for(self._session, ArtifactBundle)
            .values(organization_id=organization_id, checksum=checksum, state="ok")
            .on_conflict_do_nothing()
        )
        await self._session.execute(statement)

    async def clear_artifact(self, organization_id: int, checksum: str) -> None:
        await self._session.execute(
            delete(ArtifactBundle).where(
                ArtifactBundle.organization_id == organization_id,
                ArtifactBundle.checksum == checksum,
            )
        )

    async def symbolication_files(
        self,
        project_id: int,
        debug_ids: list[str],
        release: str | None,
        dist: str,
    ) -> list[tuple[ReleaseFile, str]]:
        statement = (
            select(ReleaseFile, FileBlob.storage_key)
            .join(
                FileBlob,
                (FileBlob.organization_id == ReleaseFile.organization_id)
                & (FileBlob.sha1 == ReleaseFile.sha1),
            )
            .join(Project, Project.organization_id == ReleaseFile.organization_id)
            .outerjoin(Release, Release.id == ReleaseFile.release_id)
            .where(
                Project.id == project_id,
                or_(
                    ReleaseFile.debug_id.in_(debug_ids),
                    Release.version == release,
                ),
                or_(ReleaseFile.dist == "", ReleaseFile.dist == dist),
            )
        )
        rows = (await self._session.execute(statement)).all()
        return [(row[0], row[1]) for row in rows]
