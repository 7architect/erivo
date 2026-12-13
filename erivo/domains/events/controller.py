from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Response

from erivo.api.errors import not_found
from erivo.domains.events.schemas import AttachmentOut, EventOut
from erivo.domains.events.service import EventService
from erivo.domains.events.storage import FileStorage
from erivo.domains.identity.entities import AuthenticatedUser

router = APIRouter(route_class=DishkaRoute, tags=["events"])


@router.get("/issues/{issue_id}/events/", response_model=list[EventOut])
@router.get(
    "/organizations/{org}/issues/{issue_id}/events/",
    response_model=list[EventOut],
)
async def list_issue_events(
    issue_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[EventService],
    org: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[EventOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.list_for_issue(user, issue_id, org, limit)


@router.get("/issues/{issue_id}/events/{event_id}/", response_model=dict[str, Any])
@router.get(
    "/organizations/{org}/issues/{issue_id}/events/{event_id}/",
    response_model=dict[str, Any],
)
async def get_issue_event(
    issue_id: int,
    event_id: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[EventService],
    org: str | None = None,
) -> dict[str, Any]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.issue_event(user, issue_id, event_id, org)


@router.get(
    "/projects/{org}/{project}/events/{event_id}/",
    response_model=dict[str, Any],
)
async def get_project_event(
    org: str,
    project: str,
    event_id: UUID,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[EventService],
) -> dict[str, Any]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.project_event(user, org, project, event_id)


@router.get(
    "/projects/{org}/{project}/events/{event_id}/attachments/",
    response_model=list[AttachmentOut],
)
async def list_attachments(
    org: str,
    project: str,
    event_id: UUID,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[EventService],
) -> list[AttachmentOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    attachments = await service.attachments(user, org, project, event_id)
    return [AttachmentOut(id=row.stream_id, name=row.name, size=row.size) for row in attachments]


@router.get(
    "/projects/{org}/{project}/events/{event_id}/attachments/{attachment_id}/",
    response_class=Response,
    responses={
        200: {
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            }
        }
    },
)
async def download_attachment(
    org: str,
    project: str,
    event_id: UUID,
    attachment_id: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[EventService],
    storage: FromDishka[FileStorage],
) -> Response:
    user.require_scope("event:read", "event:write", "event:admin")
    attachments = await service.attachments(user, org, project, event_id, attachment_id)
    if not attachments:
        raise not_found()
    row = attachments[0]
    try:
        data = await storage.get(row.storage_key)
    except FileNotFoundError:
        raise not_found() from None
    filename = quote(row.name or "attachment", safe="")
    return Response(
        data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )
