import type { components } from "@/shared/api/schema";

type Settings = components["schemas"]["AutoFixSettingsOut"];
type Update = components["schemas"]["AutoFixSettingsIn"];

export function initialSettings({
	version,
	mode,
	provider,
	model,
	profile,
	profiles,
	consent,
}: Settings): Update {
	return {
		version,
		mode,
		provider,
		model,
		profile: profile || profiles[0] || "",
		consent: mode !== "disabled" && consent,
	};
}

export function settingsPayload(values: Update, newKey: string, remove: boolean): Update {
	const apiKey = remove ? "" : newKey.trim();
	return {
		...values,
		model: values.model.trim(),
		consent: values.mode !== "disabled" && values.consent,
		...(apiKey || remove ? { api_key: apiKey } : {}),
	};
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
		settings.profiles.includes(values.profile) &&
		values.consent &&
		Boolean(values.model.trim()) &&
		hasKey
	);
}
