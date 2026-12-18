from collections import Counter, defaultdict
from uuid import UUID

from erivo.domains.timeline.models import ServiceEdge, ServiceMap, ServiceNode, TimelineItem


def link_items(items: list[TimelineItem]) -> ServiceMap:
    spans: dict[str, list[TimelineItem]] = defaultdict(list)
    transactions: dict[tuple[int, UUID], TimelineItem] = {}
    nodes: dict[int, ServiceNode] = {}
    for item in items:
        nodes[item.project_id] = ServiceNode(
            project_id=item.project_id, project_slug=item.project_slug
        )
        if item.kind == "transaction" and item.transaction_id is not None:
            transactions[item.project_id, item.transaction_id] = item
        if item.kind in ("transaction", "span") and item.span_id is not None:
            spans[item.span_id].append(item)

    parents: dict[str, TimelineItem] = {}
    for item in items:
        parent = _parent_for(item, spans, transactions)
        if parent is not None and parent.key != item.key:
            parents[item.key] = parent

    _remove_cycles(parents)
    edges: Counter[tuple[int, int]] = Counter()
    for item in items:
        if (parent := parents.get(item.key)) is None:
            continue
        item.parent_key = parent.key
        if item.kind in ("transaction", "span") and item.project_id != parent.project_id:
            edges[parent.project_id, item.project_id] += 1
    return ServiceMap(
        nodes=[nodes[id_] for id_ in sorted(nodes)],
        edges=[
            ServiceEdge(source_project_id=source, target_project_id=target, count=count)
            for (source, target), count in sorted(edges.items())
        ],
    )


def _parent_for(
    item: TimelineItem,
    spans: dict[str, list[TimelineItem]],
    transactions: dict[tuple[int, UUID], TimelineItem],
) -> TimelineItem | None:
    if item.kind == "profile":
        if item.transaction_id is not None:
            return transactions.get((item.project_id, item.transaction_id))
        return None
    span_id = item.parent_span_id
    if item.kind in ("error", "log"):
        span_id = item.span_id or span_id
    candidates = spans.get(span_id, []) if span_id else []
    local = [candidate for candidate in candidates if candidate.project_id == item.project_id]
    if local:
        # A classical transaction also represents its root span; prefer it when a
        # duplicate was persisted as a separate span in the same project.
        roots = [candidate for candidate in local if candidate.kind == "transaction"]
        candidates = roots or local
    # Do not guess which service is the parent when distinct services reused a span ID.
    return candidates[0] if len(candidates) == 1 else None


def _remove_cycles(parents: dict[str, TimelineItem]) -> None:
    visited: set[str] = set()
    for key in list(parents):
        path: set[str] = set()
        while key in parents and key not in visited:
            if key in path:
                # Drop the closing edge so malformed input cannot create a cyclic tree.
                del parents[key]
                break
            path.add(key)
            key = parents[key].key
        visited.update(path)
