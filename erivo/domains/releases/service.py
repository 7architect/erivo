import asyncio
import hashlib
import io
import re
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from urllib.parse import urlsplit

import orjson
from pydantic import JsonValue

from erivo.api.errors import DomainError, not_found
from erivo.core.db import Database
from erivo.domains.events.storage import FileStorage
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.issues.access import IssueAccess
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.projects.models import Project
from erivo.domains.projects.visibility import project_scope
from erivo.domains.releases.models import Release, ReleaseDeploy, ReleaseFile
from erivo.domains.releases.repository import (
    HealthWindow,
    ReleaseMetadata,
    ReleaseRepository,
    SessionCounts,
)
from erivo.domains.releases.schemas import (
    AssembleInput,
    HealthMetric,
    ReleaseAdoption,
    ReleaseDeployCreate,
    ReleaseHealthDelta,
    ReleaseHealthGroup,
    ReleaseHealthOut,
    ReleaseHealthPoint,
    ReleaseHealthQuery,
    ReleaseHealthReport,
    ReleaseHealthViolation,
    ReleaseVersionHealth,
)

SHA = re.compile(r"^[0-9a-f]{40}$")
MAX_BUNDLE_BYTES = 128 * 1024 * 1024
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_CHUNK_BYTES = 1024 * 1024


def _debug_id_from_sourcemap(data: bytes) -> str | None:
    try:
        payload: JsonValue = orjson.loads(data)
    except orjson.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get("debug_id") or payload.get("debugId")
    return str(value) if value else None


def checksum(data: bytes) -> str:
    return hashlib.sha1(data, usedforsecurity=False).hexdigest()


def validate_checksum(value: str) -> None:
    if not SHA.fullmatch(value):
        raise DomainError(400, "invalid_checksum", "Expected SHA-1 hex")


def normalize_path(name: str) -> str:
    if name.startswith("~/"):
        return name[1:]
    parsed = urlsplit(name)
    return parsed.path if parsed.scheme else name.split("?")[0]


def unpack_bundle(data: bytes) -> list[tuple[str, str | None, dict[str, str], bytes]]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        if len(infos) > 10000 or sum(info.file_size for info in infos) > MAX_BUNDLE_BYTES:
            raise ValueError("bundle too large")
        manifest = cast("dict[str, Any]", orjson.loads(archive.read("manifest.json")))
        names = set(archive.namelist())
        files: list[tuple[str, str | None, dict[str, str], bytes]] = []
        for path, raw_meta in manifest["files"].items():
            if path not in names:
                raise ValueError("manifest file missing")
            meta = cast("dict[str, Any]", raw_meta)
            content = archive.read(path)
            raw_headers: dict[str, object] = meta.get("headers") or {}
            headers = {str(key).lower(): str(value) for key, value in raw_headers.items()}
            name = meta.get("url") or path
            debug_id = headers.get("debug-id") or meta.get("debug_id")
            if not debug_id and (name.endswith(".map") or meta.get("type") == "source_map"):
                try:
                    source = cast("dict[str, Any]", orjson.loads(content))
                    debug_id = source.get("debug_id") or source.get("debugId")
                except orjson.JSONDecodeError:
                    pass
            files.append((name, debug_id, headers, content))
        return files


def _percentage(numerator: int, denominator: int) -> float | None:
    return 100 * numerator / denominator if denominator else None


def _delta(current: float | None, other: float | None) -> float | None:
    return current - other if current is not None and other is not None else None


def _health_metrics(counts: SessionCounts, aggregate: tuple[int, int]) -> ReleaseHealthOut:
    return ReleaseHealthOut(
        sessions=counts.sessions,
        users=counts.users,
        errors=counts.errors,
        aggregateSessions=aggregate[0],
        aggregateCrashed=aggregate[1],
        crashFreeSessions=_percentage(counts.sessions - counts.crashed_sessions, counts.sessions),
        crashFreeUsers=_percentage(counts.users - counts.crashed_users, counts.users),
    )


