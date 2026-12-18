from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, NamedTuple, cast

from sqlalchemy import (
    ColumnElement,
    Nullable,
    Select,
    case,
    delete,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from erivo.core.sql import insert_for, is_sqlite
from erivo.domains.issues.models import Issue, IssueOccurrence
from erivo.domains.pipeline.scrub import FILTERED
from erivo.domains.projects.models import Project
from erivo.domains.releases.models import (
    ArtifactBundle,
    DebugFile,
    FileBlob,
    Release,
    ReleaseDeploy,
    ReleaseDeployProject,
    ReleaseFile,
    ReleaseFileProject,
    ReleaseIssueFix,
    ReleaseProject,
)
from erivo.domains.releases.schemas import HealthDimension, HealthInterval, ReleaseHealthIssues
from erivo.domains.teams.models import PrivateProject
from erivo.domains.telemetry.models import Session, SessionAggregate


@dataclass(frozen=True, slots=True)
class HealthWindow:
    start: datetime
    end: datetime
    interval: HealthInterval
    environment: str | None
    platform: str | None


@dataclass(frozen=True, slots=True)
class ReleaseMetadata:
    id: int
    version: str
    ref: str | None
    date_created: datetime | None
    date_released: datetime | None


class SessionCounts(NamedTuple):
    sessions: int = 0
    crashed_sessions: int = 0
    users: int = 0
    crashed_users: int = 0
    errors: int = 0


def _utc_bucket(value: str | datetime) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.replace(tzinfo=UTC)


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

    @staticmethod
    def _project_links() -> Select[tuple[int]]:
        statement = (
            select(ReleaseProject.project_id)
            .where(ReleaseProject.release_id == Release.id)
            .correlate(Release)
        )

        return cast(Select[tuple[int]], statement)

    async def find(
        self,
        organization_id: int,
        version: str,
        *,
        project_ids: Select[tuple[int]] | None = None,
    ) -> Release | None:
        statement = select(Release).where(
            Release.organization_id == organization_id,
            Release.version == version,
        )
        if project_ids is not None:
            links = self._project_links()
            statement = statement.where(
                links.where(ReleaseProject.project_id.in_(project_ids)).exists()
            )
        return await self._session.scalar(statement)

    def _visible_metadata(
        self, organization_id: int, project_ids: Select[tuple[int]] | None
    ) -> Select[tuple[int, str, str | None, datetime | None, datetime | None]]:
        ref, created, released = Release.ref, Release.date_created, Release.date_released
        statement = select(Release.id, Release.version).where(
            Release.organization_id == organization_id
        )
        if project_ids is None:
            return cast(
                Select[tuple[int, str, str | None, datetime | None, datetime | None]],
                statement.add_columns(ref, created, released),
            )
        links = self._project_links()
        hidden = links.where(ReleaseProject.project_id.not_in(project_ids)).exists()
        # Ingest can link an arbitrary version to a public project. Such a link
        # does not grant access to metadata shared with an inaccessible project.
        return cast(
            Select[tuple[int, str, str | None, datetime | None, datetime | None]],
            statement.where(
                links.where(ReleaseProject.project_id.in_(project_ids)).exists()
            ).add_columns(
                case((~hidden, ref)),
                case((~hidden, created)).label("date_created"),
                case((~hidden, released)),
            ),
        )

    async def release_metadata(
        self, organization_id: int, version: str, project_ids: Select[tuple[int]] | None
    ) -> ReleaseMetadata | None:
        statement = self._visible_metadata(organization_id, project_ids)
        statement = statement.where(Release.version == version)
        row = (await self._session.execute(statement)).one_or_none()
        return ReleaseMetadata(*row) if row is not None else None

    async def list_releases(
        self,
        organization_id: int,
        project_ids: Select[tuple[int]] | None,
        limit: int = 100,
    ) -> list[ReleaseMetadata]:
        statement = self._visible_metadata(organization_id, project_ids)
        created = statement.selected_columns.date_created
        statement = statement.order_by(created.desc().nulls_last(), Release.version).limit(limit)
        return [ReleaseMetadata(*row) for row in (await self._session.execute(statement)).all()]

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

    async def projects(
        self, release_id: int, project_ids: Select[tuple[int]] | None = None
    ) -> list[Project]:
        statement = (
            select(Project)
            .join(ReleaseProject, ReleaseProject.project_id == Project.id)
            .where(ReleaseProject.release_id == release_id)
            .order_by(Project.id)
        )
        if project_ids is not None:
            statement = statement.where(Project.id.in_(project_ids))
        return list((await self._session.scalars(statement)).all())

    async def has_project(self, release_id: int, project_id: int) -> bool:
        return await self._session.get(ReleaseProject, (release_id, project_id)) is not None

    def _session_columns(self, *conditions: ColumnElement[bool]):
        crashed = Session.status == "crashed"
        known_user = func.nullif(func.nullif(Session.did, ""), FILTERED).distinct()
        # SQLite's integer SUM can overflow even with individually valid SDK counters.
        errors = (
            func.total(Session.errors) if is_sqlite(self._session) else func.sum(Session.errors)
        )
        return (
            func.count().filter(*conditions),
            func.count().filter(*conditions, crashed),
            func.count(known_user).filter(*conditions),
            func.count(known_user).filter(*conditions, crashed),
            func.coalesce(errors.filter(*conditions, Session.errors > 0), 0),
        )

    def _valid_sessions(self, project_id: int) -> tuple[ColumnElement[bool], ...]:
        sqlite = is_sqlite(self._session)
        sid_type = (
            func.json_type(Session.payload, "$.sid")
            if sqlite
            else func.jsonb_typeof(Session.payload["sid"])
        )
        return (
            Session.project_id == project_id,
            Session.status.in_(("ok", "exited", "crashed", "abnormal")),
            # Older ingestion could generate a SID for payloads that had none.
            sid_type == ("text" if sqlite else "string"),
            Session.payload["sid"].as_string() == Session.sid,
        )

    def _session_stats(self, project_id: int, version: str):
        return select(*self._session_columns()).where(
            *self._valid_sessions(project_id), Session.release == version
        )

    def _aggregate_session_stats(self, project_id: int, version: str):
        row = SessionAggregate
        total = row.exited + row.errored + row.abnormal + row.unhandled + row.crashed
        return select(
            func.coalesce(func.sum(total), 0),
            func.coalesce(func.sum(row.crashed), 0),
        ).where(row.project_id == project_id, row.release == version)

    def _session_platform(self):
        platform = Session.attributes["platform"]
        if is_sqlite(self._session):
            is_string = func.json_type(Session.attributes, "$.platform") == "text"
        else:
            is_string = func.jsonb_typeof(platform) == "string"
        return case((is_string, func.nullif(platform.as_string(), "")))

    def _session_filters(self, window: HealthWindow) -> list[ColumnElement[bool]]:
        conditions = [Session.started_at >= window.start, Session.started_at < window.end]
        if window.environment is not None:
            conditions.append(Session.environment == window.environment)
        if window.platform is not None:
            conditions.append(self._session_platform() == window.platform)
        return conditions

    @staticmethod
    def _aggregate_session_filters(window: HealthWindow):
        conditions = [
            SessionAggregate.started_at >= window.start,
            SessionAggregate.started_at < window.end,
        ]
        if window.environment is not None:
            conditions.append(SessionAggregate.environment == window.environment)
        return conditions

    async def session_counts(self, project_id: int, version: str) -> SessionCounts:
        result = await self._session.execute(self._session_stats(project_id, version))
        sessions, crashed_sessions, users, crashed_users, errors = result.one()
        return SessionCounts(sessions, crashed_sessions, users, crashed_users, int(errors))

    async def health_session_counts(
        self, project_id: int, versions: list[str], window: HealthWindow
    ) -> tuple[int, int, dict[str, SessionCounts]]:
        known_user = func.nullif(func.nullif(Session.did, ""), FILTERED).distinct()
        # Sample numerator and denominator together so concurrent ingest cannot skew adoption.
        statement = select(func.count(), func.count(known_user)).where(
            *self._valid_sessions(project_id), *self._session_filters(window), Session.release != ""
        )
        for version in versions:
            statement = statement.add_columns(*self._session_columns(Session.release == version))
        row = (await self._session.execute(statement)).one()
        counts: dict[str, SessionCounts] = {}
        for i, version in enumerate(versions):
            start = 2 + i * len(SessionCounts._fields)
            sessions, crashed, users, crashed_users, errors = row[start : start + 5]
            counts[version] = SessionCounts(sessions, crashed, users, crashed_users, int(errors))
        return row[0], row[1], counts

    async def health_groups(
        self, project_id: int, version: str, window: HealthWindow, group_by: HealthDimension
    ) -> dict[str | None, SessionCounts]:
        dimension = Session.environment if group_by == "environment" else self._session_platform()
        statement = (
            self._session_stats(project_id, version)
            .where(*self._session_filters(window))
            .add_columns(dimension)
            .group_by(dimension)
            .order_by(func.count().desc(), dimension.asc().nulls_last())
            .limit(100)
        )
        return {
            value: SessionCounts(sessions, crashed, users, crashed_users, int(errors))
            for sessions, crashed, users, crashed_users, errors, value in (
                await self._session.execute(statement)
            )
        }

    async def aggregate_session_counts(
        self, project_id: int, version: str, window: HealthWindow | None = None
    ) -> tuple[int, int]:
        statement = self._aggregate_session_stats(project_id, version)
        if window is not None:
            if window.platform is not None:
                return 0, 0
            statement = statement.where(*self._aggregate_session_filters(window))
        sessions, crashed = (await self._session.execute(statement)).one()
        return int(sessions), int(crashed)

    def _bucket(self, timestamp: InstrumentedAttribute[datetime], interval: HealthInterval):
        if is_sqlite(self._session):
            fmt = "%Y-%m-%d %H:00:00" if interval == "hour" else "%Y-%m-%d 00:00:00"
            return func.strftime(fmt, timestamp)
        return func.date_trunc(interval, func.timezone("UTC", timestamp))

    async def session_series(
        self, project_id: int, version: str, window: HealthWindow
    ) -> dict[datetime, SessionCounts]:
        bucket = self._bucket(Session.started_at, window.interval)
        statement = (
            self._session_stats(project_id, version)
            .where(*self._session_filters(window))
            .add_columns(bucket)
            .group_by(bucket)
        )
        return {
            _utc_bucket(start): SessionCounts(sessions, crashed, users, crashed_users, int(errors))
            for sessions, crashed, users, crashed_users, errors, start in (
                await self._session.execute(statement)
            )
        }

    async def aggregate_session_series(
        self, project_id: int, version: str, window: HealthWindow
    ) -> dict[datetime, tuple[int, int]]:
        if window.platform is not None:
            return {}
        bucket = self._bucket(SessionAggregate.started_at, window.interval)
        statement = (
            self._aggregate_session_stats(project_id, version)
            .where(*self._aggregate_session_filters(window))
            .add_columns(bucket)
            .group_by(bucket)
        )
        return {
            _utc_bucket(start): (int(sessions), int(crashed))
            for sessions, crashed, start in await self._session.execute(statement)
        }

    async def new_issues(
        self, project_id: int, version: str, window: HealthWindow
    ) -> ReleaseHealthIssues:
        statement = select(Issue.id, func.count().over()).where(
            Issue.project_id == project_id,
            Issue.first_release == version,
            Issue.first_seen >= window.start,
            Issue.first_seen < window.end,
        )
        if window.environment is not None or window.platform is not None:
            occurrence = IssueOccurrence
            first_event = select(occurrence.issue_id).where(
                occurrence.issue_id == Issue.id,
                occurrence.project_id == project_id,
                occurrence.release == version,
                occurrence.timestamp == Issue.first_seen,
            )
            if window.environment is not None:
                first_event = first_event.where(occurrence.environment == window.environment)
            if window.platform is not None:
                first_event = first_event.where(occurrence.platform == window.platform)
            statement = statement.where(first_event.exists())
        rows = (
            await self._session.execute(
                statement.order_by(Issue.first_seen.desc(), Issue.id.desc()).limit(100)
            )
        ).all()
        return ReleaseHealthIssues(
            count=rows[0][1] if rows else 0, issueIds=[row[0] for row in rows]
        )

    async def fixed_issues(
        self, project_id: int, release_id: int, window: HealthWindow
    ) -> ReleaseHealthIssues:
        fix = ReleaseIssueFix
        rows = (
            await self._session.execute(
                select(fix.issue_id, func.count().over())
                .join(Issue, Issue.id == fix.issue_id)
                .where(
                    Issue.project_id == project_id,
                    fix.release_id == release_id,
                    fix.fixed_at >= window.start,
                    fix.fixed_at < window.end,
                )
                .order_by(fix.fixed_at.desc(), fix.issue_id.desc())
                .limit(100)
            )
        ).all()
        return ReleaseHealthIssues(
            count=rows[0][1] if rows else 0, issueIds=[row[0] for row in rows]
        )

    async def record_fix(self, release_id: int, issue_id: int, now: datetime) -> bool:
        resolved = select(literal(release_id), Issue.id, literal(now)).where(
            Issue.id == issue_id, Issue.status == "resolved"
        )
        if not is_sqlite(self._session):
            resolved = resolved.with_for_update()
        statement = (
            insert_for(self._session, ReleaseIssueFix)
            .from_select(["release_id", "issue_id", "fixed_at"], resolved)
            .on_conflict_do_nothing(index_elements=["release_id", "issue_id"])
            .returning(ReleaseIssueFix.issue_id)
        )
        if await self._session.scalar(statement) is not None:
            return True
        return await self._session.get(ReleaseIssueFix, (release_id, issue_id)) is not None

    async def create_deploy(self, deploy: ReleaseDeploy, project_ids: set[int]) -> None:
        self._session.add(deploy)
        await self._session.flush()
        self._session.add_all(
            ReleaseDeployProject(deploy_id=deploy.id, project_id=project_id)
            for project_id in sorted(project_ids)
        )

    async def deploys(
        self,
        release_id: int,
        project_ids: set[int],
        environment: str | None,
        limit: int,
        offset: int,
    ) -> list[ReleaseDeploy]:
        visible = select(ReleaseDeployProject.deploy_id).where(
            ReleaseDeployProject.deploy_id == ReleaseDeploy.id,
            ReleaseDeployProject.project_id.in_(project_ids),
        )
        statement = select(ReleaseDeploy).where(
            ReleaseDeploy.release_id == release_id, visible.exists()
        )
        if environment is not None:
            statement = statement.where(ReleaseDeploy.environment == environment)
        statement = statement.order_by(ReleaseDeploy.date_finished.desc(), ReleaseDeploy.id.desc())
        return list((await self._session.scalars(statement.limit(limit).offset(offset))).all())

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

    async def files(
        self, organization_id: int, version: str, project_ids: Select[tuple[int]] | None
    ) -> list[ReleaseFile] | None:
        statement = (
            select(Nullable(ReleaseFile))
            .select_from(Release)
            .outerjoin(ReleaseFile, ReleaseFile.release_id == Release.id)
            .where(Release.organization_id == organization_id, Release.version == version)
            .order_by(ReleaseFile.id)
        )
        if project_ids is not None:
            links = self._project_links()
            statement = statement.where(
                links.where(ReleaseProject.project_id.in_(project_ids)).exists(),
                ~links.where(ReleaseProject.project_id.not_in(project_ids)).exists(),
            )
        # The outer join distinguishes a visible empty release from a missing
        # or inaccessible one, in the same snapshot as the file metadata.
        rows = (await self._session.scalars(statement)).all()
        return [file for file in rows if file is not None] if rows else None

    async def upsert_file(
        self,
        organization_id: int,
        release_id: int | None,
        debug_id: str | None,
        name: str,
        dist: str,
        sha1: str,
        headers: dict[str, Any],
        project_ids: set[int] | None = None,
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
        # PostgreSQL may reuse a row for a different upload. Replace its scope
        # along with its content; old links must not authorize the new bytes.
        await self._session.execute(
            delete(ReleaseFileProject).where(ReleaseFileProject.release_file_id == row.id)
        )
        if project_ids:
            await self._session.execute(
                insert_for(self._session, ReleaseFileProject),
                [{"release_file_id": row.id, "project_id": id_} for id_ in sorted(project_ids)],
            )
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

    async def mark_artifact(self, organization_id: int, checksum: str) -> bool:
        statement = (
            insert_for(self._session, ArtifactBundle)
            .values(organization_id=organization_id, checksum=checksum, state="ok")
            .on_conflict_do_nothing()
            .returning(ArtifactBundle.checksum)
        )
        return await self._session.scalar(statement) is not None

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
        file_projects = (
            select(ReleaseFileProject.project_id)
            .where(ReleaseFileProject.release_file_id == ReleaseFile.id)
            .correlate(ReleaseFile)
        )
        org_has_private = (
            select(PrivateProject.project_id)
            .join(Project, Project.id == PrivateProject.project_id)
            .where(Project.organization_id == ReleaseFile.organization_id)
            .correlate(ReleaseFile)
            .exists()
        )
        legacy_scope = (
            ~file_projects.exists()
            & ~org_has_private
            & or_(
                ReleaseFile.release_id.is_(None),
                self._project_links().where(ReleaseProject.project_id == project_id).exists(),
            )
        )
        download_match = ReleaseFile.debug_id.in_(debug_ids)
        if release:
            download_match = or_(download_match, Release.version == release)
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
                    file_projects.where(ReleaseFileProject.project_id == project_id).exists(),
                    legacy_scope,
                ),
                download_match,
                or_(ReleaseFile.dist == "", ReleaseFile.dist == dist),
            )
        )
        rows = (await self._session.execute(statement)).all()
        return [(row[0], row[1]) for row in rows]
