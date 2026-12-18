import { z } from "zod";

export const computedKey = "{{ default }}";
export const actions = ["exclude", "in_app", "not_in_app"] as const;
export const ruleLimit = 20;
export const partLimit = 8;

export const ruleText = z.string().refine((value) => value.trim() !== "" && !value.includes("\0") && [...value].length <= 128);
const frame = z.strictObject({ path: ruleText.optional(), module: ruleText.optional(), function: ruleText.optional() });
const hasFields = (value: object) => Object.keys(value).length > 0;

export const stackRule = z.strictObject({
	match: frame.extend({ platform: ruleText.optional() }).refine(hasFields),
	action: z.enum(actions),
});
export const fingerprintRule = z.strictObject({
	match: z.strictObject({
		platform: ruleText.optional(),
		exception_type: ruleText.optional(),
		message: ruleText.optional(),
		frame: frame.refine(hasFields).optional(),
	}).refine(hasFields),
	fingerprint: z.array(ruleText).min(1).max(partLimit).refine((parts) => parts.filter((part) => part === computedKey).length <= 1),
});
export const rulesSchema = z.object({
	stacktrace_rules: z.array(stackRule).max(ruleLimit),
	fingerprint_rules: z.array(fingerprintRule).max(ruleLimit),
});
export type GroupingRules = z.infer<typeof rulesSchema>;
export type Rule = GroupingRules[keyof GroupingRules][number];

export type Conditions = z.infer<typeof frame> & { platform?: string; exception_type?: string; message?: string };

export function selectors(rule: Rule): Conditions {
	if ("action" in rule) return rule.match;
	const { frame, ...event } = rule.match;
	return { ...event, ...frame };
}

export function buildMatch(fields: Conditions, fingerprint: boolean) {
	const { platform, path, module, function: fn } = fields;
	const frame = { ...(path && { path }), ...(module && { module }), ...(fn && { function: fn }) };
	const event = platform ? { platform } : {};
	if (!fingerprint) return { ...event, ...frame };
	return {
		...event,
		...(fields.exception_type && { exception_type: fields.exception_type }),
		...(fields.message && { message: fields.message }),
		...(hasFields(frame) && { frame }),
	};
}
