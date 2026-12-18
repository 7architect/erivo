import asyncio
import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from erivo.api.errors import DomainError, not_found
from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.performance.events import (
    build_event,
    event_id,
    fingerprint,
    project_scrubber,
    transaction_events,
    utc,
)
from erivo.domains.performance.models import PerformanceRegression
from erivo.domains.performance.repository import PerformanceRepository, WindowStats
from erivo.domains.pipeline.normalize import Normalized
from erivo.domains.pipeline.repository import EventRecord, PipelineRepository
from erivo.domains.pipeline.sampling import allowed_count, select_examples
from erivo.domains.pipeline.service import _matching_owners  # pyright: ignore[reportPrivateUsage]
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.projects.models import Project
from erivo.domains.projects.ownership import OwnershipRepository
from erivo.domains.projects.repository import ProjectRepository
from erivo.domains.projects.schemas import OwnershipOut

logger = logging.getLogger(__name__)
_SCAN_INTERVAL = timedelta(minutes=5)
_SPAN_LOOKBACK = timedelta(minutes=30)
_CURRENT_WINDOW = timedelta(hours=1)
_BASELINE_WINDOW = timedelta(days=1)


class PerformanceService:
    def __init__(self, database: Database, settings: Settings) -> None:
        self._database = database
        self._settings = settings

    async def regressions(
        self, user: AuthenticatedUser, org: str, project: str, limit: int
    ) -> list[PerformanceRegression]:
        async with self._database.session() as session:
            allowed = await ProjectAccess(session).require(user, org, project)
            return await PerformanceRepository(session).regressions(allowed.id, limit)

    async def confirm(
        self, user: AuthenticatedUser, org: str, project: str, regression_id: int
    ) -> PerformanceRegression:
        async with self._database.transaction() as session:
            allowed = await ProjectAccess(session).require(user, org, project, write=True)
            if not await ProjectRepository(session).lock_many([allowed.id]):
                raise not_found()
            row = await PerformanceRepository(session).regression(allowed.id, regression_id)
            if row is None:
                raise not_found()
            if row.recovered_at is not None:
                raise DomainError(409, "conflict", "The performance regression has recovered")
            if row.confirmed_at is None:
                row.confirmed_at = datetime.now(UTC)
            return row

    async def check_due(self) -> None:
        """Check committed telemetry from Lite maintenance or the Pro scheduler."""
        now = datetime.now(UTC)
        slot = now.replace(minute=now.minute - now.minute % 5, second=0, microsecond=0)
        async with self._database.session() as session:
            project_ids = await PerformanceRepository(session).due_projects(slot)
        for project_id in project_ids:
            try:
                await self._check_project(project_id, now)
            except Exception:
                logger.exception("Performance check failed for project %s", project_id)

    async def _check_project(self, project_id: int, now: datetime) -> None:
        # A rolling overlap lets later standalone spans complete an N+1 pattern
        # in a row already read on an earlier run. Receipts make overlap harmless.
        async with self._database.session() as session:
            project = await session.get(Project, project_id)
        if project is None:
            return
        after: tuple[datetime, UUID] | None = None
        while True:
            async with self._database.session() as session:
                repo = PerformanceRepository(session)
                rows = await repo.transactions(project_id, now - _SPAN_LOOKBACK, now, after)
            if not rows:
                break
            last = rows[-1][0]
            after = (last.started_at, last.id)
            events = await asyncio.to_thread(transaction_events, rows, project)
            if not events:
                continue
            async with self._database.session() as session:
                seen = await PerformanceRepository(session).seen_events(
                    project_id, {event.event_id for event in events}
                )
            events = [event for event in events if event.event_id not in seen]
            if events:
                async with self._database.transaction() as session:
                    projects = ProjectRepository(session)
                    locked = (await projects.lock_many([project_id])).get(project_id)
                    if locked is not None:
                        # Reapply settings if they changed between detection and the write.
                        if locked.settings.get("scrub") != project.settings.get("scrub"):
                            events = [
                                event
                                for event in await asyncio.to_thread(
                                    transaction_events, rows, locked
                                )
                                if event.event_id not in seen
                            ]
                        await self._persist_events(
                            PipelineRepository(session),
                            OwnershipRepository(session),
                            locked,
                            events,
                        )

        await self._check_regression_window(project_id, now)

    async def _check_regression_window(self, project_id: int, now: datetime) -> None:
        window_end = (now - _SCAN_INTERVAL).replace(minute=0, second=0, microsecond=0)
        window_start = window_end - _CURRENT_WINDOW
        baseline_start = window_start - _BASELINE_WINDOW
        stats: list[WindowStats] = []
        async with self._database.session() as session:
            repo = PerformanceRepository(session)
            state = await repo.check(project_id)
            if (
                state is None
                or state.regression_window_end is None
                or utc(state.regression_window_end) < window_end
            ):
                stats = await repo.window_stats(
                    project_id, baseline_start, window_start, window_end
                )
        async with self._database.transaction() as session:
            projects = ProjectRepository(session)
            locked = (await projects.lock_many([project_id])).get(project_id)
            if locked is None:
                return
            repo = PerformanceRepository(session)
            state = await repo.check(project_id) or repo.add_check(project_id)
            if state.regression_window_end is None or utc(state.regression_window_end) < window_end:
                await self._record_regressions(
                    repo,
                    PipelineRepository(session),
                    OwnershipRepository(session),
                    locked,
                    now,
                    window_end,
                    stats,
                )
                state.regression_window_end = window_end
            if state.scanned_at is None or utc(state.scanned_at) < now:
                state.scanned_at = now

    async def _record_regressions(
        self,
        repo: PerformanceRepository,
        pipeline: PipelineRepository,
        ownership: OwnershipRepository,
        project: Project,
        now: datetime,
        end: datetime,
        stats: list[WindowStats],
    ) -> None:
        baseline = {
            (sample.transaction, sample.environment): sample
            for sample in stats
            if not sample.recent
        }
        active = await repo.active_regressions(project.id)
        scrubber = project_scrubber(project)
        pending: dict[bytes, tuple[dict[str, Any], Normalized]] = {}
        for current in (sample for sample in stats if sample.recent):
            key = (current.transaction, current.environment)
            previous = baseline.get(key)
            if previous is None:
                continue
            digest = fingerprint("p95_regression", *key)
            row = active.get(digest)
            evidence = {
                "window_start": end - _CURRENT_WINDOW,
                "window_end": end,
                "baseline_start": end - _CURRENT_WINDOW - _BASELINE_WINDOW,
                "current_p95_ms": current.p95_ms,
                "baseline_p95_ms": previous.p95_ms,
                "current_count": current.count,
                "baseline_count": previous.count,
            }
            if current.p95_ms - previous.p95_ms < 100 or current.p95_ms * 2 < previous.p95_ms * 3:
                if row is not None:
                    row.recovered_at = now
                continue
            event = build_event(
                project.id,
                scrubber,
                event_id(project.id, digest.hex(), end.isoformat()),
                digest,
                "p95_regression",
                end,
                now,
                current.transaction,
                environment=current.environment,
                evidence=evidence,
            )
            pending[digest] = (evidence, event)

        # Reserve once per DB transaction, including on PostgreSQL's COPY path.
        issue_ids = await self._persist_events(
            pipeline, ownership, project, [event for _, event in pending.values()]
        )
        for digest, (evidence, event) in pending.items():
            if digest not in issue_ids:
                continue
            values = {
                **evidence,
                "issue_id": issue_ids[digest],
                "transaction": event.transaction,
                "environment": event.environment,
            }
            if (row := active.get(digest)) is None:
                repo.save_regression({**values, "project_id": project.id, "fingerprint": digest})
            else:
                for key, value in values.items():
                    setattr(row, key, value)

    async def _persist_events(
        self,
        repo: PipelineRepository,
        ownership: OwnershipRepository,
        project: Project,
        events: list[Normalized],
    ) -> dict[bytes, int]:
        if not events:
            return {}
        candidates: dict[UUID, Normalized] = {}
        for event in events:
            candidates.setdefault(event.event_id, event)
        accepted = await repo.reserve_events(list(candidates.values()))
        accepted_events = [
            event for identity, event in candidates.items() if (project.id, identity) in accepted
        ]
        representatives: dict[tuple[int, bytes], Normalized] = {}
        for event in accepted_events:
            representatives.setdefault((project.id, event.group.hash), event)
        mapping = await repo.find_issues(list(representatives))
        missing = [event for key, event in representatives.items() if key not in mapping]
        new: set[int] = set()
        if missing:
            created = await repo.create_issues(
                project.id, await _owners(ownership, project.id, missing)
            )
            new = set(created.values())
            mapping.update(created)
        groups: defaultdict[int, list[Normalized]] = defaultdict(list)
        for event in accepted_events:
            groups[mapping[project.id, event.group.hash]].append(event)
        records: list[EventRecord] = []
        for issue_id, group in sorted(groups.items()):
            status, meta = await repo.update_issue(issue_id, group)
            if issue_id in new:
                repo.enqueue_notification(project, issue_id, "new_issue", group[0])
            elif status != "unresolved":
                await _reopen(repo, project, issue_id, status, meta, group)
            await repo.persist_buckets(issue_id, group)
            records.extend(await self._sample(repo, project, issue_id, group, issue_id in new))
        await repo.insert_occurrences(groups, {project.id: project})
        await repo.copy_events(records)
        return {digest: issue_id for (_, digest), issue_id in mapping.items()}

    async def _sample(
        self,
        repo: PipelineRepository,
        project: Project,
        issue_id: int,
        group: list[Normalized],
        is_new: bool,
    ) -> list[EventRecord]:
        by_hour: defaultdict[datetime, list[Normalized]] = defaultdict(list)
        for event in group:
            by_hour[event.receive_hour].append(event)
        limit = int(
            project.settings.get("store_per_issue_hourly", self._settings.STORE_PER_ISSUE_HOURLY)
        )
        records: list[EventRecord] = []
        for hour, events in sorted(by_hour.items()):
            previous = await repo.stored_count(issue_id, hour)
            count = allowed_count(previous, len(events), limit, is_new and not records)
            examples = select_examples(events, count) if 1 < count < len(events) else events[:count]
            records.extend(EventRecord.from_event(event, issue_id) for event in examples)
        return records


