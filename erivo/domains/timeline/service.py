import asyncio
from collections.abc import Iterator, Sequence
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from heapq import nsmallest
from typing import TypedDict, Unpack, cast
from urllib.parse import quote
from uuid import UUID

import orjson
import zstandard

from erivo.api.errors import not_found
from erivo.core.db import Database
from erivo.domains.identity.entities import AuthenticatedUser
from erivo.domains.organizations.access import OrganizationAccess
from erivo.domains.projects.access import ProjectAccess
from erivo.domains.projects.models import Project
from erivo.domains.timeline.models import TimelineItem, TimelineKind, TimelineOut, TimelineScope
from erivo.domains.timeline.relationships import link_items
from erivo.domains.timeline.repository import (
    ERROR_SCAN_LIMIT,
    ITEM_LIMIT,
    ErrorRow,
    TimelineRepository,
    TransactionRow,
    project_ids,
)

# Bound work even when stored events approach the maximum ingest payload size.
_ERROR_DECODE_BUDGET = 32 * 1024 * 1024


class TimelineService:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def timeline(
        self,
        user: AuthenticatedUser,
        organization_ref: str,
        trace_id: UUID,
        *,
        scope: TimelineScope,
        project_ref: str | None = None,
    ) -> TimelineOut:
        async with self._database.session() as session:
            anchor = None
            if project_ref is not None:
                anchor = await ProjectAccess(session).require(user, organization_ref, project_ref)
                organization_id = anchor.organization_id
            else:
                organization = await OrganizationAccess(session).require(user, organization_ref)
                organization_id = organization.organization.id
                organization_ref = organization.organization.slug
                scope = "organization"
            projects = project_ids(organization_id, user.id, superuser=user.is_superuser)
            if anchor is not None and scope == "project":
                projects = projects.where(Project.id == anchor.id)

            repository = TimelineRepository(session, projects)
            items, truncated = await self._collect(repository, organization_ref, trace_id)

        if not items and not truncated:
            raise not_found()
        return TimelineOut(
            trace_id=trace_id,
            scope=scope,
            items=items,
            service_map=link_items(items),
            truncated=truncated,
        )

    async def _collect(
        self,
        repository: TimelineRepository,
        org: str,
        trace_id: UUID,
    ) -> tuple[list[TimelineItem], bool]:
        items, truncated = await _collect_transactions(repository, org, trace_id)
        errors, replay_refs, errors_truncated = await _collect_errors(repository, org, trace_id)
        items.extend(errors)
        truncated |= errors_truncated

        for project, slug, id_, timestamp, body, level, span_id in await repository.logs(trace_id):
            items.append(
                _item(
                    org,
                    project,
                    slug,
                    "log",
                    str(id_),
                    timestamp,
                    body,
                    f"logs/?trace_id={trace_id}",
                    level=level,
                    span_id=_span_id(span_id),
                )
            )
        for project, slug, id_, timestamp in await repository.replays(trace_id, replay_refs):
            items.append(
                _item(
                    org, project, slug, "replay", str(id_), timestamp, "Replay", f"replays/{id_}/"
                )
            )
        for project, slug, id_, timestamp, transaction_id, nested_id in await repository.profiles(
            trace_id
        ):
            items.append(
                _item(
                    org,
                    project,
                    slug,
                    "profile",
                    str(id_),
                    timestamp,
                    "Profile",
                    f"profiles/{id_}/",
                    transaction_id=transaction_id or _uuid(nested_id),
                )
            )

        # Keep a canonical item for each key (e.g. duplicated historic span or event IDs).
        by_key: dict[str, TimelineItem] = {}
        for item in sorted(items, key=_order):
            by_key.setdefault(item.key, item)
        return list(by_key.values())[:ITEM_LIMIT], truncated or len(items) > ITEM_LIMIT


class _ItemFields(TypedDict, total=False):
    span_id: str | None
    parent_span_id: str | None
    issue_id: int
    transaction_id: UUID | None
    duration_ms: int | None
    level: str


def _item(
    org: str,
    project: int,
    slug: str,
    kind: TimelineKind,
    id_: str,
    timestamp: datetime,
    title: str,
    path: str,
    **fields: Unpack[_ItemFields],
) -> TimelineItem:
    return TimelineItem(
        key=f"{project}:{kind}:{id_}",
        kind=kind,
        id=id_,
        timestamp=_utc(timestamp),
        project_id=project,
        project_slug=slug,
        title=title[:500],
        href=f"/api/0/projects/{quote(org, safe='')}/{quote(slug, safe='')}/{path}",
        **fields,
    )


def _order(item: TimelineItem) -> tuple[datetime, int, str, str]:
    return item.timestamp, item.project_id, item.kind, item.id


async def _collect_transactions(
    repository: TimelineRepository,
    org: str,
    trace_id: UUID,
) -> tuple[list[TimelineItem], bool]:
    items: list[TimelineItem] = []
    truncated = False
    async with aclosing(repository.transactions(trace_id)) as rows:
        count = 0
        async for row in rows:
            if count == ITEM_LIMIT:
                truncated = True
                break
            count += 1
            for item in _transaction_items(row, org):
                items.append(item)
                if len(items) == 2 * ITEM_LIMIT:
                    items = nsmallest(ITEM_LIMIT, items, key=_order)
                    truncated = True
    return items, truncated


