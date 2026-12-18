from datetime import UTC, datetime
from typing import Annotated, Any, cast

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, File, Form, Path, Query, Request, UploadFile

from erivo.api.errors import DomainError
from erivo.core.settings import Settings
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.projects.models import Project
from erivo.domains.releases.models import Release, ReleaseDeploy
from erivo.domains.releases.native import NativeSymbolicationService
from erivo.domains.releases.repository import ReleaseMetadata
from erivo.domains.releases.schemas import (
    AssembleInput,
    ChunkOptionsOut,
    DebugFileOut,
    ProjectRef,
    ProjectRefOut,
    ReleaseCreate,
    ReleaseDeployCreate,
    ReleaseDeployOut,
    ReleaseDetailOut,
    ReleaseDimension,
    ReleaseFileOut,
    ReleaseHealthQuery,
    ReleaseHealthReport,
    ReleaseOut,
    ReleaseUpdate,
)
from erivo.domains.releases.service import MAX_CHUNK_BYTES, MAX_FILE_BYTES, ReleaseService

router = APIRouter(route_class=DishkaRoute, tags=["releases"])


def release_timestamp(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def release_out(release: Release | ReleaseMetadata, projects: list[Project]) -> ReleaseOut:
    return ReleaseOut(
        version=release.version,
        ref=release.ref,
        dateCreated=release_timestamp(release.date_created) if release.date_created else None,
        dateReleased=release_timestamp(release.date_released) if release.date_released else None,
        projects=[
            ProjectRefOut(id=project.id, slug=project.slug, name=project.name)
            for project in projects
        ],
    )


def require_release_scope(user: AuthenticatedUser, *, write: bool = False) -> None:
    if write:
        user.require_scope(
            "project:releases",
            "project:write",
            "project:admin",
            "org:ci",
        )
        return
    user.require_scope(
        "project:read",
        "project:releases",
        "project:write",
        "project:admin",
        "org:ci",
    )


@router.post(
    "/projects/{org}/{project}/debug-files/",
    response_model=list[DebugFileOut],
)
async def upload_debug_file(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[NativeSymbolicationService],
    file: Annotated[UploadFile, File()],
) -> list[DebugFileOut]:
    require_release_scope(user, write=True)
    data = await file.read()
    if len(data) > MAX_FILE_BYTES:
        raise DomainError(413, "file_too_large", "Debug file is too large")
    rows = await service.upload(user, org, project, data)
    return [DebugFileOut.model_validate(row) for row in rows]


@router.get(
    "/projects/{org}/{project}/debug-files/",
    response_model=list[DebugFileOut],
)
async def list_debug_files(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[NativeSymbolicationService],
) -> list[DebugFileOut]:
    require_release_scope(user)
    rows = await service.list(user, org, project)
    return [DebugFileOut.model_validate(row) for row in rows]


@router.delete("/projects/{org}/{project}/debug-files/{file_id}/", status_code=204)
async def delete_debug_file(
    org: str,
    project: str,
    file_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[NativeSymbolicationService],
) -> None:
    require_release_scope(user, write=True)
    await service.delete(user, org, project, file_id)


@router.get("/organizations/{org}/releases/", response_model=list[ReleaseOut])
async def list_releases(
    org: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ReleaseService],
) -> list[ReleaseOut]:
    require_release_scope(user)
    releases = await service.list_releases(user, org)
    return [release_out(release, projects) for release, projects in releases]


@router.post(
    "/organizations/{org}/releases/",
    status_code=201,
    response_model=ReleaseOut,
)
async def create_release(
    org: str,
    body: ReleaseCreate,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ReleaseService],
) -> ReleaseOut:
    require_release_scope(user, write=True)
    release, projects = await service.create(
        user,
        org,
        version=body.version,
        projects=body.projects,
        ref=body.ref,
        date_released=body.date_released,
    )
    return release_out(release, projects)


@router.get(
    "/organizations/{org}/releases/{version:path}/files/",
    response_model=list[ReleaseFileOut],
)
async def list_release_files(
    org: str,
    version: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ReleaseService],
) -> list[ReleaseFileOut]:
    require_release_scope(user)
    files = await service.release_files(user, org, version)
    return [ReleaseFileOut.model_validate(file) for file in files]


@router.post(
    "/organizations/{org}/releases/{version:path}/files/",
    status_code=201,
    response_model=ReleaseFileOut,
)
async def upload_release_file(
    org: str,
    version: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ReleaseService],
    file: Annotated[UploadFile, File()],
    name: str | None = Form(None),
    dist: str | None = Form(None),
    header: Annotated[list[str] | None, Form()] = None,
) -> ReleaseFileOut:
    require_release_scope(user, write=True)
    data = await file.read(MAX_FILE_BYTES + 1)
    headers = {
        key.lower(): value.strip()
        for item in (header or [])
        for key, separator, value in [item.partition(":")]
        if separator
    }
    result = await service.upload_file(
        user,
        org,
        version,
        data=data,
        name=name or file.filename or "",
        dist=dist,
        headers=headers,
    )
    return ReleaseFileOut.model_validate(result)


