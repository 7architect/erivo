from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter

from erivo.core.settings import Settings
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.projects.models import Project, ProjectKey
from erivo.domains.projects.schemas import (
    CommitOut,
    KeyDsnOut,
    KeyInput,
    KeyOut,
    KeyRateLimitOut,
    OwnershipIn,
    OwnershipOut,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
    ProjectWithKeysOut,
)
from erivo.domains.projects.service import ProjectService

router = APIRouter(route_class=DishkaRoute, tags=["projects"])


def key_out(
    project_id: int,
    key: ProjectKey,
    service: ProjectService,
    settings: Settings,
) -> KeyOut:
    return KeyOut(
        id=str(key.id),
        public=key.public_key,
        name=key.label,
        isActive=key.is_active,
        dsn=KeyDsnOut(public=service.dsn(settings.PUBLIC_URL, project_id, key.public_key)),
        rateLimit=KeyRateLimitOut(
            count=key.rate_limit_count,
            window=key.rate_limit_window,
        ),
    )


def project_out(project: Project) -> ProjectOut:
    return ProjectOut.model_validate(project)


@router.get(
    "/organizations/{org}/projects/",
    response_model=list[ProjectOut],
)
async def list_projects(
    org: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ProjectService],
) -> list[ProjectOut]:
    user.require_scope(
        "project:read", "project:write", "project:admin", "project:releases", "org:ci"
    )
    return [project_out(project) for project in await service.list_projects(user, org)]


@router.post(
    "/organizations/{org}/projects/",
    status_code=201,
    response_model=ProjectWithKeysOut,
)
async def create_project(
    org: str,
    body: ProjectCreate,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ProjectService],
    settings: FromDishka[Settings],
) -> ProjectWithKeysOut:
    user.require_scope("project:write", "project:admin")
    project, key = await service.create(
        user,
        org,
        name=body.name,
        slug=body.slug,
        platform=body.platform,
    )
    result = project_out(project)
    return ProjectWithKeysOut(
        **result.model_dump(),
        keys=[key_out(project.id, key, service, settings)],
    )


@router.get("/projects/{org}/{project}/ownership/", response_model=list[OwnershipOut])
async def list_ownership(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ProjectService],
) -> list[OwnershipOut]:
    user.require_scope("project:read", "project:write", "project:admin", "event:admin")
    return await service.list_ownership(user, org, project)


@router.post(
    "/projects/{org}/{project}/ownership/",
    status_code=201,
    response_model=OwnershipOut,
)
async def create_ownership(
    org: str,
    project: str,
    body: OwnershipIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ProjectService],
) -> OwnershipOut:
    user.require_scope("project:write", "project:admin")
    return await service.create_ownership(user, org, project, body)


@router.delete("/projects/{org}/{project}/ownership/{rule_id}/", status_code=204)
async def delete_ownership(
    org: str,
    project: str,
    rule_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ProjectService],
) -> None:
    user.require_scope("project:write", "project:admin")
    await service.delete_ownership(user, org, project, rule_id)


@router.get("/projects/{org}/{project}/", response_model=ProjectOut)
async def get_project(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ProjectService],
) -> ProjectOut:
    user.require_scope(
        "project:read", "project:write", "project:admin", "project:releases", "org:ci"
    )
    return project_out(await service.get(user, org, project))


@router.put("/projects/{org}/{project}/", response_model=ProjectOut)
async def update_project(
    org: str,
    project: str,
    body: ProjectUpdate,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ProjectService],
) -> ProjectOut:
    user.require_scope("project:write", "project:admin")
    updated = await service.update(
        user,
        org,
        project,
        name=body.name,
        platform=body.platform,
        settings=body.settings,
        is_active=body.is_active,
        retention_days=body.retention_days,
        clear_retention="retention_days" in body.model_fields_set and body.retention_days is None,
    )
    return project_out(updated)


@router.delete("/projects/{org}/{project}/", status_code=204)
async def delete_project(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ProjectService],
) -> None:
    user.require_scope("project:admin")
    await service.delete(user, org, project)


@router.get(
    "/projects/{org}/{project}/commits/{ref:path}/",
    response_model=CommitOut,
)
async def commit_info(
    org: str,
    project: str,
    ref: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ProjectService],
) -> CommitOut:
    user.require_scope(
        "project:read", "project:write", "project:admin", "project:releases", "org:ci"
    )
    commit = await service.commit_info(user, org, project, ref)
    return CommitOut(
        ref=commit.ref,
        url=commit.url,
        author=commit.author,
        message=commit.message,
        date=commit.date,
    )


@router.get(
    "/projects/{org}/{project}/keys/",
    response_model=list[KeyOut],
)
async def list_keys(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ProjectService],
    settings: FromDishka[Settings],
) -> list[KeyOut]:
    user.require_scope("project:read", "project:write", "project:admin")
    keys = await service.list_keys(user, org, project)
    found = await service.get(user, org, project)
    return [key_out(found.id, key, service, settings) for key in keys]


@router.post(
    "/projects/{org}/{project}/keys/",
    status_code=201,
    response_model=KeyOut,
)
async def create_key(
    org: str,
    project: str,
    body: KeyInput,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ProjectService],
    settings: FromDishka[Settings],
) -> KeyOut:
    user.require_scope("project:write", "project:admin")
    key = await service.create_key(
        user,
        org,
        project,
        label=body.label,
        is_active=body.is_active,
        rate_limit_count=body.rate_limit_count,
        rate_limit_window=body.rate_limit_window,
    )
    found = await service.get(user, org, project)
    return key_out(found.id, key, service, settings)


@router.put(
    "/projects/{org}/{project}/keys/{key_id}/",
    response_model=KeyOut,
)
async def update_key(
    org: str,
    project: str,
    key_id: int,
    body: KeyInput,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ProjectService],
    settings: FromDishka[Settings],
) -> KeyOut:
    user.require_scope("project:write", "project:admin")
    key = await service.update_key(
        user,
        org,
        project,
        key_id,
        label=body.label,
        is_active=body.is_active,
        rate_limit_count=body.rate_limit_count,
        rate_limit_window=body.rate_limit_window,
    )
    found = await service.get(user, org, project)
    return key_out(found.id, key, service, settings)


@router.delete(
    "/projects/{org}/{project}/keys/{key_id}/",
    status_code=204,
)
async def delete_key(
    org: str,
    project: str,
    key_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[ProjectService],
) -> None:
    user.require_scope("project:admin")
    await service.delete_key(user, org, project, key_id)
