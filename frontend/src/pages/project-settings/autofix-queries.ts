import type { Query } from "@tanstack/react-query";
import { projectKeys } from "@/entities/project";

export function autoFixSettingsKey(org: string, project: string) {
	return [...projectKeys.detail(org, project), "autofix"] as const;
}

export function isAutoFixHistory({ queryKey }: Query) {
	return queryKey[0] === "issues" && queryKey[2] === "autofix";
}
