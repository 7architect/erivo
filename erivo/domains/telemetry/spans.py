from collections import defaultdict
from datetime import UTC, datetime
from typing import Any, cast
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import orjson
from sqlalchemy import inspect, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from erivo.core.sql import for_update, insert_for
from erivo.domains.ingest.buffer import Entry
from erivo.domains.pipeline.normalize import timestamp
from erivo.domains.pipeline.scrub import Scrubber
from erivo.domains.telemetry.models import Transaction

Span = dict[str, Any]
SpanBatch = dict[UUID, list[Span]]
TraceKey = tuple[int, UUID]
SegmentKey = tuple[int, UUID, str]
_STREAMED_TYPE = "erivo.streamed_span"


def _span_id(value: object) -> str | None:
    if isinstance(value, str) and len(value) == 16:
        value = value.lower()
        if value != "0" * 16 and all(char in "0123456789abcdef" for char in value):
            return value
    return None


def _dict(value: Any) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _trace_id(value: object) -> UUID | None:
    if isinstance(value, str) and len(value) <= 45:
        try:
            trace = UUID(value)
            return trace if trace.int else None
        except ValueError:
            pass
    return None


def _timestamp(value: object, received: datetime) -> float:
    return timestamp(value if isinstance(value, (str, float, int)) else None, received).timestamp()


def _attributes(value: Any) -> dict[str, Any]:
    return {
        key: attr["value"] if isinstance(attr, dict) and {"value", "type"} <= attr.keys() else attr
        for key, attr in _dict(value).items()
    }


def parse_spans(entry: Entry, scrubber: Scrubber) -> SpanBatch:
    raw = _dict(orjson.loads(entry.payload))
    items = raw.get("items", [raw])
    if not isinstance(items, list):
        return {}
    received = datetime.fromtimestamp(entry.received_ms / 1000, UTC)
    traces: dict[UUID, list[Span]] = defaultdict(list)
    for value in cast(list[object], items):
        item = _dict(value)
        if _span_id(item.get("span_id")) is None:
            continue
        span = cast(Span, scrubber.scrub(item))
        trace = _trace_id(span.get("trace_id"))
        span_id = _span_id(span.get("span_id"))
        if trace is None or span_id is None:
            continue
        start = _timestamp(span.get("start_timestamp"), received)
        finished = span.get("end_timestamp", span.get("timestamp"))
        end = _timestamp(finished, received) if finished is not None else start
        data = _dict(span.get("data")) | _attributes(span.get("attributes"))
        span.update(
            trace_id=trace.hex,
            span_id=span_id,
            parent_span_id=_span_id(span.get("parent_span_id")),
            segment_id=_span_id(span.get("segment_id")) or _span_id(data.get("sentry.segment.id")),
            description=span.get("name") or span.get("description"),
            op=span.get("op") or data.get("sentry.op"),
            start_timestamp=start,
            timestamp=max(start, end),
            data=data,
        )
        traces[trace].append(span)
    return traces


def _segment_groups(
    spans: dict[str, Span], anchors: dict[str, str] | None = None
) -> dict[str, list[Span]]:
    # Without a segment ID, follow the parent chain up to the nearest root
    # or missing parent. Cache resolutions and stop on malformed cycles.
    resolved = dict(anchors or {})
    groups: dict[str, list[Span]] = defaultdict(list)
    for span_id, span in spans.items():
        path: dict[str, int] = {}
        current = span_id
        while current not in resolved and current in spans:
            if current in path:
                segment_id = min(node for node, depth in path.items() if depth >= path[current])
                break
            path[current] = len(path)
            node = spans[current]
            if node.get("is_segment") is True:
                segment_id = current
                break
            if segment := _span_id(node.get("segment_id")):
                segment_id = segment
                break
            parent = _span_id(node.get("parent_span_id"))
            if parent is None:
                segment_id = current
                break
            current = parent
        else:
            segment_id = resolved.get(current, current)
        resolved.update(dict.fromkeys(path, segment_id))
        groups[segment_id].append(span)
    return groups


def _text(value: object) -> str | None:
    return value[:512] if isinstance(value, str) and value else None


