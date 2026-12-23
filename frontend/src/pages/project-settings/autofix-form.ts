import type { components } from "@/shared/api/schema";

type Settings = components["schemas"]["AutoFixSettingsOut"];
type Update = components["schemas"]["AutoFixSettingsIn"];

export function initialSettings({
	version,
	mode,
	harness,
	verification,
	provider,
	model,
	profile,
	profiles,
	consent,
}: Settings): Update {
	return {
		version,
		mode,
		harness,
		verification,
		provider,
		model,
		profile: profile || profiles[0] || "",
		consent: mode !== "disabled" && consent,
	};
}

export function settingsPayload(
	values: Update,
	newKey: string,
	remove: boolean,
	compatibleUrl: string | null,
): Update {
	const apiKey = remove ? "" : newKey.trim();
	return {
		...values,
		model: values.model.trim(),
		profile: needsRunner(values) ? values.profile : "",
		...(values.provider === "compatible" ? { compatible_url: compatibleUrl } : {}),
		consent: values.mode !== "disabled" && values.consent,
		...(apiKey || remove ? { api_key: apiKey } : {}),
	};
}

export function needsRunner(values: Update) {
	return values.harness === "hermes" || values.verification === "runner";
}

export function canEnable(
	settings: Settings,
	values: Update,
	projectReady: boolean,
	hasKey: boolean,
) {
	return (
		projectReady &&
		settings.github_bound &&
		(!needsRunner(values) ||
			(settings.gateway_ready && settings.profiles.includes(values.profile))) &&
		(values.mode !== "analyze" || values.verification === "static") &&
		(values.verification !== "ci" || values.mode === "draft_pr") &&
		(values.provider !== "compatible" || Boolean(settings.compatible_url)) &&
		values.consent &&
		Boolean(values.model.trim()) &&
		hasKey
	);
}
