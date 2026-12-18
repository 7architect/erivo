from typing import Annotated, Literal
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Request, Response

from erivo.api.pagination import set_links
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.telemetry.schemas import (
    CheckInOut,
    LogOut,
    MetricPointOut,
    MetricSummaryItemOut,
    ProfileOut,
    ProfileSummaryOut,
    ReplayDetailOut,
    ReplaySummaryOut,
    TraceDetailOut,
    TraceScope,
    TransactionDetailOut,
    TransactionOut,
    TransactionSummaryOut,
    UptimeHistoryOut,
    UptimeMonitorIn,
    UptimeMonitorOut,
    UptimePeriod,
    UserReportOut,
)
from erivo.domains.telemetry.service import TelemetryPage, TelemetryService
from erivo.domains.telemetry.uptime import UptimeService

router = APIRouter(route_class=DishkaRoute, tags=["telemetry"])


@router.get(
    "/projects/{org}/{project}/transactions/",
    response_model=list[TransactionOut],
)
async def list_transactions(
    org: str,
    project: str,
    request: Request,
    response: Response,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    period: str | None = None,
    name: Annotated[str | None, Query(max_length=500)] = None,
    cursor: str | None = None,
) -> list[TransactionOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    page = await service.transactions(user, org, project, limit, period, name, cursor)
    _page_links(request, response, page)
    return [TransactionOut.model_validate(row) for row in page.items]


@router.get(
    "/projects/{org}/{project}/transactions/summary/",
    response_model=TransactionSummaryOut,
)
async def transaction_summary(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
    period: str = "24h",
    release: str | None = None,
    environment: str | None = None,
) -> TransactionSummaryOut:
    user.require_scope("event:read", "event:write", "event:admin")
    result = await service.transaction_summary(
        user,
        org,
        project,
        period,
        release,
        environment,
    )
    return TransactionSummaryOut.model_validate(result)


@router.get(
    "/projects/{org}/{project}/traces/{trace_id}/",
    response_model=TraceDetailOut,
)
async def get_trace(
    org: str,
    project: str,
    trace_id: UUID,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
    scope: TraceScope = "project",
) -> TraceDetailOut:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.trace(user, org, project, trace_id, scope)


@router.get(
    "/projects/{org}/{project}/transactions/{transaction_id}/",
    response_model=TransactionDetailOut,
)
async def get_transaction(
    org: str,
    project: str,
    transaction_id: UUID,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
) -> TransactionDetailOut:
    user.require_scope("event:read", "event:write", "event:admin")
    row = await service.transaction(user, org, project, transaction_id)
    if row is None:
        from erivo.api.errors import not_found

        raise not_found()
    return TransactionDetailOut.model_validate(row)


@router.get(
    "/projects/{org}/{project}/metrics/",
    response_model=list[MetricPointOut],
)
async def list_metrics(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
    period: str = "24h",
    name: str | None = None,
    limit: Annotated[int, Query(ge=1, le=2000)] = 500,
    metric_type: str | None = None,
    unit: str | None = None,
) -> list[MetricPointOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.metrics(user, org, project, period, name, limit, metric_type, unit)


@router.get(
    "/projects/{org}/{project}/metrics/summary/",
    response_model=list[MetricSummaryItemOut],
)
async def metric_summary(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
    period: str = "24h",
) -> list[MetricSummaryItemOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.metric_summary(user, org, project, period)


@router.get(
    "/projects/{org}/{project}/replays/",
    response_model=list[ReplaySummaryOut],
)
async def list_replays(
    org: str,
    project: str,
    request: Request,
    response: Response,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
    period: str | None = None,
    query: Annotated[str | None, Query(max_length=200)] = None,
) -> list[ReplaySummaryOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    page = await service.replays(user, org, project, limit, period, query, cursor)
    _page_links(request, response, page)
    return page.items


@router.get(
    "/projects/{org}/{project}/replays/{replay_id}/",
    response_model=ReplayDetailOut,
)
async def get_replay(
    org: str,
    project: str,
    replay_id: UUID,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
    after_segment: Annotated[int | None, Query(ge=-(2**31), le=2**31 - 1)] = None,
) -> ReplayDetailOut:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.replay(user, org, project, replay_id, after_segment)


@router.get(
    "/projects/{org}/{project}/profiles/",
    response_model=list[ProfileSummaryOut],
)
async def list_profiles(
    org: str,
    project: str,
    request: Request,
    response: Response,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
    period: str | None = None,
    profiler_id: UUID | None = None,
    query: Annotated[str | None, Query(max_length=200)] = None,
) -> list[ProfileSummaryOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    page = await service.profiles(user, org, project, limit, period, query, cursor, profiler_id)
    _page_links(request, response, page)
    return page.items


@router.get(
    "/projects/{org}/{project}/profiles/{profile_id}/",
    response_model=ProfileOut,
)
async def get_profile(
    org: str,
    project: str,
    profile_id: UUID,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
) -> ProfileOut:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.profile(user, org, project, profile_id)


@router.get(
    "/projects/{org}/{project}/uptime-monitors/",
    response_model=list[UptimeMonitorOut],
)
async def list_uptime_monitors(
    org: str,
    project: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[UptimeService],
) -> list[UptimeMonitorOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.list(user, org, project)


@router.post(
    "/projects/{org}/{project}/uptime-monitors/",
    status_code=201,
    response_model=UptimeMonitorOut,
)
async def create_uptime_monitor(
    org: str,
    project: str,
    body: UptimeMonitorIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[UptimeService],
) -> UptimeMonitorOut:
    user.require_scope("project:write", "project:admin", "event:admin")
    return await service.create(user, org, project, body)


@router.put(
    "/projects/{org}/{project}/uptime-monitors/{monitor_id}/",
    response_model=UptimeMonitorOut,
)
async def update_uptime_monitor(
    org: str,
    project: str,
    monitor_id: int,
    body: UptimeMonitorIn,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[UptimeService],
) -> UptimeMonitorOut:
    user.require_scope("project:write", "project:admin", "event:admin")
    return await service.update(user, org, project, monitor_id, body)


@router.get(
    "/projects/{org}/{project}/uptime-monitors/{monitor_id}/checks/",
    response_model=UptimeHistoryOut,
)
async def uptime_monitor_history(
    org: str,
    project: str,
    monitor_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[UptimeService],
    period: UptimePeriod = "24h",
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> UptimeHistoryOut:
    user.require_scope("event:read", "event:write", "event:admin")
    return await service.history(user, org, project, monitor_id, period, limit)


@router.delete(
    "/projects/{org}/{project}/uptime-monitors/{monitor_id}/",
    status_code=204,
)
async def delete_uptime_monitor(
    org: str,
    project: str,
    monitor_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[UptimeService],
) -> None:
    user.require_scope("project:write", "project:admin", "event:admin")
    await service.delete(user, org, project, monitor_id)


@router.get("/organizations/{org}/logs/", response_model=list[LogOut])
async def organization_logs(
    org: str,
    request: Request,
    response: Response,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
    level: str | None = None,
    query: Annotated[str | None, Query(max_length=200)] = None,
    period: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    cursor: str | None = None,
    trace_id: UUID | None = None,
) -> list[LogOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    page = await service.logs(user, org, None, level, limit, query, period, cursor, trace_id)
    _page_links(request, response, page)
    return [LogOut.model_validate(row) for row in page.items]


@router.get("/projects/{org}/{project}/logs/", response_model=list[LogOut])
async def project_logs(
    org: str,
    project: str,
    request: Request,
    response: Response,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
    level: str | None = None,
    query: Annotated[str | None, Query(max_length=200)] = None,
    period: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    cursor: str | None = None,
    trace_id: UUID | None = None,
) -> list[LogOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    page = await service.logs(user, org, project, level, limit, query, period, cursor, trace_id)
    _page_links(request, response, page)
    return [LogOut.model_validate(row) for row in page.items]


@router.get("/organizations/{org}/monitors/", response_model=list[CheckInOut])
async def list_check_ins(
    org: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    project: str | None = None,
    kind: Literal["cron", "uptime"] | None = None,
) -> list[CheckInOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    rows = await service.check_ins(user, org, None, limit, project, kind)
    return [CheckInOut.model_validate(row) for row in rows]


@router.get(
    "/organizations/{org}/monitors/{monitor_slug}/checks/",
    response_model=list[CheckInOut],
)
async def monitor_checks(
    org: str,
    monitor_slug: str,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    project: str | None = None,
    kind: Literal["cron", "uptime"] | None = None,
) -> list[CheckInOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    rows = await service.check_ins(user, org, monitor_slug, limit, project, kind)
    return [CheckInOut.model_validate(row) for row in rows]


@router.get(
    "/issues/{issue_id}/user-reports/",
    response_model=list[UserReportOut],
)
@router.get(
    "/organizations/{org}/issues/{issue_id}/user-reports/",
    response_model=list[UserReportOut],
)
async def user_reports(
    issue_id: int,
    user: FromDishka[AuthenticatedUser],
    service: FromDishka[TelemetryService],
    org: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[UserReportOut]:
    user.require_scope("event:read", "event:write", "event:admin")
    rows = await service.user_reports(user, issue_id, org, limit)
    return [UserReportOut.model_validate(row) for row in rows]


def _page_links[T](request: Request, response: Response, page: TelemetryPage[T]) -> None:
    set_links(request, response, page.previous, page.next, bool(page.previous), bool(page.next))
