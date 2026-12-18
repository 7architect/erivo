from datetime import datetime
from typing import Any

from sqlalchemy import Integer, Select, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import Subquery

from erivo.domains.projects.models import Project
from erivo.domains.telemetry.models import MetricPoint, Transaction
from erivo.domains.telemetry.schemas import MetricSummaryItemOut


def percentile(ranked: Subquery, percent: int):
    rows = ranked.c
    position = cast(((rows.samples - 1) * percent + 50) // 100, Integer) + 1
    return func.max(case((rows.position == position, rows.value)))


class StatisticsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def transactions(
        self,
        since: datetime,
        *,
        project_id: int | None,
        organization_id: int | None = None,
        project_ids: Select[tuple[int]] | None = None,
        release: str | None = None,
        environment: str | None = None,
        group_names: bool = False,
    ) -> dict[str, Any]:
        if organization_id is None and project_id is None and project_ids is None:
            raise ValueError("An organization or project is required")
        partition = Transaction.name if group_names else None
        duration = Transaction.duration_ms
        source = select(
            Transaction.name,
            duration.label("value"),
            case((Transaction.status.not_in(["ok", ""]), 1), else_=0).label("error"),
            func.count(duration).over(partition_by=partition).label("samples"),
            func.row_number()
            .over(partition_by=partition, order_by=duration.asc().nulls_last())
            .label("position"),
        ).where(Transaction.started_at >= since)
        if organization_id is not None:
            source = source.join(Project, Project.id == Transaction.project_id).where(
                Project.organization_id == organization_id
            )
        if project_id is not None:
            source = source.where(Transaction.project_id == project_id)
        if project_ids is not None:
            source = source.where(Transaction.project_id.in_(project_ids))
        if release:
            source = source.where(Transaction.release == release)
        if environment:
            source = source.where(Transaction.environment == environment)
        ranked = source.subquery()
        summary = select(
            func.count().label("count"),
            percentile(ranked, 50).label("p50_ms"),
            percentile(ranked, 95).label("p95_ms"),
            percentile(ranked, 99).label("p99_ms"),
            func.coalesce(func.avg(ranked.c.error), 0.0).label("error_rate"),
        ).select_from(ranked)
        if group_names:
            query = (
                summary.add_columns(ranked.c.name)
                .group_by(ranked.c.name)
                .order_by(func.count().desc(), ranked.c.name)
                .limit(50)
            )
            return {
                "by_name": [dict(row) for row in (await self._session.execute(query)).mappings()]
            }
        return dict((await self._session.execute(summary)).mappings().one())

    async def metrics(self, project_id: int, since: datetime) -> list[MetricSummaryItemOut]:
        groups = [MetricPoint.name, MetricPoint.metric_type, MetricPoint.unit]
        ranked = (
            select(
                *groups,
                MetricPoint.value,
                func.count().over(partition_by=groups).label("samples"),
                func.row_number()
                .over(partition_by=groups, order_by=MetricPoint.value)
                .label("position"),
            )
            .where(MetricPoint.project_id == project_id, MetricPoint.timestamp >= since)
            .subquery()
        )
        rows = ranked.c
        summary = (
            select(
                rows.name,
                rows.metric_type.label("type"),
                rows.unit,
                func.count().label("count"),
                func.sum(rows.value).label("sum"),
                func.avg(rows.value).label("avg"),
                func.min(rows.value).label("min"),
                func.max(rows.value).label("max"),
                percentile(ranked, 50).label("p50"),
                percentile(ranked, 95).label("p95"),
            )
            .group_by(rows.name, rows.metric_type, rows.unit)
            .order_by(func.count().desc(), rows.name, rows.metric_type, rows.unit)
        )
        return [
            MetricSummaryItemOut.model_validate(row)
            for row in (await self._session.execute(summary)).mappings()
        ]
