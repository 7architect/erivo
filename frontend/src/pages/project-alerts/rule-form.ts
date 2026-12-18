import type { FormState } from "react-hook-form";
import { z } from "zod";
import { alertActionTypes, alertRuleKinds, type AlertRule, type AlertRuleInput } from "@/entities/alert";

const actionSchema = z.object({
	type: z.enum(alertActionTypes),
	channelId: z.string().optional(),
	configured: z.array(z.string()).optional(),
	url: z.string(),
	secret: z.string(),
	to: z.string(),
	from: z.string(),
	token: z.string(),
	chat_id: z.string(),
}).superRefine((action, ctx) => {
	const required = action.type === "email" ? ["to"] as const
		: action.type === "telegram" ? ["chat_id", "token"] as const : ["url"] as const;
	for (const key of required) {
		if (!action[key].trim() && !action.configured?.includes(key)) {
			ctx.addIssue({ code: "custom", path: [key], message: "common.required" });
		}
	}
	if ((action.type === "webhook" || action.type === "slack") && action.url.trim()
		&& !z.httpUrl().safeParse(action.url.trim()).success) {
		ctx.addIssue({ code: "custom", path: ["url"], message: "alerts.invalidUrl" });
	}
});

export const metrics = ["error_rate", "p50_ms", "p95_ms", "p99_ms", "transactions"] as const;
export const levels = ["fatal", "error", "warning", "info", "debug"];

export const schema = z.object({
	name: z.string().trim().min(1).max(100),
	kind: z.enum(alertRuleKinds),
	level: z.string(),
	environment: z.string(),
	tags: z.array(z.object({ key: z.string(), value: z.string() })),
	scope: z.enum(["issue", "project"]),
	metric: z.enum(metrics),
	actions: z.array(actionSchema).min(1).max(10),
	cooldown: z.number().or(z.nan()),
	threshold: z.number().or(z.nan()),
	window_minutes: z.number().or(z.nan()),
	is_active: z.boolean(),
}).superRefine((values, ctx) => {
	if (values.kind === "metric" || values.kind === "uptime") return;
	const seen = new Set<string>();
	values.tags.forEach(({ key }, index) => {
		if (!key.trim() || seen.has(key)) {
			ctx.addIssue({ code: "custom", path: ["tags", index, "key"], message: key.trim() ? "alerts.duplicateTag" : "common.required" });
		}
		seen.add(key);
	});
});

export type FormValues = z.infer<typeof schema>;
export const emptyAction: FormValues["actions"][number] = { type: "webhook", url: "", secret: "", to: "", from: "", token: "", chat_id: "" };
export const emptyRule: FormValues = {
	name: "", kind: "new_issue", level: "", environment: "", tags: [], scope: "issue", metric: "error_rate",
	actions: [emptyAction], cooldown: 300, threshold: 1, window_minutes: 1, is_active: true,
};

export function fromRule(rule: AlertRule): FormValues {
	const { filters } = rule;
	return {
		name: rule.name,
		kind: rule.kind as FormValues["kind"],
		level: typeof filters.level === "string" ? filters.level : "",
		environment: typeof filters.environment === "string" ? filters.environment : "",
		tags: filters.tags && typeof filters.tags === "object"
			? Object.entries(filters.tags).map(([key, value]) => ({ key, value: String(value) })) : [],
		scope: filters.scope === "project" ? "project" : "issue",
		metric: z.enum(metrics).safeParse(filters.metric).data ?? "error_rate",
		actions: rule.actions.map((action) => ({
			...emptyAction,
			type: action.type as FormValues["actions"][number]["type"],
			channelId: typeof action.id === "string" ? action.id : undefined,
			configured: Array.isArray(action.configured) ? action.configured.filter((key) => typeof key === "string") : [],
			to: typeof action.to === "string" ? action.to : "",
			from: typeof action.from === "string" ? action.from : "",
			chat_id: typeof action.chat_id === "string" ? action.chat_id : "",
		})),
		cooldown: rule.cooldown,
		threshold: rule.threshold,
		window_minutes: rule.window_minutes,
		is_active: rule.is_active,
	};
}

export function toInput(values: FormValues, existing: AlertRule | null, dirty: FormState<FormValues>["dirtyFields"]): AlertRuleInput {
	const { kind } = values;
	const sameKind = existing?.kind === kind;
	const filters = sameKind ? { ...existing.filters } : {};
	const periodic = kind === "event_frequency" || kind === "metric";
	// Keep legacy fields as received, even if the form has no equivalent for their values.
	if (kind === "metric" && (!sameKind || dirty.metric)) filters.metric = values.metric;
	if (kind === "event_frequency" && (!sameKind || dirty.scope)) filters.scope = values.scope;
	if (kind !== "metric" && kind !== "uptime") {
		if (!sameKind || dirty.level) {
			if (values.level) filters.level = values.level;
			else delete filters.level;
		}
		if (!sameKind || dirty.tags) {
			if (values.tags.length) filters.tags = Object.fromEntries(values.tags.map(({ key, value }) => [key, value]));
			else delete filters.tags;
		}
	}
	if (kind !== "uptime" && (!sameKind || dirty.environment)) {
		if (values.environment) filters.environment = values.environment;
		else delete filters.environment;
	}
	return {
		name: sameKind && !dirty.name ? existing.name : values.name,
		kind,
		filters,
		actions: values.actions.map((action) => {
			const fields = { ...existing?.actions.find((item) => action.channelId && item.id === action.channelId) };
			delete fields.configured;
			return {
				...fields,
				id: action.channelId,
				type: action.type,
				...(["webhook", "slack"].includes(action.type) && { url: action.url.trim() || undefined }),
				...(action.type === "webhook" && { secret: action.secret.trim() || undefined }),
				...(action.type === "email" && { to: action.to, from: action.from || undefined }),
				...(action.type === "telegram" && { token: action.token.trim() || undefined, chat_id: action.chat_id }),
			};
		}),
		cooldown: kind === "uptime" ? existing?.cooldown ?? emptyRule.cooldown : values.cooldown,
		threshold: periodic ? values.threshold : existing?.threshold ?? emptyRule.threshold,
		window_minutes: periodic ? values.window_minutes : existing?.window_minutes ?? emptyRule.window_minutes,
		is_active: values.is_active,
	};
}
