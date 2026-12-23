import asyncio
import hashlib
import hmac
import logging
import re
import time
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatch, fnmatchcase
from itertools import batched
from typing import Any, cast
from uuid import UUID

import orjson
from pydantic import JsonValue, ValidationError
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.autofix.repository import AutoFixRepository, Signal
from erivo.domains.cron.service import CronService
from erivo.domains.events.storage import FileStorage
from erivo.domains.ingest.buffer import Entry, EventBuffer
from erivo.domains.ingest.service import ERROR_ITEM_TYPES
from erivo.domains.issues.models import TRIAGE_STATE_KEY
from erivo.domains.issues.repository import IssueRepository
from erivo.domains.pipeline.feedback import parse_feedback
from erivo.domains.pipeline.normalize import Normalized, normalize
from erivo.domains.pipeline.repository import EventRecord, PipelineRepository
from erivo.domains.pipeline.sampling import allowed_count
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.projects.ownership import OwnershipRepository
from erivo.domains.projects.repository import ProjectRepository
from erivo.domains.projects.schemas import GROUPING_RULE_KEYS, GroupingRules, OwnershipOut
from erivo.domains.telemetry.ingest import (
    TelemetryRecord,
    parse_metrics,
    parse_session_aggregates,
    parse_telemetry,
)
from erivo.domains.telemetry.models import CheckIn, MetricPoint
from erivo.domains.telemetry.repository import TelemetryRepository
from erivo.domains.telemetry.spans import SpanBatch, StreamedSpanRepository, parse_spans

logger = logging.getLogger(__name__)


IssueKey = tuple[int, bytes]


@dataclass(frozen=True, slots=True)
class PreparedTelemetry:
    entry: Entry
    records: list[TelemetryRecord]
    metrics: list[MetricPoint]
    spans: SpanBatch | None = None


@dataclass(frozen=True, slots=True)
class PreparedBatch:
    attachments: list[tuple[Entry, str]]
    events: list[Normalized]
    telemetry: list[PreparedTelemetry]


def _validate_telemetry_batch_limit(entry: Entry) -> None:
    if entry.type in ("span", "log", "sessions"):
        raw = orjson.loads(entry.payload)
        key = "aggregates" if entry.type == "sessions" else "items"
        items = cast(dict[str, object], raw).get(key) if isinstance(raw, dict) else raw
        count = len(cast(list[object], items)) if isinstance(items, list) else 0
        # Don't retain the decoded tree during parsing or in an exception traceback.
        del raw, items
        if count > 1000:
            raise ValueError(f"Too many records in {entry.type} item (limit: 1000)")


def _normalize_security(
    entry: Entry, scrubber: Scrubber, rules: GroupingRules | None
) -> Normalized:
    report: JsonValue = orjson.loads(entry.payload)
    csp = report.get("csp-report") if isinstance(report, dict) else None
    if not isinstance(csp, dict):
        raise ValueError("Unsupported browser security report")
    directive = csp.get("effective-directive") or csp.get("violated-directive")
    names = directive.split(maxsplit=1) if isinstance(directive, str) else []
    # Do not keep page URLs, policy strings or script samples: they can contain secrets.
    message = "Content Security Policy violation"
    if names and re.fullmatch(r"[a-z][a-z-]{0,63}", names[0]):
        message += f": {names[0]}"
    return normalize(
        entry,
        orjson.dumps({"message": message, "platform": "javascript", "logger": "csp"}),
        scrubber,
        rules=rules,
    )


def _matching_owners(event: Normalized, rules: list[OwnershipOut]) -> Iterator[OwnershipOut]:
    imported: defaultdict[str, list[OwnershipOut]] = defaultdict(list)
    for rule in rules:
        if rule.source is not None:
            imported[rule.source].append(rule)
        elif _match_manual(event, rule):
            yield rule

    for path in event.group.ownership_paths:
        for source_rules in imported.values():
            # Earlier patterns do not apply if the last matching owner loses access.
            for rule in reversed(source_rules):
                if _codeowners_match(path, rule.pattern):
                    yield rule
                    break


