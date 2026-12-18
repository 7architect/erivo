import type { TraceDetail } from "@/entities/transaction";
import { parseApiDate } from "@/shared/lib/format";

type Transaction = TraceDetail["transactions"][number];
export type TraceRow = Transaction & { depth: number; offset: number; service: string };

export function traceTree(transactions: Transaction[]) {
	const ordered = [...transactions].sort((a, b) => parseApiDate(a.startedAt) - parseApiDate(b.startedAt));
	const origin = ordered.length ? parseApiDate(ordered[0].startedAt) : 0;
	// A downstream transaction usually references the caller's HTTP span, not its root.
	const owners = new Map<string, Transaction>();
	for (const item of ordered) {
		if (item.span_id) owners.set(item.span_id, item);
		for (const span of item.spans) {
			if (typeof span.span_id === "string" && !owners.has(span.span_id)) owners.set(span.span_id, item);
		}
	}
	const children = new Map<Transaction, Transaction[]>();
	const roots: Transaction[] = [];
	for (const item of ordered) {
		const parent = item.parentSpanId && owners.get(item.parentSpanId);
		if (!parent || parent === item) {
			roots.push(item);
		} else {
			const siblings = children.get(parent) ?? [];
			siblings.push(item);
			children.set(parent, siblings);
		}
	}

	const rows: TraceRow[] = [];
	const visited = new Set<Transaction>();
	function visit(item: Transaction, depth: number) {
		if (visited.has(item)) return;
		visited.add(item);
		const tag = item.tags["service.name"];
		const service = typeof tag === "string" && tag.trim() ? tag : item.project_slug;
		rows.push({ ...item, depth, offset: parseApiDate(item.startedAt) - origin, service });
		for (const child of children.get(item) ?? []) visit(child, depth + 1);
	}
	for (const root of roots) visit(root, 0);
	// Malformed cycles have no root. Keep their transactions reachable.
	for (const item of ordered) visit(item, 0);
	return rows;
}
