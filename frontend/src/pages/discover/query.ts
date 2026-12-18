import type { Dataset, Filter, Query, Results, Window } from "./api";

export const fields = {
	events: ["level", "environment", "issue_id", "platform", "release"],
	transactions: ["name", "duration_ms", "status", "environment", "op", "trace_id", "span_id", "parent_span_id", "finished_at", "platform", "release"],
	logs: ["level", "body", "trace_id", "span_id"],
	metrics: ["name", "value", "metric_type", "unit", "trace_id", "span_id"],
};

export function numeric(dataset: Dataset, field: string) {
	return ["issue_id", "duration_ms", "value"].includes(field) || (dataset === "metrics" && field === "id");
}

export function dateField(field: string) {
	return ["timestamp", "received_at", "finished_at"].includes(field);
}

export function initial(dataset: Dataset): Query {
	return {
		dataset, time: { period: "24h" }, compare: null, filter: null, limit: 50, offset: 0,
		fields: [], group_by: [fields[dataset][0]], aggregates: [{ function: "count" }],
	};
}

export function validWindow(range: Window) {
	const duration = Date.parse(range.end) - Date.parse(range.start);
	return duration > 0 && duration <= 30 * 86400000;
}

function validField(field: string) {
	return field.length <= 128 && /^[\w./:@-]+$/.test(field) && field !== "attr." && field !== "tag.";
}

function filterProblem(dataset: Dataset, root: Filter) {
	let count = 0;
	function check(node: Filter, level: number): string | undefined {
		if (++count > 32 || level > 4) return "discover.treeLimit";
		if ("children" in node) {
			for (const child of node.children) {
				const problem = check(child, level + 1);
				if (problem) return problem;
			}
			return;
		}
		const { field, op, value } = node;
		if (!validField(field)) return "discover.invalidKey";
		if (op === "exists" || op === "not_exists") return;
		if (value == null) return "discover.invalid";
		if (typeof value === "string" && [...value].length > 512) return "discover.textLimit";
		if (numeric(dataset, field) && field !== "value" && !Number.isSafeInteger(value)) return "discover.integer";
		if ((field === "trace_id" || (field === "id" && dataset !== "metrics")) &&
			!/^([\da-f]{32}|[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12})$/i.test(String(value))) return "discover.invalidUuid";
	}
	return check(root, 1);
}

export function validation(query: Query) {
	const { time, compare, filter, aggregates = [], fields = [], group_by = [] } = query;
	if ((time && "start" in time && !validWindow(time)) || (compare && compare !== "previous" && !validWindow(compare))) return "discover.rangeError";
	const columns = [...fields, ...group_by];
	const keys = aggregates.map((item) => `${item.function}(${item.field ?? ""})`);
	if (!columns.every(validField) || aggregates.some((item) => item.field != null && !validField(item.field))) return "discover.invalidKey";
	if (new Set(columns).size !== columns.length || new Set(keys).size !== keys.length) return "discover.invalid";
	if (filter) return filterProblem(query.dataset, filter);
}

export function drilldown(query: Query, page: Results["current"], row: Results["current"]["rows"][number]): Query {
	const conditions: Filter[] = [];
	if (query.filter?.op === "and" && query.filter.children.length + (query.group_by?.length ?? 0) <= 8) {
		conditions.push(...query.filter.children);
	} else if (query.filter) {
		conditions.push(query.filter);
	}
	for (const field of query.group_by ?? []) {
		const value = row.values[field];
		conditions.push(value == null ? { field, op: "not_exists" } : { field, op: "eq", value });
	}
	return {
		...initial(query.dataset), aggregates: [], group_by: [], limit: query.limit,
		time: { start: page.start, end: page.end },
		filter: conditions.length > 1 ? { op: "and", children: conditions } : conditions[0] ?? null,
	};
}