class ReleaseService:
    def __init__(
        self,
        database: Database,
        storage: FileStorage,
    ) -> None:
        self._database = database
        self._storage = storage

    async def list_releases(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
    ) -> list[tuple[ReleaseMetadata, list[Project]]]:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            org_id = organization.organization.id
            project_ids = project_scope(user, org_id) if organization.role == "member" else None
            repository = ReleaseRepository(session)
            releases = await repository.list_releases(org_id, project_ids)
            return [
                (release, projects)
                for release in releases
                if (projects := await repository.projects(release.id, project_ids))
                or project_ids is None
            ]

    async def create(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        *,
        version: str,
        projects: list[str],
        ref: str | None,
        date_released: datetime | None,
    ) -> tuple[Release, list[Project]]:
        async with self._database.transaction() as session:
            organization = await OrganizationAccess(session).require(
                user,
                organization_ref,
                write=True,
            )
            access = ProjectAccess(session)
            slugs = [
                (await access.require(user, organization_ref, ref, write=True)).slug
                for ref in dict.fromkeys(projects)
            ]
            repository = ReleaseRepository(session)
            release = await repository.create(
                organization.organization.id,
                version,
                ref,
                date_released,
            )
            await repository.set_projects(
                release.id,
                organization.organization.id,
                slugs,
            )
            return release, await repository.projects(release.id)

    async def get_detail(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        version: str,
        project_slug: str | None,
    ) -> tuple[ReleaseMetadata, list[Project], ReleaseHealthOut | None]:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            organization_id = organization.organization.id
            repository = ReleaseRepository(session)
            project_ids = (
                project_scope(user, organization_id) if organization.role == "member" else None
            )
            release = await repository.release_metadata(organization_id, version, project_ids)
            if release is None:
                raise not_found()
            projects = await repository.projects(release.id, project_ids)
            if project_ids is not None and not projects:
                raise not_found()
            if project_slug is None:
                return release, projects, None

            project = await ProjectAccess(session).require(user, organization_ref, project_slug)
            if not any(p.id == project.id for p in projects):
                raise not_found()
            counts = await repository.session_counts(project.id, release.version)
            aggregate = await repository.aggregate_session_counts(project.id, release.version)
            return release, projects, _health_metrics(counts, aggregate)

    async def health_report(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        version: str,
        query: ReleaseHealthQuery,
    ) -> ReleaseHealthReport:
        max_range = timedelta(hours=168) if query.interval == "hour" else timedelta(days=90)
        try:
            end = query.end.astimezone(UTC) if query.end else datetime.now(UTC)
            start = query.start.astimezone(UTC) if query.start else end - timedelta(days=7)
        except (OverflowError, ValueError):
            raise DomainError(422, "invalid_health_range", "Invalid time range") from None
        if not timedelta(0) < end - start <= max_range:
            raise DomainError(422, "invalid_health_range", "Invalid time range for this interval")
        window = HealthWindow(start, end, query.interval, query.environment, query.platform)
        async with self._database.session() as session:
            project = await ProjectAccess(session).require(user, organization_ref, query.project)
            repository = ReleaseRepository(session)
            release = await self._find_release(repository, project.organization_id, version)
            await self._require_link(repository, release.id, project.id)
            other = None
            if query.compare is not None:
                other = await self._find_release(repository, project.organization_id, query.compare)
                await self._require_link(repository, other.id, project.id)
            versions = [release.version]
            if other is not None and other.id != release.id:
                versions.append(other.version)
            total_sessions, total_users, counts = await repository.health_session_counts(
                project.id, versions, window
            )
            current = await self._version_health(
                repository,
                project.id,
                release,
                query,
                window,
                counts[release.version],
                total_sessions,
                total_users,
            )
            comparison = None
            delta = None
            if other is not None:
                comparison = current
                if other.id != release.id:
                    comparison = await self._version_health(
                        repository,
                        project.id,
                        other,
                        query,
                        window,
                        counts[other.version],
                        total_sessions,
                        total_users,
                    )
                delta = ReleaseHealthDelta(
                    crashFreeSessions=_delta(
                        current.totals.crash_free_sessions, comparison.totals.crash_free_sessions
                    ),
                    crashFreeUsers=_delta(
                        current.totals.crash_free_users, comparison.totals.crash_free_users
                    ),
                )
            return ReleaseHealthReport(
                start=start,
                end=end,
                interval=query.interval,
                groupBy=query.group_by,
                current=current,
                comparison=comparison,
                delta=delta,
            )

    @staticmethod
    async def _version_health(
        repository: ReleaseRepository,
        project_id: int,
        release: Release,
        query: ReleaseHealthQuery,
        window: HealthWindow,
        counts: SessionCounts,
        total_sessions: int,
        total_users: int,
    ) -> ReleaseVersionHealth:
        aggregate = await repository.aggregate_session_counts(project_id, release.version, window)
        totals = _health_metrics(counts, aggregate)
        individual_series = await repository.session_series(project_id, release.version, window)
        aggregate_series = await repository.aggregate_session_series(
            project_id, release.version, window
        )
        series: list[ReleaseHealthPoint] = []
        bucket = window.start.replace(minute=0, second=0, microsecond=0)
        step = timedelta(hours=1)
        if window.interval == "day":
            step = timedelta(days=1)
            bucket = bucket.replace(hour=0)
        while bucket < window.end:
            point = _health_metrics(
                individual_series.get(bucket, SessionCounts()), aggregate_series.get(bucket, (0, 0))
            )
            series.append(ReleaseHealthPoint(bucketStart=bucket, **point.model_dump(by_alias=True)))
            if window.end - bucket <= step:
                break
            bucket += step

        violations: list[ReleaseHealthViolation] = []
        thresholds: tuple[tuple[HealthMetric, float | None, float | None], ...] = (
            ("crashFreeSessions", totals.crash_free_sessions, query.min_crash_free_sessions),
            ("crashFreeUsers", totals.crash_free_users, query.min_crash_free_users),
        )
        for metric, actual, threshold in thresholds:
            if actual is not None and threshold is not None and actual < threshold:
                violations.append(
                    ReleaseHealthViolation(metric=metric, actual=actual, threshold=threshold)
                )
        groups: list[ReleaseHealthGroup] | None = None
        if query.group_by is not None:
            groups = []
            for value, group in (
                await repository.health_groups(project_id, release.version, window, query.group_by)
            ).items():
                metrics = _health_metrics(group, (0, 0))
                groups.append(
                    ReleaseHealthGroup(
                        value=value,
                        sessions=metrics.sessions,
                        users=metrics.users,
                        crashFreeSessions=metrics.crash_free_sessions,
                        crashFreeUsers=metrics.crash_free_users,
                    )
                )
        return ReleaseVersionHealth(
            version=release.version,
            totals=totals,
            series=series,
            groups=groups,
            adoption=ReleaseAdoption(
                sessions=_percentage(counts.sessions, total_sessions),
                users=_percentage(counts.users, total_users),
            ),
            violations=violations,
            newIssues=await repository.new_issues(project_id, release.version, window),
            fixedIssues=await repository.fixed_issues(project_id, release.id, window),
        )

    async def record_fix(
        self, user: AuthenticatedUser, organization_ref: str, version: str, issue_id: int
    ) -> None:
        async with self._database.transaction() as session:
            issue = await IssueAccess(session).require(user, issue_id, organization_ref, write=True)
            project = await ProjectAccess(session).require(
                user, organization_ref, issue.project_slug, write=True
            )
            repository = ReleaseRepository(session)
            release = await self._find_release(repository, project.organization_id, version)
            await self._require_link(repository, release.id, project.id)
            if project.id != issue.issue.project_id:
                raise not_found()
            if not await repository.record_fix(release.id, issue_id, datetime.now(UTC)):
                raise DomainError(
                    409, "issue_not_resolved", "Resolve the issue before recording a fix"
                )

    async def list_deploys(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        version: str,
        project_ref: str | None,
        environment: str | None,
        limit: int,
        offset: int,
    ) -> list[ReleaseDeploy]:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            repository = ReleaseRepository(session)
            release = await self._find_release(repository, organization.organization.id, version)
            access = ProjectAccess(session)
            if project_ref is not None:
                project = await access.require(user, organization_ref, project_ref)
                await self._require_link(repository, release.id, project.id)
                project_ids = {project.id}
            else:
                project_ids: set[int] = set()
                for linked in await repository.projects(release.id):
                    try:
                        project = await access.require(user, organization_ref, linked.slug)
                    except DomainError as exc:
                        if exc.status not in (403, 404):
                            raise
                    else:
                        if project.id == linked.id:
                            project_ids.add(project.id)
                if not project_ids:
                    raise not_found()
            return await repository.deploys(release.id, project_ids, environment, limit, offset)

    async def create_deploy(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        version: str,
        body: ReleaseDeployCreate,
    ) -> ReleaseDeploy:
        try:
            started = body.date_started.astimezone(UTC) if body.date_started else None
            finished = (
                body.date_finished.astimezone(UTC) if body.date_finished else datetime.now(UTC)
            )
        except (OverflowError, ValueError):
            raise DomainError(422, "invalid_deploy_dates", "Invalid deploy dates") from None
        if started is not None and started > finished:
            raise DomainError(422, "invalid_deploy_dates", "Deploy finish must not precede start")
        async with self._database.transaction() as session:
            organization = await OrganizationAccess(session).require(
                user, organization_ref, write=True
            )
            repository = ReleaseRepository(session)
            release = await self._find_release(repository, organization.organization.id, version)
            linked_projects = await repository.projects(release.id)
            linked_ids = {project.id for project in linked_projects}
            if not linked_ids:
                raise not_found()
            refs = (
                body.projects
                if body.projects is not None
                else [project.slug for project in linked_projects]
            )
            access = ProjectAccess(session)
            project_ids: set[int] = set()
            for ref in dict.fromkeys(refs):
                project = await access.require(user, organization_ref, ref, write=True)
                if project.id not in linked_ids:
                    raise not_found()
                project_ids.add(project.id)
            if body.projects is None and project_ids != linked_ids:
                raise not_found()
            deploy = ReleaseDeploy(
                release_id=release.id,
                environment=body.environment,
                name=body.name,
                url=str(body.url) if body.url else None,
                date_started=started,
                date_finished=finished,
            )
            await repository.create_deploy(deploy, project_ids)
            return deploy

    @staticmethod
    async def _find_release(repository: ReleaseRepository, org_id: int, version: str) -> Release:
        if "\0" in version:
            raise not_found()
        release = await repository.find(org_id, version)
        if release is None:
            raise not_found()
        return release

    @staticmethod
    async def _require_link(
        repository: ReleaseRepository, release_id: int, project_id: int
    ) -> None:
        if not await repository.has_project(release_id, project_id):
            raise not_found()

    async def release_files(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        version: str,
    ) -> list[ReleaseFile]:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            repository = ReleaseRepository(session)
            org_id = organization.organization.id
            project_ids = project_scope(user, org_id) if organization.role == "member" else None
            # This release-wide listing requires access to all linked projects.
            files = await repository.files(org_id, version, project_ids)
            if files is None:
                raise not_found()
            return files

    async def update(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        version: str,
        *,
        ref: str | None,
        date_released: datetime | None,
    ) -> tuple[Release, list[Project]]:
        async with self._database.transaction() as session:
            organization = await OrganizationAccess(session).require(
                user,
                organization_ref,
                write=True,
            )
            repository = ReleaseRepository(session)
            release = await repository.update(
                organization.organization.id,
                version,
                ref=ref,
                date_released=date_released,
            )
            if release is None:
                raise not_found()
            return release, await repository.projects(release.id)

    async def upload_file(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        version: str,
        *,
        data: bytes,
        name: str,
        dist: str | None,
        headers: dict[str, str],
    ) -> ReleaseFile:
        if len(data) > MAX_FILE_BYTES:
            raise DomainError(413, "file_too_large", "File too large")

        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(
                user,
                organization_ref,
                write=True,
            )
            release = await ReleaseRepository(session).find(
                organization.organization.id,
                version,
            )
            if release is None:
                raise not_found()
            organization_id = organization.organization.id

        sha1 = await self.store_blob(organization_id, data)
        debug_id = headers.get("debug-id") or _debug_id_from_sourcemap(data)
        async with self._database.transaction() as session:
            # This legacy endpoint has no explicit project. Release links may
            # have come from ingest and cannot establish the file's scope.
            return await ReleaseRepository(session).upsert_file(
                organization_id=organization_id,
                release_id=release.id,
                debug_id=debug_id,
                name=name,
                dist=dist or "",
                sha1=sha1,
                headers=headers,
            )

    async def upload_chunks(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        chunks: list[tuple[str, bytes]],
    ) -> None:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(
                user,
                organization_ref,
                write=True,
            )
            organization_id = organization.organization.id

        for sha1, data in chunks:
            validate_checksum(sha1)
            if len(data) > MAX_CHUNK_BYTES:
                raise DomainError(413, "chunk_too_large", "Chunk too large")
            await self.store_blob(organization_id, data, expected=sha1)

    async def store_blob(
        self,
        organization_id: int,
        data: bytes,
        expected: str | None = None,
    ) -> str:
        sha1 = checksum(data)
        if expected is not None and sha1 != expected:
            raise DomainError(400, "checksum_mismatch", "Chunk checksum mismatch")
        key = f"blobs/{organization_id}/{sha1}"
        await self._storage.put(key, data)
        async with self._database.transaction() as session:
            await ReleaseRepository(session).upsert_blob(
                organization_id,
                sha1,
                len(data),
                key,
            )
        return sha1

    async def assemble(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        body: AssembleInput,
    ) -> dict[str, Any]:
        validate_checksum(body.checksum)
        for sha1 in body.chunks:
            validate_checksum(sha1)

        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(
                user,
                organization_ref,
                write=True,
            )
            organization_id = organization.organization.id
            repository = ReleaseRepository(session)
            access = ProjectAccess(session)
            projects = [
                await access.require(user, organization_ref, ref, write=True)
                for ref in dict.fromkeys(body.projects)
            ]
            state = await repository.artifact_state(organization_id, body.checksum)
            if state is not None:
                return {"state": state, "missingChunks": []}
            blobs = await repository.find_blobs(organization_id, body.chunks)

        by_sha = {blob.sha1: blob for blob in blobs}
        missing = [sha1 for sha1 in body.chunks if sha1 not in by_sha]
        if missing or not body.chunks:
            return {"state": "not_found", "missingChunks": missing}
        if sum(by_sha[sha1].size for sha1 in body.chunks) > MAX_BUNDLE_BYTES:
            raise DomainError(413, "bundle_too_large", "Bundle too large")

        raw = b"".join(
            await asyncio.gather(
                *(self._storage.get(by_sha[sha1].storage_key) for sha1 in body.chunks)
            )
        )
        if checksum(raw) != body.checksum:
            raise DomainError(400, "checksum_mismatch", "Bundle checksum mismatch")
        try:
            files = await asyncio.to_thread(unpack_bundle, raw)
        except (ValueError, KeyError, zipfile.BadZipFile) as exc:
            raise DomainError(400, "invalid_bundle", "Invalid artifact bundle") from exc

        prepared: list[tuple[str, str | None, dict[str, str], bytes, str]] = []
        for name, debug_id, headers, content in files:
            prepared.append((name, debug_id, headers, content, checksum(content)))
        await asyncio.gather(
            *(
                self._storage.put(f"blobs/{organization_id}/{sha1}", content)
                for _name, _debug, _headers, content, sha1 in prepared
            )
        )

        async with self._database.transaction() as session:
            repository = ReleaseRepository(session)
            if not await repository.mark_artifact(organization_id, body.checksum):
                return {"state": "ok", "missingChunks": []}
            for _name, _debug, _headers, content, sha1 in prepared:
                await repository.upsert_blob(
                    organization_id,
                    sha1,
                    len(content),
                    f"blobs/{organization_id}/{sha1}",
                )

            release_id: int | None = None
            if body.version:
                release = await repository.create(
                    organization_id,
                    body.version,
                    None,
                    None,
                )
                release_id = release.id
                await repository.set_projects(
                    release_id,
                    organization_id,
                    [project.slug for project in projects],
                )

            project_ids = {project.id for project in projects}
            for name, debug_id, headers, _content, sha1 in prepared:
                await repository.upsert_file(
                    organization_id=organization_id,
                    release_id=release_id,
                    debug_id=debug_id,
                    name=name,
                    dist=body.dist or "",
                    sha1=sha1,
                    headers=headers,
                    project_ids=project_ids,
                )

        return {"state": "ok", "missingChunks": []}