@router.get(
    "/organizations/{org}/releases/{version:path}/health/", response_model=ReleaseHealthReport
)
async def get_release_health(
    org: str,
    version: str,
    query: Annotated[ReleaseHealthQuery, Query()],
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ReleaseService],
) -> ReleaseHealthReport:
    require_release_scope(user)
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.health_report(user, org, version, query)


@router.put(
    "/organizations/{org}/releases/{version:path}/health/fixes/{issue_id}/", status_code=204
)
async def record_release_fix(
    org: str,
    version: str,
    issue_id: Annotated[int, Path(ge=1, le=2**63 - 1)],
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ReleaseService],
) -> None:
    require_release_scope(user, write=True)
    user.require_scope("event:write", "event:admin")
    await service.record_fix(user, org, version, issue_id)


def deploy_out(deploy: ReleaseDeploy) -> ReleaseDeployOut:
    return ReleaseDeployOut(
        id=str(deploy.id),
        environment=deploy.environment,
        name=deploy.name,
        url=deploy.url,
        dateStarted=release_timestamp(deploy.date_started) if deploy.date_started else None,
        dateFinished=release_timestamp(deploy.date_finished),
    )


@router.get(
    "/organizations/{org}/releases/{version:path}/deploys/", response_model=list[ReleaseDeployOut]
)
async def list_release_deploys(
    org: str,
    version: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ReleaseService],
    project: Annotated[ProjectRef | None, Query()] = None,
    environment: Annotated[ReleaseDimension | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
) -> list[ReleaseDeployOut]:
    require_release_scope(user)
    rows = await service.list_deploys(user, org, version, project, environment, limit, offset)
    return [deploy_out(row) for row in rows]


@router.post(
    "/organizations/{org}/releases/{version:path}/deploys/",
    status_code=201,
    response_model=ReleaseDeployOut,
)
async def create_release_deploy(
    org: str,
    version: str,
    body: ReleaseDeployCreate,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ReleaseService],
) -> ReleaseDeployOut:
    require_release_scope(user, write=True)
    return deploy_out(await service.create_deploy(user, org, version, body))


@router.get(
    "/organizations/{org}/releases/{version:path}/",
    response_model=ReleaseDetailOut,
)
async def get_release(
    org: str,
    version: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ReleaseService],
    project: str | None = None,
) -> ReleaseDetailOut:
    require_release_scope(user)
    release, projects, health = await service.get_detail(user, org, version, project)
    return ReleaseDetailOut(
        **release_out(release, projects).model_dump(by_alias=True), health=health
    )


@router.put(
    "/organizations/{org}/releases/{version:path}/",
    response_model=ReleaseOut,
)
async def update_release(
    org: str,
    version: str,
    body: ReleaseUpdate,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ReleaseService],
) -> ReleaseOut:
    require_release_scope(user, write=True)
    release, projects = await service.update(
        user,
        org,
        version,
        ref=body.ref,
        date_released=body.date_released,
    )
    return release_out(release, projects)


@router.get(
    "/organizations/{org}/chunk-upload/",
    response_model=ChunkOptionsOut,
)
async def chunk_options(
    org: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ReleaseService],
    settings: FromDishka[Settings],
) -> ChunkOptionsOut:
    require_release_scope(user, write=True)
    await service.list_releases(user, org)
    return ChunkOptionsOut(
        url=f"{settings.PUBLIC_URL.rstrip('/')}/api/0/organizations/{org}/chunk-upload/",
        chunkSize=1048576,
        chunksPerRequest=32,
        maxFileSize=134217728,
        maxRequestSize=33554432,
        concurrency=4,
        hashAlgorithm="sha1",
        compression=[],
        accept=["release_files", "artifact_bundles", "artifact_bundles_v2"],
    )


@router.post("/organizations/{org}/chunk-upload/", response_model=dict[str, Any])
async def upload_chunks(
    org: str,
    request: Request,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ReleaseService],
) -> dict[str, Any]:
    require_release_scope(user, write=True)
    chunks: list[tuple[str, bytes]] = []
    async with request.form(max_files=32, max_fields=32, max_part_size=MAX_CHUNK_BYTES) as form:
        for name, item in form.multi_items():
            if not hasattr(item, "read"):
                continue
            upload = cast("UploadFile", item)
            sha1 = (upload.filename or "") if name == "file" else name
            data = await upload.read(MAX_CHUNK_BYTES + 1)
            chunks.append((sha1, data))
    await service.upload_chunks(user, org, chunks)
    return {}


@router.post(
    "/organizations/{org}/artifactbundle/assemble/",
    response_model=dict[str, Any],
)
async def assemble_bundle(
    org: str,
    body: AssembleInput,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ReleaseService],
) -> dict[str, Any]:
    require_release_scope(user, write=True)
    return await service.assemble(user, org, body)