def _match_manual(event: Normalized, rule: OwnershipOut) -> bool:
    pattern = rule.pattern
    if rule.matcher == "transaction":
        value = event.transaction or ""
    elif rule.matcher == "path":
        value = str(event.group.metadata.get("filename") or event.group.culprit)
    elif rule.matcher == "culprit":
        value = event.group.culprit
    elif rule.matcher == "title":
        value = event.group.title
    else:
        key, _, pattern = pattern.partition(":")
        value = event.tags.get(key, "")
    return fnmatch(value, pattern)


def _codeowners_match(path: str, pattern: str) -> bool:
    if len(path) > 1024 or "://" in path:
        return False
    parts = path.replace("\\", "/").removeprefix("./").strip("/").split("/")
    if not parts[-1] or ".." in parts:
        return False
    glob = pattern.strip("/")
    directory = pattern.endswith("/")
    if not pattern.startswith("/") and "/" not in glob:
        return any(fnmatchcase(part, glob) for part in (parts[:-1] if directory else parts))

    # Keep reachable path offsets: ** can consume zero or more complete components.
    offsets = {0}
    for segment in glob.split("/"):
        if segment == "**":
            offsets = set(range(min(offsets), len(parts) + 1))
        else:
            offsets = {
                index + 1
                for index in offsets
                if index < len(parts) and fnmatchcase(parts[index], segment)
            }
        if not offsets:
            return False
    return min(offsets) < len(parts) if directory else len(parts) in offsets