def _update_segment(row: Transaction, root: Span | None, spans: list[Span]) -> None:
    source = root if root is not None else spans[0]
    data = source["data"]
    start = source["start_timestamp"]
    end = source["timestamp"]
    row.started_at = datetime.fromtimestamp(start, UTC)
    row.finished_at = datetime.fromtimestamp(end, UTC) if root is not None else None
    row.duration_ms = round((end - start) * 1000) if root is not None else None
    row.parent_span_id = root.get("parent_span_id") if root is not None else None
    row.name = _text(source.get("description")) or ("unknown" if root else "Incomplete segment")
    row.op = _text(source.get("op")) if root is not None else None
    row.status = _text(root.get("status")) if root is not None else None
    row.platform = _text(source.get("platform") or data.get("sentry.platform"))
    row.release = _text(source.get("release") or data.get("sentry.release"))
    row.environment = _text(source.get("environment") or data.get("sentry.environment"))
    row.tags = dict(_dict(source.get("tags")))
    if service := _text(data.get("service.name")):
        row.tags["service.name"] = service
    row.measurements = _dict(source.get("measurements"))
    row.payload = {"type": _STREAMED_TYPE, "root": root}
    row.spans = spans


def _is_streamed(row: Transaction) -> bool:
    if (
        set(row.payload) != {"type", "root"}
        or row.payload["type"] != _STREAMED_TYPE
        or _span_id(row.span_id) is None
    ):
        return False
    root = row.payload["root"]
    return root is None or _dict(root).get("span_id") == row.span_id


def _append_children(row: Transaction, children: list[Span]) -> None:
    # Classic spans win on overlap, and the original SDK payload remains untouched.
    seen = {_span_id(_dict(span).get("span_id")) for span in row.spans}
    new: list[Span] = []
    for span in children:
        span_id = _span_id(span.get("span_id"))
        if span_id is not None and span_id not in seen:
            new.append(span)
            seen.add(span_id)
    if new:
        row.spans = [*row.spans, *new]


def _classic_anchors(classic: dict[str, Transaction]) -> dict[str, str]:
    # A classic root (or one of its already attached children) ends the parent walk.
    anchors = {span_id: span_id for span_id in classic}
    for segment_id, owner in classic.items():
        for child in owner.spans:
            if child_id := _span_id(_dict(child).get("span_id")):
                anchors.setdefault(child_id, segment_id)
    return anchors


class StreamedSpanRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _insert(self, rows: list[dict[str, Any]]) -> set[UUID]:
        statement = (
            insert_for(self._session, Transaction)
            .on_conflict_do_nothing(index_elements=[Transaction.id])
            .returning(Transaction.id)
        )
        return set(await self._session.scalars(statement, rows))

    async def save_transactions(self, rows: list[dict[str, Any]]) -> None:
        # A client-provided transaction payload cannot claim internal storage provenance.
        for row in rows:
            if row["payload"].get("type") == _STREAMED_TYPE:
                row["payload"] = row["payload"] | {"type": "transaction"}
        accepted: set[UUID] = set()
        pending = rows
        while pending:
            inserted = await self._insert(pending)
            accepted.update(inserted)
            candidates = {row["id"] for row in pending if row["id"] not in inserted}
            if not candidates:
                break
            statement = (
                select(Transaction).where(Transaction.id.in_(candidates)).order_by(Transaction.id)
            )
            for row in await self._session.scalars(for_update(statement, self._session)):
                if _is_streamed(row):
                    # The SDK event ID belongs to the classic transaction. Relocate only our
                    # synthetic row; future merge uses project/trace/segment, not its PK.
                    row.id = uuid4()
                else:
                    candidates.discard(row.id)
            # Include conflicts that disappeared before acquiring the lock: a concurrent
            # stream merge may delete a partial segment after finding its real root.
            pending = [row for row in pending if row["id"] in candidates]

        await self._adopt_segments(rows, accepted)

    async def _adopt_segments(self, rows: list[dict[str, Any]], accepted: set[UUID]) -> None:
        owners: dict[SegmentKey, UUID] = {}
        for row in rows:
            event_id = row["id"]
            if event_id not in accepted:
                continue
            accepted.remove(event_id)  # Only the first row for an SDK event ID was inserted.
            if isinstance(row["trace_id"], UUID) and (span_id := _span_id(row["span_id"])):
                owners.setdefault((row["project_id"], row["trace_id"], span_id), event_id)
        if not owners:
            return
        # Ordinary classic writes only probe for a synthetic row with the same segment key.
        statement = (
            select(Transaction)
            .where(
                tuple_(Transaction.project_id, Transaction.trace_id, Transaction.span_id).in_(
                    list(owners)
                ),
                Transaction.trace_id.in_({trace_id for _, trace_id, _ in owners}),
                Transaction.payload["type"].as_string() == _STREAMED_TYPE,
            )
            .order_by(Transaction.id)
        )
        for row in await self._session.scalars(for_update(statement, self._session)):
            if row.trace_id is None or row.span_id is None or not _is_streamed(row):
                continue
            owner = await self._session.get(
                Transaction, owners[row.project_id, row.trace_id, row.span_id]
            )
            if owner is not None:
                _append_children(owner, row.spans)
                await self._session.delete(row)

    async def save(self, batches: list[tuple[Entry, SpanBatch]]) -> None:
        if not batches:
            return
        incoming: dict[TraceKey, list[Span]] = defaultdict(list)
        received: dict[TraceKey, datetime] = {}
        for entry, batch in batches:
            for trace_id, spans in batch.items():
                key = (entry.project_id, trace_id)
                incoming[key].extend(spans)
                received.setdefault(key, datetime.fromtimestamp(entry.received_ms / 1000, UTC))
        # The project lock serializes streamed writers. Row locks also serialize PK
        # relocation by the classic writer, which may be from a different project.
        statement = (
            select(Transaction)
            .where(tuple_(Transaction.project_id, Transaction.trace_id).in_(list(incoming)))
            .order_by(Transaction.id)
        )
        stored: dict[TraceKey, dict[str, Transaction]] = defaultdict(dict)
        classic: dict[TraceKey, dict[str, Transaction]] = defaultdict(dict)
        for row in await self._session.scalars(for_update(statement, self._session)):
            if row.trace_id is None or (span_id := _span_id(row.span_id)) is None:
                continue
            candidates = stored if _is_streamed(row) else classic
            candidates[row.project_id, row.trace_id].setdefault(span_id, row)

        new: list[Transaction] = []
        for key, spans in incoming.items():
            new.extend(
                await self._merge_trace(key, stored[key], classic[key], spans, received[key])
            )
        if new:
            attrs = inspect(Transaction).column_attrs.keys()
            rows = [{key: getattr(row, key) for key in attrs} for row in new]
            # A classic transaction may already own the deterministic UUID, even in a
            # different project. Claim only free PKs and retry collisions with fresh IDs.
            while rows:
                inserted = await self._insert(rows)
                rows = [row | {"id": uuid4()} for row in rows if row["id"] not in inserted]

    async def _merge_trace(
        self,
        key: TraceKey,
        existing: dict[str, Transaction],
        classic: dict[str, Transaction],
        incoming: list[Span],
        received: datetime,
    ) -> list[Transaction]:
        spans: dict[str, Span] = {}
        for row in existing.values():
            if (root := row.payload["root"]) is not None:
                spans[root["span_id"]] = root
            spans.update(
                (span_id, span)
                for span in map(_dict, row.spans)
                if (span_id := _span_id(span.get("span_id")))
            )
        stored_count = len(spans)
        for span in incoming:
            spans.setdefault(span["span_id"], span)
        if len(spans) == stored_count and not classic:
            return []

        project_id, trace_id = key
        new: list[Transaction] = []
        for segment_id, members in _segment_groups(spans, _classic_anchors(classic)).items():
            root = next((span for span in members if span["span_id"] == segment_id), None)
            children = sorted(
                (span for span in members if span is not root),
                key=lambda span: (span["start_timestamp"], span["span_id"]),
            )
            if (owner := classic.get(segment_id)) is not None:
                _append_children(owner, children)
                continue  # Delete any matching synthetic segment below.
            row = existing.pop(segment_id, None)
            if row is None:
                row = Transaction(
                    id=uuid5(NAMESPACE_URL, f"erivo/span/{project_id}/{trace_id.hex}/{segment_id}"),
                    project_id=project_id,
                    trace_id=trace_id,
                    span_id=segment_id,
                    received_at=received,
                )
                new.append(row)
            elif row.payload["root"] == root and row.spans == children:
                continue
            _update_segment(row, root, children)
        for row in existing.values():
            await self._session.delete(row)
        return new
