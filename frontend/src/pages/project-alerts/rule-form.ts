import type { FormState } from "react-hook-form";
import { z } from "zod";
import { alertActionTypes, alertRuleKinds, type AlertRule, type AlertRuleInput } from "@/entities/alert";

export const ruleKinds = [...alertRuleKinds, "cron"] as const;
export const channelTypes = [...alertActionTypes, "jira", "linear", "pagerduty"] as const;
export const channelFields = {
	email: ["to", "from"],
	webhook: ["url", "secret"],
	slack: ["url"],
	telegram: ["chat_id", "token"],
	jira: ["jira_site", "jira_email", "jira_project_key", "jira_issue_type_id", "jira_recovery_transition_id", "token"],
	linear: ["linear_team_id", "linear_recovery_state_id", "token"],
	pagerduty: ["token"],
} as const;

const jiraId = z.string().regex(/^[1-9][0-9]{0,19}$/);
const formats: Partial<Record<typeof channelFields[keyof typeof channelFields][number], z.ZodType>> = {
	jira_site: z.string().regex(/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/),
	jira_email: z.email().max(254),
	jira_project_key: z.string().regex(/^[A-Z][A-Z0-9]{1,49}$/),
	jira_issue_type_id: jiraId,
	jira_recovery_transition_id: jiraId,
	linear_team_id: z.guid(),
	linear_recovery_state_id: z.guid(),
	url: z.httpUrl(),
};

const actionSchema = z.object({
	type: z.enum(channelTypes),
	channelId: z.string().optional(),
	configured: z.array(z.string()).optional(),
	url: z.string(),
	secret: z.string(),
	to: z.string(),
	from: z.string(),
	token: z.string(),
	chat_id: z.string(),
	jira_site: z.string(),
	jira_email: z.string(),
	jira_project_key: z.string(),
	jira_issue_type_id: z.string(),
	jira_recovery_transition_id: z.string(),
	linear_team_id: z.string(),
	linear_recovery_state_id: z.string(),
}).superRefine((action, ctx) => {
	for (const key of channelFields[action.type]) {
		const value = action[key].trim();
		if (!value && key !== "secret" && key !== "from" && !action.configured?.includes(key)) {
			ctx.addIssue({ code: "custom", path: [key], message: "common.required" });
		} else if (value && formats[key]?.safeParse(value).success === false) {
			ctx.addIssue({ code: "custom", path: [key], message: key === "url" ? "alerts.invalidUrl" : "common.invalidValue" });
		}
	}
});

const incidentFields = z.object({
	operator: z.enum(["gte", "lte"]),
	comparison: z.enum(["absolute", "difference", "percent_change"]),
	no_data: z.enum(["keep", "recover", "open"]),
	notify_recovery: z.boolean(),
	recovery_threshold: z.number().nullish(),
	escalation_minutes: z.number().nullish(),
});

export function incidentSettings(value: unknown) {
	return incidentFields.parse({
		operator: "gte", comparison: "absolute", no_data: "keep", notify_recovery: true,
		recovery_threshold: null, escalation_minutes: null,
		...(value && typeof value === "object" ? value : {}),
	});
}

export const metrics = ["error_rate", "p50_ms", "p95_ms", "p99_ms", "transactions"] as const;
export const levels = ["fatal", "error", "warning", "info", "debug"];

export const schema = z.object({
	name: z.string().trim().min(1).max(100),
	kind: z.enum(ruleKinds),
	level: z.string(),
	environment: z.string(),
	tags: z.array(z.object({ key: z.string(), value: z.string() })),
	incident: incidentFields,
	scope: z.enum(["issue", "project"]),
	metric: z.enum(metrics),
	actions: z.array(actionSchema).min(1).max(10),
	cooldown: z.number().or(z.nan()),
	threshold: z.number().or(z.nan()),
	window_minutes: z.number().or(z.nan()),
	is_active: z.boolean(),
}).superRefine((values, ctx) => {
	if (values.kind === "metric" || values.kind === "event_frequency") {
		const { operator, recovery_threshold: recovery } = values.incident;
		if (recovery != null && (operator === "gte" ? recovery >= values.threshold : recovery <= values.threshold)) {
			ctx.addIssue({ code: "custom", path: ["incident", "recovery_threshold"], message: "alerts.incident.invalidRecovery" });
		}
	}
	if (values.kind === "metric" || values.kind === "uptime" || values.kind === "cron") return;
	const seen = new Set<string>();
	values.tags.forEach(({ key }, index) => {
		if (!key.trim() || seen.has(key)) {
			ctx.addIssue({ code: "custom", path: ["tags", index, "key"], message: key.trim() ? "alerts.duplicateTag" : "common.required" });
		}
		seen.add(key);
	});
});

