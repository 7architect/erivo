from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Request, Response
from pydantic import AwareDatetime

from erivo.api.pagination import set_links
from erivo.domains.audit.models import MAX_ID, AuditEvent
from erivo.domains.audit.schemas import AuditLog
from erivo.domains.audit.service import AuditService
from erivo.domains.identity.entities import AuthenticatedUser

router = APIRouter(route_class=DishkaRoute, tags=["audit"])


@router.get("/organizations/{org}/audit-logs/", response_model=AuditLog)
async def list_audit_entries(
    org: str,
    request: Request,
    response: Response,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[AuditService],
    event: AuditEvent | None = None,
    actor: Annotated[int | None, Query(ge=1, le=MAX_ID)] = None,
    start: AwareDatetime | None = None,
    end: AwareDatetime | None = None,
    cursor: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> AuditLog:
    data, previous, next_cursor = await service.list_entries(
        user, org, event=event, actor=actor, start=start, end=end, cursor=cursor, limit=limit
    )
    set_links(request, response, previous, next_cursor, bool(previous), bool(next_cursor))
    return data
