from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import Select, String, cast, delete, func, literal, or_, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.sql import for_update, insert_for, is_sqlite
from erivo.domains.alerts.models import NotificationOutbox
from erivo.domains.events.models import Event
from erivo.domains.fingerprints.models import FingerprintRoute
from erivo.domains.issues.models import (
    Issue,
    IssueComment,
    IssueFingerprint,
    IssueOccurrence,
    IssueStatBucket,
    IssueTagValue,
    IssueTeamAssignment,
    IssueView,
)
from erivo.domains.issues.search import IssueFilters, compile_terms, parse
from erivo.domains.projects.models import Project
from erivo.domains.releases.models import Release, ReleaseProject


@dataclass(frozen=True, slots=True)
class IssueWithProject:
    issue: Issue
    project_slug: str
    project_name: str
    organization_id: int
    assigned_team_id: int | None = None


@dataclass(frozen=True, slots=True)
class IssueSearchResult:
    items: list[IssueWithProject]
    stats: dict[int, list[tuple[datetime, int]]]
    has_extra: bool
    reverse: bool


class IssueRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def filter_values(
        self, project_ids: Select[tuple[int]], projects: list[str] | None, key: str | None
    ) -> list[str]:
        column = IssueTagValue.value if key else IssueTagValue.key
        statement = (
            select(column)
            .join(Issue, Issue.id == IssueTagValue.issue_id)
            .join(Project, Project.id == Issue.project_id)
            .where(Project.id.in_(project_ids))
        )
        if projects and "-1" not in projects:
            statement = statement.where(
                or_(Project.slug.in_(projects), cast(Project.id, String).in_(projects))
            )
        if key:
            statement = statement.where(IssueTagValue.key == key)
        statement = statement.group_by(column).order_by(func.count().desc(), column).limit(100)
        return list((await self._session.scalars(statement)).all())

    async def find(self, issue_id: int) -> IssueWithProject | None:
        statement = (
            select(
                Issue,
                Project.slug,
                Project.name,
                Project.organization_id,
                IssueTeamAssignment.team_id,
            )
            .join(Project, Project.id == Issue.project_id)
            .outerjoin(IssueTeamAssignment, IssueTeamAssignment.issue_id == Issue.id)
            .where(Issue.id == issue_id)
        )
        row = (await self._session.execute(statement)).first()
        if row is None:
            return None
        return IssueWithProject(*row)

    async def search(
        self,
        user_id: int,
        organization_id: int,
        filters: IssueFilters,
        *,
        project_ids: Select[tuple[int]] | None = None,
    ) -> IssueSearchResult:
        terms = parse(filters.query)
        since = (
            datetime.now(UTC) - timedelta(seconds=parse_period(filters.stats_period))
            if filters.stats_period
            else None
        )
        sort_column = filters.sort_column
        statement = (
            select(
                Issue,
                Project.slug,
                Project.name,
                Project.organization_id,
                IssueTeamAssignment.team_id,
            )
            .join(Project, Project.id == Issue.project_id)
            .outerjoin(IssueTeamAssignment, IssueTeamAssignment.issue_id == Issue.id)
            .where(
                Project.organization_id == organization_id,
                compile_terms(
                    terms,
                    user_id,
                    environment=filters.environment,
                    since=since,
                    sqlite=is_sqlite(self._session),
                ),
            )
        )

        if project_ids is not None:
            statement = statement.where(Project.id.in_(project_ids))

        if filters.project and "-1" not in filters.project:
            statement = statement.where(
                or_(
                    cast(Project.id, String).in_(filters.project),
                    Project.slug.in_(filters.project),
                )
            )

        reverse = False
        if filters.cursor:
            decoded = decode_cursor(filters.cursor, sort_column.name)
            reverse = decoded.previous
            pair = tuple_(sort_column, Issue.id)
            marker = tuple_(decoded.value, decoded.identifier)
            statement = statement.where(pair > marker if reverse else pair < marker)

        statement = statement.order_by(
            sort_column.asc() if reverse else sort_column.desc(),
            Issue.id.asc() if reverse else Issue.id.desc(),
        ).limit(filters.limit + 1)

        rows = (await self._session.execute(statement)).all()
        items = [IssueWithProject(*row) for row in rows]
        has_extra = len(items) > filters.limit
        items = items[: filters.limit]
        if reverse:
            items.reverse()

        stats = await self.stats_for_issues([item.issue.id for item in items])
        return IssueSearchResult(items, stats, has_extra, reverse)

    async def stats_for_issues(
        self,
        issue_ids: list[int],
    ) -> dict[int, list[tuple[datetime, int]]]:
        if not issue_ids:
            return {}
        since = datetime.now(UTC) - timedelta(hours=24)
        statement = (
            select(
                IssueStatBucket.issue_id,
                IssueStatBucket.bucket,
                IssueStatBucket.count,
            )
            .where(
                IssueStatBucket.issue_id.in_(issue_ids),
                IssueStatBucket.bucket >= since,
            )
            .order_by(IssueStatBucket.bucket)
        )
        rows = (await self._session.execute(statement)).all()
        result: dict[int, list[tuple[datetime, int]]] = {}
        for row in rows:
            issue_id, bucket, count = row[0], row[1], row[2]
            result.setdefault(issue_id, []).append((bucket, count))
        return result

    async def list_views(self, organization_id: int, user_id: int) -> list[IssueView]:
        statement = (
            select(IssueView)
            .where(
                IssueView.organization_id == organization_id,
                or_(IssueView.user_id == user_id, IssueView.shared.is_(True)),
            )
            .order_by(IssueView.name)
        )
        return list((await self._session.scalars(statement)).all())

    async def create_view(self, values: dict[str, Any]) -> IssueView:
        view = IssueView(**values)
        self._session.add(view)
        await self._session.flush()
        return view

    async def find_view(self, view_id: int) -> IssueView | None:
        return await self._session.get(IssueView, view_id)

    async def delete_view(self, view: IssueView) -> None:
        await self._session.delete(view)
        await self._session.flush()

    async def lock_merge_project(self, target_id: int, organization_id: int) -> Project | None:
        project_id = select(Issue.project_id).where(Issue.id == target_id).scalar_subquery()
        conditions = (Project.id == project_id, Project.organization_id == organization_id)
        if is_sqlite(self._session):
            # SQLite has no row locks. Take the writer lock before reading issue counters.
            return await self._session.scalar(
                update(Project)
                .where(*conditions)
                .values(issue_counter=Project.issue_counter)
                .returning(Project)
            )
        statement = select(Project).where(*conditions).with_for_update()
        return await self._session.scalar(statement)

    async def lock_many(self, issue_ids: list[int], organization_id: int) -> list[Issue]:
        project_ids = select(Project.id).where(Project.organization_id == organization_id)
        statement = for_update(
            select(Issue)
            .where(Issue.id.in_(issue_ids), Issue.project_id.in_(project_ids))
            .order_by(Issue.id),
            self._session,
        )
        return list((await self._session.scalars(statement)).all())

    async def merge(self, target: Issue, sources: list[Issue]) -> None:
        source_ids = [issue.id for issue in sources]
        # Invalidate split confirmations/receipts for every route that changes owner.
        route_versions = insert_for(self._session, FingerprintRoute).from_select(
            ["project_id", "hash", "revision", "retired_issue_id"],
            select(
                IssueFingerprint.project_id,
                IssueFingerprint.hash,
                literal(uuid4(), type_=FingerprintRoute.revision.type),
                IssueFingerprint.issue_id,
            ).where(IssueFingerprint.issue_id.in_(source_ids)),
        )
        await self._session.execute(
            route_versions.on_conflict_do_update(
                index_elements=[FingerprintRoute.project_id, FingerprintRoute.hash],
                set_={
                    "revision": route_versions.excluded.revision,
                    "split_revision": None,
                    "split_source_short_id": None,
                    "retired_issue_id": func.greatest(
                        FingerprintRoute.retired_issue_id, route_versions.excluded.retired_issue_id
                    ),
                },
            )
        )
        # (project_id, hash) is the key; only its owner changes.
        await self._session.execute(
            update(IssueFingerprint)
            .where(IssueFingerprint.issue_id.in_(source_ids))
            .values(issue_id=target.id)
        )
        await self._session.execute(
            update(IssueOccurrence)
            .where(IssueOccurrence.issue_id.in_(source_ids))
            .values(issue_id=target.id)
        )
        for source in sources:
            buckets = insert_for(self._session, IssueStatBucket).from_select(
                ["issue_id", "bucket", "count"],
                select(
                    literal(target.id),
                    IssueStatBucket.bucket,
                    IssueStatBucket.count,
                ).where(IssueStatBucket.issue_id == source.id),
            )
            buckets = buckets.on_conflict_do_update(
                index_elements=[IssueStatBucket.issue_id, IssueStatBucket.bucket],
                set_={"count": IssueStatBucket.count + buckets.excluded.count},
            )
            await self._session.execute(buckets)
            await self._session.execute(
                delete(IssueStatBucket).where(IssueStatBucket.issue_id == source.id)
            )

            tags = insert_for(self._session, IssueTagValue).from_select(
                ["issue_id", "key", "value", "count", "first_seen", "last_seen"],
                select(
                    literal(target.id),
                    IssueTagValue.key,
                    IssueTagValue.value,
                    IssueTagValue.count,
                    IssueTagValue.first_seen,
                    IssueTagValue.last_seen,
                ).where(IssueTagValue.issue_id == source.id),
            )
            tags = tags.on_conflict_do_update(
                index_elements=[
                    IssueTagValue.issue_id,
                    IssueTagValue.key,
                    IssueTagValue.value,
                ],
                set_={
                    "count": IssueTagValue.count + tags.excluded.count,
                    "first_seen": func.least(IssueTagValue.first_seen, tags.excluded.first_seen),
                    "last_seen": func.greatest(IssueTagValue.last_seen, tags.excluded.last_seen),
                },
            )
            await self._session.execute(tags)
            await self._session.execute(
                delete(IssueTagValue).where(IssueTagValue.issue_id == source.id)
            )

            await self._session.execute(
                update(Event).where(Event.issue_id == source.id).values(issue_id=target.id)
            )
            await self._session.execute(
                update(IssueComment)
                .where(IssueComment.issue_id == source.id)
                .values(issue_id=target.id)
            )
            await self._session.execute(
                update(NotificationOutbox)
                .where(NotificationOutbox.issue_id == source.id)
                .values(issue_id=target.id)
            )

            target.times_seen += source.times_seen
            target.user_count = max(target.user_count, source.user_count)
            target.first_seen = min(target.first_seen, source.first_seen)
            if source.last_seen > target.last_seen and source.last_release:
                target.last_release = source.last_release
            target.last_seen = max(target.last_seen, source.last_seen)
            if target.first_release is None:
                target.first_release = source.first_release

        await self._session.execute(delete(Issue).where(Issue.id.in_(source_ids)))
        await self._session.flush()

    async def lock_update_metadata(self, issue_id: int) -> dict[str, Any] | None:
        if is_sqlite(self._session):
            # SQLite has no row locks; take the writer lock before reading metadata.
            return await self._session.scalar(
                update(Issue)
                .where(Issue.id == issue_id)
                .values(meta=Issue.meta)
                .returning(Issue.meta)
            )
        return await self._session.scalar(
            select(Issue.meta).where(Issue.id == issue_id).with_for_update()
        )

    async def latest_release_id(self, organization_id: int) -> int | None:
        return await self._session.scalar(
            select(func.max(Release.id)).where(Release.organization_id == organization_id)
        )

    async def resolution_release(
        self, project_id: int, organization_id: int, *, version: str | None, commit: str | None
    ) -> Release | None:
        return await self._session.scalar(
            select(Release)
            .join(ReleaseProject, ReleaseProject.release_id == Release.id)
            .where(
                ReleaseProject.project_id == project_id,
                Release.organization_id == organization_id,
                Release.version == version if version is not None else Release.ref == commit,
            )
            .order_by(Release.date_created.desc(), Release.id.desc())
            .limit(1)
        )

    async def update(
        self,
        issue_id: int,
        *,
        status: str | None = None,
        meta: dict[str, Any] | None = None,
        assignee_id: int | None = None,
        set_assignee: bool = False,
        team_id: int | None = None,
        resolved_in_release: str | None = None,
    ) -> None:
        values: dict[str, Any] = {}
        if status is not None:
            values["status"] = status
            values["resolved_in_release"] = resolved_in_release
        if meta is not None:
            values["meta"] = meta
        if set_assignee:
            values["assigned_to_user_id"] = assignee_id
        if not values:
            return
        await self._session.execute(update(Issue).where(Issue.id == issue_id).values(**values))
        if set_assignee:
            if team_id is None:
                await self._session.execute(
                    delete(IssueTeamAssignment).where(IssueTeamAssignment.issue_id == issue_id)
                )
            else:
                statement = insert_for(self._session, IssueTeamAssignment).from_select(
                    ["issue_id", "project_id", "team_id"],
                    select(Issue.id, Issue.project_id, literal(team_id)).where(
                        Issue.id == issue_id
                    ),
                )
                await self._session.execute(
                    statement.on_conflict_do_update(
                        index_elements=[IssueTeamAssignment.issue_id], set_={"team_id": team_id}
                    )
                )

    async def delete_many(self, issue_ids: list[int]) -> None:
        if not issue_ids:
            return
        await self._session.execute(delete(Issue).where(Issue.id.in_(issue_ids)))

    async def set_user_count(self, issue_id: int, count: int) -> None:
        await self._session.execute(
            update(Issue).where(Issue.id == issue_id).values(user_count=count)
        )

    async def comments(self, issue_id: int) -> list[tuple[IssueComment, str | None]]:
        from erivo.domains.identity.models import User

        statement = (
            select(IssueComment, User.email)
            .outerjoin(User, User.id == IssueComment.user_id)
            .where(IssueComment.issue_id == issue_id)
            .order_by(IssueComment.created_at.asc())
        )
        rows = (await self._session.execute(statement)).all()
        return [(row[0], row[1]) for row in rows]

    async def add_comment(self, issue_id: int, user_id: int, body: str) -> IssueComment:
        comment = IssueComment(issue_id=issue_id, user_id=user_id, body=body)
        self._session.add(comment)
        await self._session.flush()
        return comment

    async def delete_comment(self, issue_id: int, comment_id: int) -> bool:
        from sqlalchemy import delete

        deleted = await self._session.scalar(
            delete(IssueComment)
            .where(
                IssueComment.id == comment_id,
                IssueComment.issue_id == issue_id,
            )
            .returning(IssueComment.id)
        )
        return deleted is not None

    async def tag_summary(self, issue_id: int) -> list[tuple[str, int, int]]:
        statement = (
            select(
                IssueTagValue.key,
                func.count(IssueTagValue.value),
                func.sum(IssueTagValue.count),
            )
            .where(IssueTagValue.issue_id == issue_id)
            .group_by(IssueTagValue.key)
            .order_by(IssueTagValue.key)
        )
        rows = (await self._session.execute(statement)).all()
        return [(row[0], int(row[1]), int(row[2])) for row in rows]

    async def tag_values(self, issue_id: int, key: str) -> list[IssueTagValue]:
        statement = (
            select(IssueTagValue)
            .where(IssueTagValue.issue_id == issue_id, IssueTagValue.key == key)
            .order_by(IssueTagValue.count.desc(), IssueTagValue.value)
        )
        return list((await self._session.scalars(statement)).all())

    async def stats(self, issue_id: int) -> list[IssueStatBucket]:
        statement = (
            select(IssueStatBucket)
            .where(IssueStatBucket.issue_id == issue_id)
            .order_by(IssueStatBucket.bucket)
        )
        return list((await self._session.scalars(statement)).all())


def parse_period(value: str) -> int:
    from erivo.api.errors import DomainError

    try:
        number = int(value[:-1])
        unit = value[-1]
        seconds = number * {"h": 3600, "d": 86400, "m": 60, "w": 604800}[unit]
        if not 0 < seconds <= 366 * 86400:
            raise ValueError
    except (ValueError, KeyError):
        raise DomainError(400, "invalid_period", "Invalid statsPeriod") from None
    return seconds


def decode_cursor(cursor: str, column_name: str) -> Any:
    from erivo.api.pagination import decode

    if column_name in ("first_seen", "last_seen"):
        return decode(cursor, datetime.fromisoformat)
    return decode(cursor, int)