def _transaction_items(row: TransactionRow, org: str) -> Iterator[TimelineItem]:
    project, slug, id_, start, name, raw_span, raw_parent, duration, spans, source, root = row
    span_id = _span_id(raw_span)
    path = f"transactions/{id_}/"
    streamed = source == "erivo.streamed_span"
    if not streamed or (span_id is not None and _span_id(root) == span_id):
        kind: TimelineKind = "span" if streamed else "transaction"
        yield _item(
            org,
            project,
            slug,
            kind,
            span_id if streamed and span_id else str(id_),
            start,
            name,
            path,
            span_id=span_id,
            parent_span_id=_span_id(raw_parent),
            transaction_id=id_,
            duration_ms=duration,
        )
    for value in cast(list[object], spans) if isinstance(spans, list) else ():
        span = _dict(value)
        child_id = _span_id(span.get("span_id"))
        if child_id is None or child_id == span_id:
            continue
        timestamp = _timestamp(span.get("start_timestamp")) or _utc(start)
        end = _timestamp(span.get("end_timestamp") or span.get("timestamp"))
        yield _item(
            org,
            project,
            slug,
            "span",
            child_id,
            timestamp,
            _text(span.get("description")) or _text(span.get("op")) or "Span",
            path,
            span_id=child_id,
            parent_span_id=_span_id(span.get("parent_span_id")),
            transaction_id=id_,
            duration_ms=max(0, (end - timestamp) // timedelta(milliseconds=1)) if end else None,
        )


async def _collect_errors(
    repository: TimelineRepository,
    org: str,
    trace_id: UUID,
) -> tuple[list[TimelineItem], set[tuple[int, UUID]], bool]:
    errors: list[TimelineItem] = []
    replay_refs: set[tuple[int, UUID]] = set()
    scanned = 0
    budget = _ERROR_DECODE_BUDGET
    truncated = False
    async with aclosing(repository.errors()) as batches:
        async for batch in batches:
            remaining = ERROR_SCAN_LIMIT - scanned
            truncated |= len(batch) > remaining
            batch = batch[:remaining]
            matches, refs, used, budget_exhausted = await asyncio.to_thread(
                _error_items, batch, org, trace_id, budget
            )
            errors.extend(matches)
            replay_refs.update(refs)
            scanned += len(batch)
            budget -= used
            if budget_exhausted:
                truncated = True
                break
    return errors, replay_refs, truncated


def _error_items(
    batch: Sequence[ErrorRow],
    org: str,
    trace_id: UUID,
    budget: int,
) -> tuple[list[TimelineItem], set[tuple[int, UUID]], int, bool]:
    items: list[TimelineItem] = []
    replay_refs: set[tuple[int, UUID]] = set()
    used = 0
    decompressor = zstandard.ZstdDecompressor()
    for id_, project, slug, issue, timestamp, title, level, payload in batch:
        try:
            size = zstandard.frame_content_size(payload)
            if size < 0 or used + size > budget:
                return items, replay_refs, used, True
            used += size
            data = _dict(orjson.loads(decompressor.decompress(payload)))
        except (orjson.JSONDecodeError, zstandard.ZstdError):
            continue
        contexts = _dict(data.get("contexts"))
        trace = _dict(contexts.get("trace"))
        if _uuid(trace.get("trace_id")) != trace_id:
            continue
        items.append(
            _item(
                org,
                project,
                slug,
                "error",
                str(id_),
                timestamp,
                title,
                f"events/{id_}/",
                issue_id=issue,
                level=level,
                span_id=_span_id(trace.get("span_id")),
                parent_span_id=_span_id(trace.get("parent_span_id")),
            )
        )
        if replay_id := _replay_ref(contexts, data.get("tags")):
            replay_refs.add((project, replay_id))
    return items, replay_refs, used, False


def _replay_ref(contexts: dict[str, object], tags: object) -> UUID | None:
    if replay_id := _uuid(_dict(contexts.get("replay")).get("replay_id")):
        return replay_id
    if not isinstance(tags, list):
        return _uuid(_dict(tags).get("replayId"))
    for entry in cast(list[object], tags):
        if isinstance(entry, list):
            pair = cast(list[object], entry)
            if len(pair) == 2 and pair[0] == "replayId":
                return _uuid(pair[1])
    return None


def _dict(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _uuid(value: object) -> UUID | None:
    if isinstance(value, str) and len(value) in (32, 36):
        try:
            return UUID(value)
        except ValueError:
            pass
    return None


def _span_id(value: object) -> str | None:
    if isinstance(value, str) and len(value) == 16:
        value = value.lower()
        if all(char in "0123456789abcdef" for char in value):
            return value
    return None


def _utc(timestamp: datetime) -> datetime:
    return timestamp.replace(tzinfo=UTC) if timestamp.tzinfo is None else timestamp.astimezone(UTC)


def _timestamp(value: object) -> datetime | None:
    try:
        if isinstance(value, str):
            return _utc(datetime.fromisoformat(value))
        if type(value) in (int, float):
            return datetime.fromtimestamp(cast(int | float, value), UTC)
    except (ValueError, OverflowError, OSError):
        pass
    return None
