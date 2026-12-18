from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Request, Response

from erivo.api.pagination import set_links
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.issues.schemas import (
    CommentIn,
    CommentOut,
    IssueMergeIn,
    IssueOut,
    IssueUpdate,
    TagSummaryOut,
    TagValueOut,
    ViewIn,
    ViewOut,
)
from erivo.domains.issues.search import IssueFilters
from erivo.domains.issues.service import IssueService

router = APIRouter(route_class=DishkaRoute, tags=["issues"])


@router.get("/organizations/{org}/issues/", response_model=list[IssueOut])
async def list_issues(
    org: str,
    request: Request,
    response: Response,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
    filters: Annotated[IssueFilters, Query()],
) -> list[IssueOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    page = await service.list_issues(user, org, filters)
    set_links(
        request,
        response,
        page.previous,
        page.next,
        page.has_previous,
        page.has_next,
    )
    return page.items


@router.get("/organizations/{org}/issues/filter-values/", response_model=list[str])
async def issue_filter_values(
    org: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
    project: Annotated[list[str] | None, Query(max_length=100)] = None,
    key: Annotated[str | None, Query(max_length=200)] = None,
) -> list[str]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.filter_values(user, org, project, key)


@router.get("/issues/{issue_id}/", response_model=IssueOut)
@router.get("/organizations/{org}/issues/{issue_id}/", response_model=IssueOut)
async def issue_detail(
    issue_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
    org: str | None = None,
) -> IssueOut:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.get(user, issue_id, org)


@router.put("/issues/{issue_id}/", response_model=IssueOut)
@router.put("/organizations/{org}/issues/{issue_id}/", response_model=IssueOut)
async def edit_issue(
    issue_id: int,
    body: IssueUpdate,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
    org: str | None = None,
) -> IssueOut:
    user.require_scope("event:write", "event:admin")
    return await service.update(user, issue_id, body, org)


@router.put("/organizations/{org}/issues/", response_model=list[IssueOut])
async def bulk_edit(
    org: str,
    body: IssueUpdate,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
    issue_ids: Annotated[list[int], Query(alias="id", max_length=100)],
) -> list[IssueOut]:
    user.require_scope("event:write", "event:admin")
    return await service.bulk_update(user, issue_ids, body, org)


@router.get("/organizations/{org}/views/", response_model=list[ViewOut])
async def list_views(
    org: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
) -> list[ViewOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.list_views(user, org)


@router.post("/organizations/{org}/views/", status_code=201, response_model=ViewOut)
async def create_view(
    org: str,
    body: ViewIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
) -> ViewOut:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.create_view(user, org, body)


@router.delete("/organizations/{org}/views/{view_id}/", status_code=204)
async def delete_view(
    org: str,
    view_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
) -> None:
    user.require_scope("event:read", "event:write", "event:admin")
    await service.delete_view(user, org, view_id)


@router.post(
    "/organizations/{org}/issues/merge/",
    response_model=IssueOut,
)
async def merge_issues(
    org: str,
    body: IssueMergeIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
) -> IssueOut:
    user.require_scope("event:write", "event:admin")
    return await service.merge(user, org, body.target, body.sources)


@router.delete("/issues/{issue_id}/", status_code=204)
@router.delete("/organizations/{org}/issues/{issue_id}/", status_code=204)
async def delete_issue(
    issue_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
    org: str | None = None,
) -> None:
    user.require_scope("event:admin")
    await service.delete(user, issue_id, org)


@router.delete("/organizations/{org}/issues/", status_code=204)
async def bulk_delete(
    org: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
    issue_ids: Annotated[list[int], Query(alias="id", max_length=100)],
) -> None:
    user.require_scope("event:admin")
    await service.bulk_delete(user, issue_ids, org)


@router.get("/issues/{issue_id}/tags/", response_model=list[TagSummaryOut])
@router.get(
    "/organizations/{org}/issues/{issue_id}/tags/",
    response_model=list[TagSummaryOut],
)
async def tags(
    issue_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
    org: str | None = None,
) -> list[TagSummaryOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.tags(user, issue_id, org)


@router.get(
    "/issues/{issue_id}/tags/{key}/values/",
    response_model=list[TagValueOut],
)
async def tag_values(
    issue_id: int,
    key: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
) -> list[TagValueOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.tag_values(user, issue_id, key)


@router.get("/issues/{issue_id}/comments/", response_model=list[CommentOut])
@router.get(
    "/organizations/{org}/issues/{issue_id}/comments/",
    response_model=list[CommentOut],
)
async def list_comments(
    issue_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
    org: str | None = None,
) -> list[CommentOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    rows = await service.comments(user, issue_id, org)
    return [
        CommentOut(
            id=comment.id,
            issue_id=comment.issue_id,
            user_id=comment.user_id,
            author=email,
            body=comment.body,
            created_at=comment.created_at,
        )
        for comment, email in rows
    ]


@router.post(
    "/issues/{issue_id}/comments/",
    status_code=201,
    response_model=CommentOut,
)
@router.post(
    "/organizations/{org}/issues/{issue_id}/comments/",
    status_code=201,
    response_model=CommentOut,
)
async def add_comment(
    issue_id: int,
    body: CommentIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
    org: str | None = None,
) -> CommentOut:
    user.require_scope("event:write", "event:admin")
    comment, email = await service.add_comment(user, issue_id, body.body, org)
    return CommentOut(
        id=comment.id,
        issue_id=comment.issue_id,
        user_id=comment.user_id,
        author=email,
        body=comment.body,
        created_at=comment.created_at,
    )


@router.delete(
    "/issues/{issue_id}/comments/{comment_id}/",
    status_code=204,
)
@router.delete(
    "/organizations/{org}/issues/{issue_id}/comments/{comment_id}/",
    status_code=204,
)
async def delete_comment(
    issue_id: int,
    comment_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
    org: str | None = None,
) -> None:
    user.require_scope("event:write", "event:admin")
    await service.delete_comment(user, issue_id, comment_id, org)


@router.get("/issues/{issue_id}/stats/", response_model=list[list[int]])
async def issue_stats(
    issue_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[IssueService],
) -> list[list[int]]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.stats(user, issue_id)