export type FormValues = z.infer<typeof schema>;
export const emptyAction: FormValues["actions"][number] = {
	type: "webhook", url: "", secret: "", to: "", from: "", token: "", chat_id: "",
	jira_site: "", jira_email: "", jira_project_key: "", jira_issue_type_id: "", jira_recovery_transition_id: "",
	linear_team_id: "", linear_recovery_state_id: "",
};
export const emptyRule: FormValues = {
	name: "", kind: "new_issue", level: "", environment: "", tags: [], scope: "issue", metric: "error_rate",
	incident: incidentSettings(null), actions: [emptyAction], cooldown: 300, threshold: 1, window_minutes: 1, is_active: true,
};

export function fromRule(rule: AlertRule): FormValues {
	const { filters } = rule;
	return {
		name: rule.name,
		kind: z.enum(ruleKinds).parse(rule.kind),
		incident: incidentSettings(filters.incident),
		level: typeof filters.level === "string" ? filters.level : "",
		environment: typeof filters.environment === "string" ? filters.environment : "",
		tags: filters.tags && typeof filters.tags === "object"
			? Object.entries(filters.tags).map(([key, value]) => ({ key, value: String(value) })) : [],
		scope: filters.scope === "project" ? "project" : "issue",
		metric: z.enum(metrics).safeParse(filters.metric).data ?? "error_rate",
		actions: rule.actions.map((action) => ({
			...emptyAction,
			linear_recovery_state_id: typeof action.linear_recovery_state_id === "string" ? action.linear_recovery_state_id : "",
			linear_team_id: typeof action.linear_team_id === "string" ? action.linear_team_id : "",
			jira_recovery_transition_id: typeof action.jira_recovery_transition_id === "string" ? action.jira_recovery_transition_id : "",
			jira_issue_type_id: typeof action.jira_issue_type_id === "string" ? action.jira_issue_type_id : "",
			jira_project_key: typeof action.jira_project_key === "string" ? action.jira_project_key : "",
			jira_email: typeof action.jira_email === "string" ? action.jira_email : "",
			jira_site: typeof action.jira_site === "string" ? action.jira_site : "",
			type: z.enum(channelTypes).parse(action.type),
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
	const monitor = kind === "uptime" || kind === "cron";
	if (periodic && (!sameKind || dirty.incident)) filters.incident = values.incident;
	if (kind !== "metric" && !monitor) {
		if (!sameKind || dirty.level) {
			if (values.level) filters.level = values.level;
			else delete filters.level;
		}
		if (!sameKind || dirty.tags) {
			if (values.tags.length) filters.tags = Object.fromEntries(values.tags.map(({ key, value }) => [key, value]));
			else delete filters.tags;
		}
	}
	if (!monitor && (!sameKind || dirty.environment)) {
		if (values.environment) filters.environment = values.environment;
		else delete filters.environment;
	}
	return {
		name: sameKind && !dirty.name ? existing.name : values.name,
		kind,
		filters,
		actions: values.actions.map((action) => {
			const fields: AlertRuleInput["actions"][number] = { id: action.channelId, type: action.type };
			for (const key of channelFields[action.type]) {
				const value = action[key].trim();
				if (value) fields[key] = value;
			}
			return fields;
		}),
		cooldown: monitor || periodic ? existing?.cooldown ?? emptyRule.cooldown : values.cooldown,
		threshold: periodic ? values.threshold : Math.max(1, existing?.threshold ?? emptyRule.threshold),
		window_minutes: periodic ? values.window_minutes : existing?.window_minutes ?? emptyRule.window_minutes,
		is_active: values.is_active,
	};
}
