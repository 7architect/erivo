import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from erivo.api.errors import DomainError, not_found
from erivo.api.pagination import decode, encode
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.investigation.evidence import as_utc, event_evidence
from erivo.domains.investigation.models import InvestigationRun
from erivo.domains.investigation.provider import InvestigationProvider
from erivo.domains.investigation.repository import RUN_LEASE, InvestigationRepository
from erivo.domains.investigation.schemas import (
    DeploymentEvidence,
    InvestigationLinks,
    InvestigationOut,
    InvestigationReport,
    Recommendation,
    Trigger,
)
from erivo.domains.issues.access import IssueAccess


@dataclass(frozen=True, slots=True)
class InvestigationPage:
    items: list[InvestigationOut]
    previous: str | None
    next: str | None
    has_previous: bool
    has_next: bool


def _result(run: InvestigationRun) -> InvestigationOut:
    result = InvestigationOut.model_validate(run)
    result.created_at = as_utc(result.created_at)
    if result.finished_at is not None:
        result.finished_at = as_utc(result.finished_at)
    if result.status == "running" and result.created_at <= datetime.now(UTC) - RUN_LEASE:
        result.status = "interrupted"
    return result


class InvestigationService:
    def __init__(self, database: Database, http: httpx.AsyncClient, settings: Settings) -> None:
        self._database = database
        self._auto = settings.AI_AUTO_INVESTIGATE
        self._provider = InvestigationProvider(
            http,
            settings.AI_BASE_URL,
            settings.AI_API_KEY,
            settings.AI_MODEL,
        )

    async def history(
        self,
        user: AuthenticatedUser,
        issue_id: int,
        org: str | None,
        limit: int,
        cursor: str | None,
    ) -> InvestigationPage:
        async with self._database.session() as session:
            await IssueAccess(session).require(user, issue_id, org)
            anchor = decode(cursor, int) if cursor else None
            if anchor and not 0 < anchor.value <= 2**63 - 1:
                raise DomainError(400, "invalid_cursor", "Invalid cursor")
            previous = bool(anchor and anchor.previous)
            rows = await InvestigationRepository(session).history(
                issue_id, limit + 1, anchor.value if anchor else None, previous
            )
        has_extra = len(rows) > limit
        rows = rows[:limit]
        if previous:
            rows.reverse()
        return InvestigationPage(
            items=[_result(row) for row in rows],
            previous=encode(rows[0].id, rows[0].id, True) if rows else None,
            next=encode(rows[-1].id, rows[-1].id) if rows else None,
            has_previous=bool(rows) and (has_extra if previous else bool(anchor)),
            has_next=bool(rows) and (bool(anchor) if previous else has_extra),
        )

    async def start(
        self, user: AuthenticatedUser, issue_id: int, org: str | None
    ) -> InvestigationOut:
        async with self._database.session() as session:
            await IssueAccess(session).require(user, issue_id, org, write=True)
        run = await self._investigate(issue_id, "manual")
        if run is None:
            raise not_found()
        return _result(run)

    async def check_due(self) -> None:
        if not self._auto:
            return
        async with self._database.session() as session:
            issues = await InvestigationRepository(session).due(
                datetime.now(UTC) - timedelta(hours=1), 5
            )
        for issue_id in issues:
            await self._investigate(issue_id, "auto")

    async def _investigate(self, issue_id: int, trigger: Trigger) -> InvestigationRun | None:
        async with self._database.transaction() as session:
            run, claimed = await InvestigationRepository(session).claim(
                issue_id, trigger, datetime.now(UTC)
            )
        if not claimed or run is None:
            return run
        # No DB transaction spans decompression or HTTP. Provider failure leaves local evidence.
        report = await self._collect(issue_id)
        if report is not None:
            await self._provider.prioritize(report)
        async with self._database.transaction() as session:
            return await InvestigationRepository(session).finish(
                run.id, datetime.now(UTC), report.model_dump(mode="json") if report else None
            )

    async def _collect(self, issue_id: int) -> InvestigationReport | None:
        async with self._database.session() as session:
            repository = InvestigationRepository(session)
            row = await repository.issue(issue_id)
            if row is None:
                return None
            issue, project_slug, organization_id = row
            samples = await repository.events(issue)
            deployments = await repository.deployments(issue)
            last_regression = await repository.regression(issue_id)
        events = await asyncio.to_thread(lambda: [event_evidence(*sample) for sample in samples])
        unique_deployments = [pair for pair in dict.fromkeys(deployments) if any(pair)]
        releases = list(dict.fromkeys(release for _, release in unique_deployments if release))
        environments = {environment for environment, _ in unique_deployments if environment}
        recommendations: list[Recommendation] = []
        if last_regression is not None:
            recommendations.append("verify_regression")
        if any(frame.in_app for event in events for frame in event.frames):
            recommendations.append("inspect_application_frames")
        if events:
            recommendations.append("inspect_saved_event")
            if not any(event.frames for event in events):
                recommendations.append("collect_stack_trace")
        else:
            recommendations.append("collect_event_sample")
        if len(releases) > 1:
            recommendations.append("compare_releases")
        if len(environments) > 1:
            recommendations.append("compare_environments")
        return InvestigationReport(
            times_seen=issue.times_seen,
            first_seen=as_utc(issue.first_seen),
            last_seen=as_utc(issue.last_seen),
            events=events,
            deployments=[
                DeploymentEvidence(environment=env, release=rel) for env, rel in unique_deployments
            ],
            last_regression_at=as_utc(last_regression) if last_regression else None,
            multiple_sampled_releases=len(releases) > 1,
            recommendations=recommendations,
            links=InvestigationLinks(
                organization_id=organization_id,
                project_slug=project_slug,
                issue_id=issue_id,
                event_ids=[item.event_id for item in events],
                releases=releases,
            ),
        )
