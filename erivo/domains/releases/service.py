import asyncio
import hashlib
import io
import re
import zipfile
from datetime import datetime
from typing import Any, cast
from urllib.parse import urlsplit

import orjson

from erivo.api.errors import DomainError, not_found
from erivo.core.db import Database
from erivo.domains.events.storage import FileStorage
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.projects.models import Project
from erivo.domains.releases.models import Release, ReleaseFile
from erivo.domains.releases.repository import ReleaseRepository
from erivo.domains.releases.schemas import AssembleInput, ReleaseHealthOut

SHA = re.compile(r"^[0-9a-f]{40}$")
MAX_BUNDLE_BYTES = 128 * 1024 * 1024
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_CHUNK_BYTES = 1024 * 1024


def _debug_id_from_sourcemap(data: bytes) -> str | None:
    try:
        payload = orjson.loads(data)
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
            headers = {
                str(key).lower(): str(value) for key, value in (meta.get("headers") or {}).items()
            }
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
    ) -> list[Release]:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            return await ReleaseRepository(session).list_releases(organization.organization.id)

    async def create(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        *,
        version: str,
        projects: list[str],
        ref: str | None,
        date_released: datetime | None,
    ) -> Release:
        async with self._database.transaction() as session:
            organization = await OrganizationAccess(session).require(
                user,
                organization_ref,
                write=True,
            )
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
                projects,
            )
            return release

    async def get_detail(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        version: str,
        project_slug: str | None,
    ) -> tuple[Release, list[Project], ReleaseHealthOut | None]:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            organization_id = organization.organization.id
            repository = ReleaseRepository(session)
            release = await repository.find(organization_id, version)
            if release is None:
                raise not_found()
            projects = await repository.projects(release.id)
            if project_slug is None:
                return release, projects, None

            project = next(
                (
                    p
                    for p in projects
                    if p.organization_id == organization_id and p.slug == project_slug
                ),
                None,
            )
            if project is None:
                raise not_found()
            counts = await repository.session_counts(project.id, release.version)
            aggregate_sessions, aggregate_crashed = await repository.aggregate_session_counts(
                project.id, release.version
            )
            sessions, crashed_sessions, users, crashed_users, errors = counts
            return (
                release,
                projects,
                ReleaseHealthOut(
                    sessions=sessions,
                    users=users,
                    errors=errors,
                    aggregateSessions=aggregate_sessions,
                    aggregateCrashed=aggregate_crashed,
                    crashFreeSessions=(
                        100 * (sessions - crashed_sessions) / sessions if sessions else None
                    ),
                    crashFreeUsers=100 * (users - crashed_users) / users if users else None,
                ),
            )

    async def release_files(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        version: str,
    ) -> list[ReleaseFile]:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            repository = ReleaseRepository(session)
            release = await repository.find(organization.organization.id, version)
            if release is None:
                raise not_found()
            return await repository.files(release.id)

    async def release_projects(self, release: Release) -> list[Project]:
        async with self._database.session() as session:
            return await ReleaseRepository(session).projects(release.id)

    async def update(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        version: str,
        *,
        ref: str | None,
        date_released: datetime | None,
    ) -> Release:
        async with self._database.transaction() as session:
            organization = await OrganizationAccess(session).require(
                user,
                organization_ref,
                write=True,
            )
            release = await ReleaseRepository(session).update(
                organization.organization.id,
                version,
                ref=ref,
                date_released=date_released,
            )
            if release is None:
                raise not_found()
            return release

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
                    body.projects,
                )

            for name, debug_id, headers, _content, sha1 in prepared:
                await repository.upsert_file(
                    organization_id=organization_id,
                    release_id=release_id,
                    debug_id=debug_id,
                    name=name,
                    dist=body.dist or "",
                    sha1=sha1,
                    headers=headers,
                )
            await repository.mark_artifact(organization_id, body.checksum)

        return {"state": "ok", "missingChunks": []}
