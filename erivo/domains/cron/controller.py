from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query

from erivo.domains.cron.schemas import CronMonitorIn, CronMonitorOut, CronRunOut
from erivo.domains.cron.service import CronService
from erivo.domains.identity.entities import AuthenticatedUser

router = APIRouter(
    prefix="/projects/{org}/{project}/cron-monitors", tags=["cron"], route_class=DishkaRoute
)


@router.get("/")
async def list_cron_monitors(
    org: str, project: str, user: FromDishka[AuthenticatedUser], service: FromDishka[CronService]
) -> list[CronMonitorOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.list(user, org, project)


@router.post("/", status_code=201)
async def create_cron_monitor(
    org: str,
    project: str,
    body: CronMonitorIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[CronService],
) -> CronMonitorOut:
    user.require_scope("project:write", "project:admin", "event:admin")
    return await service.create(user, org, project, body)


@router.get("/{monitor_id}/")
async def get_cron_monitor(
    org: str,
    project: str,
    monitor_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[CronService],
) -> CronMonitorOut:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.get(user, org, project, monitor_id)


@router.put("/{monitor_id}/")
async def update_cron_monitor(
    org: str,
    project: str,
    monitor_id: int,
    body: CronMonitorIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[CronService],
) -> CronMonitorOut:
    user.require_scope("project:write", "project:admin", "event:admin")
    return await service.update(user, org, project, monitor_id, body)


@router.delete("/{monitor_id}/", status_code=204)
async def delete_cron_monitor(
    org: str,
    project: str,
    monitor_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[CronService],
) -> None:
    user.require_scope("project:write", "project:admin", "event:admin")
    await service.delete(user, org, project, monitor_id)


@router.get("/{monitor_id}/check-ins/")
async def list_cron_check_ins(
    org: str,
    project: str,
    monitor_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[CronService],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    before: Annotated[int | None, Query(ge=1)] = None,
) -> list[CronRunOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.history(user, org, project, monitor_id, limit, before)
