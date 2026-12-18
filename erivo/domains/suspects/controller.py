from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter

from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.suspects.schemas import (
    CodeownersApplied,
    CodeownersApply,
    CodeownersIn,
    CodeownersPreview,
    SuspectsOut,
)
from erivo.domains.suspects.service import SuspectsService

router = APIRouter(route_class=DishkaRoute, tags=["suspects"])


@router.get("/issues/{issue_id}/suspects/")
async def issue_suspects(
    issue_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[SuspectsService],
) -> SuspectsOut:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.issue_suspects(user, issue_id)


@router.post("/projects/{org}/{project}/codeowners/preview/")
async def preview_codeowners(
    org: str,
    project: str,
    body: CodeownersIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[SuspectsService],
) -> CodeownersPreview:
    user.require_scope("project:write", "project:admin")
    return await service.preview_codeowners(user, org, project, body)


@router.post("/projects/{org}/{project}/codeowners/apply/")
async def apply_codeowners(
    org: str,
    project: str,
    body: CodeownersApply,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[SuspectsService],
) -> CodeownersApplied:
    user.require_scope("project:write", "project:admin")
    return await service.apply_codeowners(user, org, project, body)
