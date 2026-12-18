import type { components } from "@/shared/api/schema";

export type AlertRule = components["schemas"]["RuleOut"];
export type AlertRuleInput = components["schemas"]["RuleIn"];
export type AlertAction = components["schemas"]["Action"];
export type AlertDelivery = components["schemas"]["DeliveryOut"];

export const alertRuleKinds = ["new_issue", "regression", "event_frequency", "metric", "uptime"] as const;
export type AlertRuleKind = (typeof alertRuleKinds)[number];

export const alertActionTypes = ["email", "webhook", "slack", "telegram"] as const;
export type AlertActionType = (typeof alertActionTypes)[number];