async def _owners(
    ownership: OwnershipRepository, project_id: int, events: list[Normalized]
) -> list[tuple[Normalized, OwnershipOut | None]]:
    rules = await ownership.list_rules(project_id, active=True)
    eligibility: dict[tuple[int | None, int | None], bool] = {}
    result: list[tuple[Normalized, OwnershipOut | None]] = []
    for event in events:
        owner = None
        for rule in _matching_owners(event, rules):
            target = (rule.assignee_user_id, rule.assignee_team_id)
            if target not in eligibility:
                eligibility[target] = await ownership.eligible_assignee(
                    project_id, user_id=target[0], team_id=target[1]
                )
            if eligibility[target]:
                owner = rule
                break
        result.append((event, owner))
    return result


async def _reopen(
    repo: PipelineRepository,
    project: Project,
    issue_id: int,
    status: str,
    meta: dict[str, Any],
    events: list[Normalized],
) -> None:
    details = meta.get("statusDetails", {})
    if status == "ignored":
        until = details.get("ignoreUntil")
        if until is None or max(event.received for event in events) < datetime.fromisoformat(until):
            return
    elif status == "resolved":
        trigger = events[0]
        if details.get("resolveInNextRelease"):
            trigger = await _next_release_event(repo, project, details, events)
            if trigger is None:
                return
        elif details:
            return  # Do not undo a conditional resolution we cannot evaluate.
        repo.enqueue_notification(project, issue_id, "regression", trigger)
    else:
        return
    await repo.reopen_issue(
        issue_id, {key: value for key, value in meta.items() if key != "statusDetails"}
    )


async def _next_release_event(
    repo: PipelineRepository, project: Project, details: dict[str, Any], events: list[Normalized]
) -> Normalized | None:
    cutoff = datetime.fromisoformat(details["resolvedAt"])
    cutoff_id = details.get("releaseIdAtResolution")
    known = await repo.first_seen_releases(
        project.organization_id, {event.release for event in events if event.release}
    )
    for event in events:
        if not event.release:
            continue
        seen = known.get(event.release)
        if seen is None:
            return event
        first_seen, release_id = seen
        if utc(first_seen) > cutoff or (
            cutoff_id is not None
            and utc(first_seen) == cutoff.replace(microsecond=0)
            and release_id > cutoff_id
        ):
            return event
    return None
