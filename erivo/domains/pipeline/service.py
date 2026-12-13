import asyncio
import hashlib
import logging
import time
from collections import defaultdict
from typing import Any

import orjson
from cachetools import LRUCache
from redis.asyncio import Redis

from erivo.core.db import Database
from erivo.core.settings import Settings
from erivo.domains.events.storage import FileStorage
from erivo.domains.ingest.buffer import Entry, EventBuffer
from erivo.domains.pipeline.normalize import Normalized, normalize
from erivo.domains.pipeline.repository import IssueKey, PipelineRepository
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.pipeline.symbolication import Symbolicator
from erivo.domains.projects.models import Project
from erivo.domains.projects.repository import ProjectRepository
from erivo.domains.telemetry.ingest import (
    TelemetryRecord,
    parse_metrics,
    parse_telemetry,
)
from erivo.domains.telemetry.models import MetricPoint
from erivo.domains.telemetry.repository import TelemetryRepository

logger = logging.getLogger(__name__)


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
        self._cache: LRUCache[IssueKey, int] = LRUCache(maxsize=settings.FINGERPRINT_CACHE_SIZE)

    async def persist_batch(self, batch: list[Entry]) -> None:
        attachments, events, telemetry = await self._prepare(batch)

        async with self._database.transaction() as session:
            repository = PipelineRepository(session)
            projects = await repository.lock_projects(events)
            events = await repository.reserve_events(
                [event for event in events if event.entry.project_id in projects]
            )
            mapping, new = await repository.resolve_issues(
                events,
                self._cache,
            )
            groups: defaultdict[int, list[Normalized]] = defaultdict(list)
            for event in events:
                groups[mapping[(event.entry.project_id, event.group.hash)]].append(event)
            records, changes = await repository.persist_aggregates(
                groups,
                new,
                projects,
                self._settings.STORE_PER_ISSUE_HOURLY,
                self._settings.TAG_VALUES_PER_KEY_CAP,
            )
            await repository.copy_events(records)
            await repository.persist_releases_outcomes(events, projects)
            await repository.insert_attachments(attachments)
            accepted = await repository.reserve_telemetry([entry for entry, _, _ in telemetry])
            rows: list[TelemetryRecord] = []
            points: list[MetricPoint] = []
            for entry, telemetry_rows, metrics in telemetry:
                key = (entry.project_id, entry.delivery_id)
                if key in accepted:
                    accepted.remove(key)
                    rows.extend(telemetry_rows)
                    points.extend(metrics)
            await TelemetryRepository(session).save(rows)
            await TelemetryRepository(session).save_metrics(points)

        self._cache.update(mapping)
        try:
            await self.after_commit(groups, changes, projects)
        except Exception:
            logger.exception("post_commit_side_effect_failed")

    async def _prepare(
        self,
        batch: list[Entry],
    ) -> tuple[
        list[tuple[Entry, str]],
        list[Normalized],
        list[tuple[Entry, list[TelemetryRecord], list[MetricPoint]]],
    ]:
        project_ids = {entry.project_id for entry in batch}
        async with self._database.session() as session:
            settings = await ProjectRepository(session).settings_for(project_ids)
        scrubbers: dict[int, Scrubber] = {}
        for project_id in project_ids:
            config = settings.get(project_id, {}).get("scrub")
            scrubbers[project_id] = Scrubber(config if isinstance(config, dict) else None)
        attachments = await asyncio.gather(
            *(self._store_attachment(entry) for entry in batch if entry.type == "attachment")
        )
        events = await asyncio.gather(
            *(
                self._normalize(entry, scrubbers[entry.project_id])
                for entry in batch
                if entry.type == "event"
            )
        )
        telemetry = await asyncio.gather(
            *(
                asyncio.to_thread(self._decode_telemetry, entry, scrubbers[entry.project_id])
                for entry in batch
                if entry.type not in ("event", "attachment")
            )
        )
        return list(attachments), list(events), list(telemetry)

    @staticmethod
    def _decode_telemetry(
        entry: Entry, scrubber: Scrubber
    ) -> tuple[Entry, list[TelemetryRecord], list[MetricPoint]]:
        if entry.type == "trace_metric":
            points = parse_metrics(entry, scrubber)
            if not points:
                raise ValueError("No valid metric samples")
            return entry, [], points
        record = parse_telemetry(entry, scrubber)
        if record is None:
            raise ValueError("Invalid or unsupported telemetry payload")
        return entry, [record], []

    async def _store_attachment(self, entry: Entry) -> tuple[Entry, str]:
        digest = hashlib.sha256(entry.payload).hexdigest()
        key = f"attachments/{entry.project_id}/{entry.event_id}/{entry.delivery_id}/{digest}"
        await self._storage.put(key, entry.payload)
        return entry, key

    async def _normalize(self, entry: Entry, scrubber: Scrubber) -> Normalized:
        payload = await self._symbolicator.symbolicate(entry)
        return await asyncio.to_thread(normalize, entry, payload, scrubber)

    async def after_commit(
        self,
        groups: dict[int, list[Normalized]],
        changes: list[dict[str, Any]],
        projects: dict[int, Project],
    ) -> None:
        minute = int(time.time() // 60)
        by_org: defaultdict[int, list[dict[str, Any]]] = defaultdict(list)
        async with self._redis.pipeline(transaction=False) as pipe:
            for issue_id, events in groups.items():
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
            for change in changes:
                organization_id = projects[int(change["projectId"])].organization_id
                by_org[organization_id].append(change)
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
