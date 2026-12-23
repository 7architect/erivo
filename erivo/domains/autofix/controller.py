from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Response

from erivo.domains.autofix.schemas import (
    AutoFixHistoryOut,
    AutoFixRunOut,
    AutoFixSettingsIn,
    AutoFixSettingsOut,
)
from erivo.domains.autofix.settings import AutoFixSettingsService
from erivo.domains.identity.entities import AuthenticatedUser

router = APIRouter(route_class=DishkaRoute, tags=["autofix"])


@router.get("/projects/{org}/{project}/autofix/")
async def autofix_settings(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AutoFixSettingsService],
) -> AutoFixSettingsOut:
    user.require_scope("project:read", "project:write", "project:admin")
    return await service.get(user, org, project)


@router.put("/projects/{org}/{project}/autofix/")
async def update_autofix_settings(
    org: str,
    project: str,
    body: AutoFixSettingsIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AutoFixSettingsService],
) -> AutoFixSettingsOut:
    user.require_scope("project:write", "project:admin")
    return await service.update(user, org, project, body)


@router.get("/issues/{issue_id}/autofix/")
async def autofix_history(
    response: Response,
    issue_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AutoFixSettingsService],
) -> AutoFixHistoryOut:
    user.require_scope("event:read", "event:write", "event:admin")
    response.headers["Cache-Control"] = "no-store"
    return await service.history(user, issue_id)


@router.post("/issues/{issue_id}/autofix/")
async def start_autofix(
    issue_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AutoFixSettingsService],
) -> AutoFixRunOut:
    user.require_scope("event:write", "event:admin")
    return await service.start(user, issue_id)
