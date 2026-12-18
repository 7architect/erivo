from dataclasses import dataclass

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.api.errors import DomainError, not_found
from erivo.api.pagination import encode
from erivo.core.db import Database
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.issues.access import IssueAccess
from erivo.domains.issues.models import IssueComment, IssueStatBucket, IssueViewFilters
from erivo.domains.issues.repository import IssueRepository, IssueWithProject
from erivo.domains.issues.schemas import (
    IssueOut,
    IssueUpdate,
    TagSummaryOut,
    TagValueOut,
    ViewIn,
    ViewOut,
)
from erivo.domains.issues.search import IssueFilters
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.projects.models import Project


@dataclass(frozen=True, slots=True)
class IssuePage:
    items: list[IssueOut]
    previous: str | None
    next: str | None
    has_previous: bool
    has_next: bool


class IssueService:
    def __init__(self, database: Database, redis: Redis) -> None:
        self._database = database
        self._redis = redis

    async def list_issues(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        filters: IssueFilters,
    ) -> IssuePage:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            result = await IssueRepository(session).search(
                user.id, organization.organization.id, filters
            )

        items = [
            IssueOut.from_issue(item, result.stats.get(item.issue.id)) for item in result.items
        ]
        sort_name = filters.sort_column.key
        previous = None
        next_cursor = None
        if result.items:
            first = result.items[0].issue
            last = result.items[-1].issue
            previous = encode(getattr(first, sort_name), first.id, True)
            next_cursor = encode(getattr(last, sort_name), last.id)
        return IssuePage(
            items=items,
            previous=previous,
            next=next_cursor,
            has_previous=result.has_extra if result.reverse else bool(filters.cursor),
            has_next=bool(filters.cursor) if result.reverse else result.has_extra,
        )

    async def filter_values(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        projects: list[str] | None,
        key: str | None,
    ) -> list[str]:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            return await IssueRepository(session).filter_values(
                organization.organization.id, projects, key
            )

    async def get(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        organization_ref: str | None = None,
    ) -> IssueOut:
        async with self._database.session() as session:
            issue = await IssueAccess(session).require(user, issue_id, organization_ref)
        return IssueOut.from_issue(issue)

    async def update(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        body: IssueUpdate,
        organization_ref: str | None = None,
    ) -> IssueOut:
        async with self._database.transaction() as session:
            issue = await self._update_in_session(
                session,
                user,
                issue_id,
                body,
                organization_ref,
            )
            return IssueOut.from_issue(issue)

    async def bulk_update(
        self,
        user: AuthenticatedUser,
        issue_ids: list[int],
        body: IssueUpdate,
        organization_ref: str | None = None,
    ) -> list[IssueOut]:
        async with self._database.transaction() as session:
            issues = [
                await self._update_in_session(
                    session,
                    user,
                    issue_id,
                    body,
                    organization_ref,
                )
                for issue_id in sorted(set(issue_ids))
            ]
            return [IssueOut.from_issue(issue) for issue in issues]

    async def list_views(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
    ) -> list[ViewOut]:
        async with self._database.session() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            rows = await IssueRepository(session).list_views(
                organization.organization.id,
                user.id,
            )
        return [ViewOut.model_validate(row) for row in rows]

    async def create_view(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        body: ViewIn,
    ) -> ViewOut:
        async with self._database.transaction() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            view = await IssueRepository(session).create_view(
                {
                    "organization_id": organization.organization.id,
                    "user_id": user.id,
                    "name": body.name,
                    "query": body.query,
                    "sort": body.sort,
                    "period": body.period,
                    "project_slug": body.project_slug,
                    "filters": IssueViewFilters(
                        project_slugs=body.project_slugs
                        if body.project_slugs is not None
                        else ([body.project_slug] if body.project_slug else []),
                        environments=body.environments,
                    ),
                    "shared": body.shared,
                }
            )
        return ViewOut.model_validate(view)

    async def delete_view(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        view_id: int,
    ) -> None:
        async with self._database.transaction() as session:
            organization = await OrganizationAccess(session).require(user, organization_ref)
            view = await IssueRepository(session).find_view(view_id)
            if (
                view is None
                or view.organization_id != organization.organization.id
                or view.user_id != user.id
            ):
                raise not_found()
            await IssueRepository(session).delete_view(view)

    async def merge(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        target_id: int,
        source_ids: list[int],
    ) -> IssueOut:
        sources = sorted(set(source_ids))
        if not sources:
            raise DomainError(400, "invalid_merge", "At least one source issue is required")
        if target_id in sources:
            raise DomainError(400, "invalid_merge", "Target issue cannot be a source")
        async with self._database.transaction() as session:
            organization = await OrganizationAccess(session).require(
                user,
                organization_ref,
                write=True,
            )
            issues = await IssueRepository(session).lock_many([target_id, *sources])
            if len(issues) != len(sources) + 1:
                raise not_found()
            by_id = {issue.id: issue for issue in issues}
            target = by_id[target_id]
            project = await session.get(Project, target.project_id)
            if project is None or project.organization_id != organization.organization.id:
                raise not_found()
            selected = [by_id[source_id] for source_id in sources]
            if any(issue.project_id != target.project_id for issue in selected):
                raise DomainError(
                    400,
                    "cross_project_merge",
                    "Issues can only be merged inside one project",
                )
            await IssueRepository(session).merge(target, selected)
        return await self.get(user, target_id, organization_ref)

    async def delete(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        organization_ref: str | None = None,
    ) -> None:
        async with self._database.transaction() as session:
            await IssueAccess(session).require(user, issue_id, organization_ref)
            await IssueRepository(session).delete_many([issue_id])

    async def bulk_delete(
        self,
        user: AuthenticatedUser,
        issue_ids: list[int],
        organization_ref: str | None = None,
    ) -> None:
        async with self._database.transaction() as session:
            access = IssueAccess(session)
            for issue_id in sorted(set(issue_ids)):
                await access.require(user, issue_id, organization_ref)
            await IssueRepository(session).delete_many(issue_ids)

    async def tags(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        organization_ref: str | None = None,
    ) -> list[TagSummaryOut]:
        async with self._database.session() as session:
            await IssueAccess(session).require(user, issue_id, organization_ref)
            rows = await IssueRepository(session).tag_summary(issue_id)
        return [
            TagSummaryOut(key=key, uniqueValues=unique, totalValues=total)
            for key, unique, total in rows
        ]

    async def tag_values(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        key: str,
    ) -> list[TagValueOut]:
        async with self._database.session() as session:
            await IssueAccess(session).require(user, issue_id)
            rows = await IssueRepository(session).tag_values(issue_id, key)
        return [
            TagValueOut(
                value=row.value,
                timesSeen=row.count,
                firstSeen=row.first_seen,
                lastSeen=row.last_seen,
            )
            for row in rows
        ]

    async def stats(self, user: AuthenticatedUser, issue_id: int) -> list[list[int]]:
        async with self._database.session() as session:
            issue = await IssueAccess(session).require(user, issue_id)
        async with self._database.analytics_session() as session:
            rows = await IssueRepository(session).stats(issue.issue.id)
        return [_stat(row) for row in rows]

    async def comments(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        organization_ref: str | None = None,
    ) -> list[tuple[IssueComment, str | None]]:
        async with self._database.session() as session:
            await IssueAccess(session).require(user, issue_id, organization_ref)
            return await IssueRepository(session).comments(issue_id)

    async def add_comment(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        body: str,
        organization_ref: str | None = None,
    ) -> tuple[IssueComment, str | None]:
        async with self._database.transaction() as session:
            await IssueAccess(session).require(
                user,
                issue_id,
                organization_ref,
                write=True,
            )
            comment = await IssueRepository(session).add_comment(
                issue_id,
                user.id,
                body,
            )
            return comment, user.email

    async def delete_comment(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        comment_id: int,
        organization_ref: str | None = None,
    ) -> None:
        async with self._database.transaction() as session:
            await IssueAccess(session).require(
                user,
                issue_id,
                organization_ref,
                write=True,
            )
            if not await IssueRepository(session).delete_comment(issue_id, comment_id):
                raise not_found()

    async def refresh_user_counts(self) -> None:
        identifiers = await self._redis.spop("users:dirty", 1000)
        if not identifiers:
            return
        try:
            async with self._database.transaction() as session:
                repository = IssueRepository(session)
                for identifier in identifiers:
                    issue_id = int(identifier)
                    count = int(await self._redis.pfcount(f"users:{issue_id}"))
                    await repository.set_user_count(issue_id, count)
        except Exception:
            await self._redis.sadd("users:dirty", *identifiers)
            raise

    async def _update_in_session(
        self,
        session: AsyncSession,
        user: AuthenticatedUser,
        issue_id: int,
        body: IssueUpdate,
        organization_ref: str | None,
    ) -> IssueWithProject:
        issue = await IssueAccess(session).require(
            user,
            issue_id,
            organization_ref,
            write=True,
        )
        set_assignee = "assigned_to" in body.model_fields_set
        assignee_id = await self._assignee_id(session, issue, body.assigned_to)
        await IssueRepository(session).update(
            issue_id,
            status=body.status,
            assignee_id=assignee_id,
            set_assignee=set_assignee,
        )
        await session.refresh(issue.issue)
        return issue

    async def _assignee_id(
        self,
        session: AsyncSession,
        issue: IssueWithProject,
        value: str | None,
    ) -> int | None:
        if value is None or value == "":
            return None
        user_id = _parse_assignee(value)
        if not await IssueRepository(session).member_exists(
            issue.organization_id,
            user_id,
        ):
            raise not_found()
        return user_id


def _stat(row: IssueStatBucket) -> list[int]:
    return [int(row.bucket.timestamp()), row.count]


def _parse_assignee(value: str) -> int:
    try:
        return int(value.removeprefix("user:"))
    except ValueError:
        raise DomainError(400, "invalid_assignee", "Invalid assignee") from None