class IngestPipelineService:
    def __init__(
        self,
        database: Database,
        buffer: EventBuffer,
        storage: FileStorage,
        symbolicator: Symbolicator,
        redis: Redis,
        settings: Settings,
    ) -> None:
        self._database = database
        self._buffer = buffer
        self._storage = storage
        self._symbolicator = symbolicator
        self._redis = redis
        self._settings = settings

    async def persist_batch(self, batch: list[Entry]) -> None:
        prepared = await self._prepare(batch)
        async with self._database.transaction() as session:
            repository = PipelineRepository(session)
            project_repo = ProjectRepository(session)
            projects = await project_repo.lock_many(
                {event.entry.project_id for event in prepared.events}
                | {
                    item.entry.project_id
                    for item in prepared.telemetry
                    if item.spans or item.entry.type in ("transaction", "check_in")
                }
            )
            # Use the first delivery for both rows so they expire together.
            candidates: dict[tuple[int, UUID], Normalized] = {}
            for event in prepared.events:
                if event.entry.project_id in projects:
                    candidates.setdefault((event.entry.project_id, event.event_id), event)
            # Reserve before counting: even unsampled events must not count twice on replay.
            accepted = await repository.reserve_events(list(candidates.values()))
            events = [event for key, event in candidates.items() if key in accepted]
            mapping, new_issues = await self._resolve_issues(
                repository, OwnershipRepository(session), events
            )
            groups: defaultdict[int, list[Normalized]] = defaultdict(list)
            for event in events:
                key = (event.entry.project_id, event.group.hash)
                groups[mapping[key]].append(event)

            signals: list[Signal] = []
            states = await repository.update_issues(groups)
            stored = await repository.stored_counts(groups)
            records: list[EventRecord] = []
            for issue_id, group in sorted(groups.items()):
                project = projects[group[0].entry.project_id]
                is_new = issue_id in new_issues
                status, meta = states[issue_id]
                if is_new:
                    repository.enqueue_notification(project, issue_id, "new_issue", group[0])
                    signals.append(Signal(project.id, issue_id, "new_issue", group[0].event_id))
                elif status in ("resolved", "ignored"):
                    regression = await self._maybe_reopen(
                        repository, IssueRepository(session), project, issue_id, status, meta, group
                    )

                    if regression is not None:
                        signals.append(Signal(project.id, issue_id, "regression", regression))

                records.extend(self._sample_events(stored, project, issue_id, group, is_new))

            await repository.persist_buckets(groups)
            await self._persist_tags(repository, groups)
            await AutoFixRepository(session).enqueue(signals)
            await repository.insert_occurrences(groups, projects)
            await repository.copy_events(records)
            await repository.persist_releases_outcomes(events, projects)
            await repository.insert_attachments(prepared.attachments)
            await self._persist_telemetry(
                session,
                repository,
                TelemetryRepository(session),
                StreamedSpanRepository(session),
                [
                    item
                    for item in prepared.telemetry
                    if item.entry.project_id in projects
                    or (not item.spans and item.entry.type != "check_in")
                ],
            )

        try:
            await self.after_commit(groups, new_issues, projects)
        except Exception:
            logger.exception("post_commit_side_effect_failed")

    async def _maybe_reopen(
        self,
        repository: PipelineRepository,
        issues: IssueRepository,
        project: Project,
        issue_id: int,
        status: str,
        meta: dict[str, Any],
        events: list[Normalized],
    ) -> UUID | None:
        trigger = None
        # update_issues holds the issue row lock until commit, including the notification.
        if status == "ignored":
            if not await self._snooze_expired(issues, issue_id, meta, events):
                return
        else:
            trigger = await self._regression_trigger(repository, project, meta, events)
            if trigger is None:
                return
            repository.enqueue_notification(project, issue_id, "regression", trigger)
        await repository.reopen_issue(
            issue_id,
            {
                key: value
                for key, value in meta.items()
                if key not in ("statusDetails", TRIAGE_STATE_KEY)
            },
        )

        return trigger.event_id if trigger is not None else None

    async def _regression_trigger(
        self,
        repository: PipelineRepository,
        project: Project,
        meta: dict[str, Any],
        events: list[Normalized],
    ) -> Normalized | None:
        details = meta.get("statusDetails", {})
        named_release = details.get("resolveInRelease")
        if named_release:
            state = meta[TRIAGE_STATE_KEY]
            cutoff = datetime.fromisoformat(state["releaseDate"])
            release_id_at_resolution = state["releaseId"]
        elif details.get("resolveInNextRelease"):
            cutoff = datetime.fromisoformat(details["resolvedAt"])
            release_id_at_resolution = details.get("releaseIdAtResolution")
        else:
            return events[0]

        known = await repository.first_seen_releases(
            project.organization_id, {event.release for event in events if event.release}
        )
        for event in events:
            if not event.release:
                continue
            previous = known.get(event.release)
            if previous is None:
                return event
            first_seen, release_id = previous
            if first_seen.tzinfo is None:
                first_seen = first_seen.replace(tzinfo=UTC)
            if named_release:
                regressed = (first_seen, release_id) >= (cutoff, release_id_at_resolution)
            else:
                regressed = first_seen > cutoff or (
                    release_id_at_resolution is not None
                    and first_seen == cutoff.replace(microsecond=0)
                    and release_id > release_id_at_resolution
                )
            if regressed:
                return event
        return None

    async def _snooze_expired(
        self,
        issues: IssueRepository,
        issue_id: int,
        meta: dict[str, Any],
        events: list[Normalized],
    ) -> bool:
        details = meta.get("statusDetails", {})
        until = details.get("ignoreUntil")
        if until is not None and max(event.received for event in events) >= datetime.fromisoformat(
            until
        ):
            return True
        if TRIAGE_STATE_KEY not in meta:
            return False
        state = meta[TRIAGE_STATE_KEY]
        start = datetime.fromisoformat(state["startedAt"])
        recent = [event for event in events if event.received >= start]
        if not recent:
            return False

        progress = dict(state)
        if threshold := details.get("ignoreCount"):
            progress["events"] = state.get("events", 0) + len(recent)
            if progress["events"] >= threshold:
                return True
        if threshold := details.get("ignoreUserCount"):
            secret = self._settings.SECRET_KEY.encode()
            # Scope the persisted pseudonyms to this issue, not the global HLL.
            previous = set(state.get("users", []))
            users = previous | {
                hmac.digest(secret, f"{issue_id}:{event.user_key}".encode(), "sha256")[:16].hex()
                for event in recent
                if event.user_key
            }
            if len(users) >= threshold:
                return True
            if users != previous:
                progress["users"] = sorted(users)
        if progress != state:
            await issues.update(issue_id, meta={**meta, TRIAGE_STATE_KEY: progress})
        return False

    async def _resolve_issues(
        self,
        repository: PipelineRepository,
        ownership: OwnershipRepository,
        events: list[Normalized],
    ) -> tuple[dict[IssueKey, int], set[int]]:
        first_events: dict[IssueKey, Normalized] = {}
        for event in events:
            first_events.setdefault((event.entry.project_id, event.group.hash), event)

        mapping = await repository.find_issues(list(first_events))
        missing: defaultdict[int, list[Normalized]] = defaultdict(list)
        for key, event in sorted(first_events.items()):
            if key not in mapping:
                missing[key[0]].append(event)

        new_issues: set[int] = set()
        for project_id, pending in missing.items():
            rules = await ownership.list_rules(project_id, active=True)
            eligibility: dict[tuple[int | None, int | None], bool] = {}
            candidates: list[tuple[Normalized, OwnershipOut | None]] = []
            for event in pending:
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
                candidates.append((event, owner))
            created = await repository.create_issues(project_id, candidates)
            mapping.update(created)
            new_issues.update(created.values())
        return mapping, new_issues

    async def _persist_tags(
        self, repository: PipelineRepository, groups: dict[int, list[Normalized]]
    ) -> None:
        values: defaultdict[tuple[int, str], dict[str, list[datetime]]] = defaultdict(dict)
        for issue_id, events in groups.items():
            for event in events:
                for key, value in event.tags.items():
                    values[issue_id, key].setdefault(value, []).append(event.timestamp)

        # Bound the number of high-cardinality keys fetched at once. All issue rows
        # are locked until commit, so concurrent batches cannot race the cap.
        cap = self._settings.TAG_VALUES_PER_KEY_CAP
        for keys in batched(sorted(values), 128, strict=False):
            known = await repository.known_tags(keys)
            rows: list[dict[str, Any]] = []
            for issue_id, key in keys:
                existing = known.get((issue_id, key), set())
                for value, times in sorted(values[issue_id, key].items()):
                    if value not in existing:
                        if len(existing) >= cap:
                            continue
                        existing.add(value)
                    rows.append(
                        {
                            "issue_id": issue_id,
                            "key": key,
                            "value": value,
                            "count": len(times),
                            "first_seen": min(times),
                            "last_seen": max(times),
                        }
                    )
            if rows:
                await repository.upsert_tags(rows)

    def _sample_events(
        self,
        stored: dict[tuple[int, datetime], int],
        project: Project,
        issue_id: int,
        events: list[Normalized],
        is_new: bool,
    ) -> list[EventRecord]:
        limit = self._settings.STORE_PER_ISSUE_HOURLY
        configured = project.settings.get("store_per_issue_hourly")
        if configured is not None:
            limit = int(configured)

        by_hour: defaultdict[datetime, list[Normalized]] = defaultdict(list)
        for event in events:
            by_hour[event.receive_hour].append(event)

        records: list[EventRecord] = []
        for hour, items in sorted(by_hour.items()):
            previous = stored.get((issue_id, hour), 0)
            count = allowed_count(previous, len(items), limit, is_new)
            if 1 < count < len(items):
                from erivo.domains.pipeline.sampling import select_examples

                examples = select_examples(items, count)
            else:
                examples = items[:count]
            records.extend(EventRecord.from_event(event, issue_id) for event in examples)
        return records

    @staticmethod
    async def _persist_telemetry(
        session: AsyncSession,
        repository: PipelineRepository,
        telemetry: TelemetryRepository,
        streamed_spans: StreamedSpanRepository,
        items: list[PreparedTelemetry],
    ) -> None:
        accepted = await repository.reserve_telemetry([item.entry for item in items])
        rows: list[TelemetryRecord] = []
        points: list[MetricPoint] = []
        spans: list[tuple[Entry, SpanBatch]] = []
        for item in items:
            key = (item.entry.project_id, item.entry.delivery_id)
            if key in accepted:
                accepted.remove(key)
                rows.extend(item.records)
                points.extend(item.metrics)
                if item.spans:
                    spans.append((item.entry, item.spans))
        checks = [row for row in rows if isinstance(row, CheckIn)]
        if checks:
            await CronService.record_check_ins(session, checks)
        await telemetry.save(rows)
        await telemetry.save_metrics(points)
        await streamed_spans.save(spans)

    async def _prepare(self, batch: list[Entry]) -> PreparedBatch:
        project_ids = {entry.project_id for entry in batch}
        async with self._database.session() as session:
            settings = await ProjectRepository(session).settings_for(project_ids)
        scrubbers: dict[int, Scrubber] = {}
        rules: dict[int, GroupingRules] = {}
        for project_id in project_ids:
            config = settings.get(project_id, {})
            scrub: JsonValue = config.get("scrub")
            scrubbers[project_id] = Scrubber(scrub if isinstance(scrub, dict) else None)
            if any(key in config for key in GROUPING_RULE_KEYS):
                try:
                    rules[project_id] = GroupingRules.from_settings(config)
                except ValidationError:
                    # Settings saved before rule validation must not poison event deliveries.
                    logger.warning("invalid_grouping_rules project_id=%s", project_id)
        attachments = await asyncio.gather(
            *(self._store_attachment(entry) for entry in batch if entry.type == "attachment")
        )
        errors = [entry for entry in batch if entry.type in ERROR_ITEM_TYPES]
        payloads = await asyncio.gather(
            *(self._symbolicator.symbolicate(entry) for entry in errors if entry.type != "security")
        )

        def normalize_errors() -> list[Normalized]:
            # Keep batch order for sampling and triage, including interleaved CSP reports.
            mapped = iter(payloads)
            result: list[Normalized] = []
            for entry in errors:
                scrubber = scrubbers[entry.project_id]
                grouping_rules = rules.get(entry.project_id)
                if entry.type == "security":
                    result.append(_normalize_security(entry, scrubber, grouping_rules))
                    continue
                result.append(
                    normalize(
                        entry,
                        next(mapped),
                        scrubber,
                        grouping=settings.get(entry.project_id, {}).get("grouping", "default"),
                        rules=grouping_rules,
                    )
                )
            return result

        events = await asyncio.to_thread(normalize_errors) if errors else []
        telemetry = await asyncio.gather(
            *(
                asyncio.to_thread(self._decode_telemetry, entry, scrubbers[entry.project_id])
                for entry in batch
                if entry.type not in ERROR_ITEM_TYPES and entry.type != "attachment"
            )
        )
        return PreparedBatch(
            attachments=list(attachments), events=events, telemetry=list(telemetry)
        )

    @staticmethod
    def _decode_telemetry(entry: Entry, scrubber: Scrubber) -> PreparedTelemetry:
        if entry.type == "feedback":
            report = parse_feedback(entry, scrubber)
            return PreparedTelemetry(entry, [report] if report is not None else [], [])
        _validate_telemetry_batch_limit(entry)
        if entry.type == "span":
            spans = parse_spans(entry, scrubber)
            if not spans:
                raise ValueError("No valid spans")
            return PreparedTelemetry(entry, [], [], spans)
        if entry.type == "trace_metric":
            points = parse_metrics(entry, scrubber)
            if not points:
                raise ValueError("No valid metric samples")
            return PreparedTelemetry(entry, [], points)
        if entry.type == "log":
            from erivo.domains.telemetry.ingest import parse_logs

            records: list[TelemetryRecord] = list(parse_logs(entry, scrubber))
        elif entry.type == "sessions":
            return PreparedTelemetry(entry, list(parse_session_aggregates(entry, scrubber)), [])
        else:
            record = parse_telemetry(entry, scrubber)
            records = [record] if record is not None else []
        if not records:
            message = (
                "No valid log records"
                if entry.type == "log"
                else "Invalid or unsupported telemetry payload"
            )
            raise ValueError(message)
        return PreparedTelemetry(entry, records, [])

    async def _store_attachment(self, entry: Entry) -> tuple[Entry, str]:
        digest = hashlib.sha256(entry.payload).hexdigest()
        key = f"attachments/{entry.project_id}/{entry.event_id}/{entry.delivery_id}/{digest}"
        await self._storage.put(key, entry.payload)
        return entry, key

    async def after_commit(
        self,
        groups: dict[int, list[Normalized]],
        new_issues: set[int],
        projects: dict[int, Project],
    ) -> None:
        minute = int(time.time() // 60)
        by_org: defaultdict[int, list[dict[str, Any]]] = defaultdict(list)
        async with self._redis.pipeline(transaction=False) as pipe:
            for issue_id, events in sorted(groups.items()):
                users = {event.user_key for event in events if event.user_key}
                if users:
                    pipe.pfadd(f"users:{issue_id}", *users)
                    pipe.expire(f"users:{issue_id}", self._settings.ISSUE_RETENTION_DAYS * 86400)
                    pipe.sadd("users:dirty", issue_id)
                project_id = events[0].entry.project_id
                for key in (
                    f"freq:issue:{issue_id}:{minute}",
                    f"freq:project:{project_id}:{minute}",
                ):
                    pipe.incrby(key, len(events))
                    pipe.expire(key, 7200)
                pipe.sadd(f"freq:active:{project_id}", issue_id)
                pipe.expire(f"freq:active:{project_id}", 7200)
                organization_id = projects[project_id].organization_id
                by_org[organization_id].append(
                    {
                        "id": str(issue_id),
                        "projectId": str(project_id),
                        "type": "issue.created" if issue_id in new_issues else "issue.updated",
                        "count": len(events),
                    }
                )
            for organization_id, items in by_org.items():
                pipe.publish(
                    f"live:{organization_id}",
                    orjson.dumps({"type": "batch", "issues": items}),
                )
            await pipe.execute()

    async def process(self, batch: list[Entry]) -> None:
        if not batch:
            return
        for attempt in range(2):
            try:
                await self.persist_batch(batch)
                break
            except Exception as exc:
                if attempt == 0:
                    await asyncio.sleep(0.05)
                    continue
                logger.exception("batch_failed")
                if len(batch) > 1:
                    middle = len(batch) // 2
                    await self.process(batch[:middle])
                    await self.process(batch[middle:])
                else:
                    await self._buffer.dead(batch[0], type(exc).__name__, 2)
                return
        await self._buffer.ack(batch)

    async def run(self, stop: asyncio.Event) -> None:
        last_claim = 0.0
        while not stop.is_set():
            try:
                now = time.monotonic()
                if now - last_claim >= 30:
                    await self.process(
                        await self._buffer.reclaim(
                            self._settings.PIPELINE_BATCH_SIZE,
                            self._settings.PIPELINE_MAX_DELIVERIES,
                        )
                    )
                    last_claim = now
                batch = await self._buffer.take(
                    self._settings.PIPELINE_BATCH_SIZE,
                    self._settings.PIPELINE_BATCH_MAX_WAIT_MS,
                )
                await self.process(batch)
            except Exception:
                logger.exception("pipeline_loop_failed")
                await asyncio.sleep(1)
