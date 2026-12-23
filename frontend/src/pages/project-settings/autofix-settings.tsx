import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { ErrorAlert } from "@/components/error-alert";
import type { Project } from "@/entities/project";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { ApiError, unwrap } from "@/shared/api/unwrap";
import { asRecord } from "@/shared/lib/records";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { Checkbox } from "@/shared/ui/checkbox";
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import { Skeleton } from "@/shared/ui/skeleton";
import { canEnable, initialSettings, needsRunner, settingsPayload } from "./autofix-form";
import { autoFixSettingsKey, isAutoFixHistory } from "./autofix-queries";
import { KubernetesConnection } from "./kubernetes-connection";

const endpoint = "/api/0/projects/{org}/{project}/autofix/";
const modes = ["disabled", "suggest", "analyze", "draft_pr"] as const;
const harnesses = ["native", "hermes"] as const;
const checks = ["static", "runner", "ci"] as const;
const providers = ["openai", "anthropic", "openrouter", "compatible"] as const;
type Props = { org: string; data: Project };
type Settings = components["schemas"]["AutoFixSettingsOut"];

export function AutoFixSettings(props: Props) {
	const { t } = useTranslation();
	const query = useQuery({
		queryKey: autoFixSettingsKey(props.org, props.data.slug),
		queryFn: ({ signal }) =>
			unwrap(
				apiClient.GET(endpoint, {
					params: { path: { org: props.org, project: props.data.slug } },
					signal,
				}),
			),
		retry: false,
	});
	if (query.error instanceof ApiError && query.error.status === 403) return null;
	return (
		<Card>
			<CardHeader>
				<CardTitle>{t("autofix.title")}</CardTitle>
				<CardDescription>{t("autofix.description")}</CardDescription>
			</CardHeader>
			<CardContent className="space-y-3">
				{query.isPending && <Skeleton className="h-32" />}
				<ErrorAlert error={query.error} />
				{query.error && (
					<Button variant="outline" onClick={() => query.refetch()}>
						{t("common.retry")}
					</Button>
				)}
				{query.data && !query.error && (
					<SettingsForm
						{...props}
						settings={query.data}
						reload={() => query.refetch()}
						key={JSON.stringify([
							query.data.version,
							query.data.mode,
							query.data.compatible_url,
							props.data.settings.repository,
							props.data.settings.scrub,
						])}
					/>
				)}
			</CardContent>
		</Card>
	);
}

function SettingsForm(props: Props & { settings: Settings; reload: () => void }) {
	const { org, data, settings, reload } = props;
	const { t } = useTranslation();
	const client = useQueryClient();
	const [values, setValues] = useState(() => initialSettings(settings));
	const [remove, setRemove] = useState(false);
	// Keep the API key out of query keys, mutation variables and React state.
	const keyInput = useRef<HTMLInputElement>(null);
	const [entered, setEntered] = useState(false);
	const saved = values.provider === settings.provider && settings.has_api_key;
	const enabling = values.mode !== "disabled";
	const patch = values.mode === "suggest" || values.mode === "draft_pr";
	const runner = needsRunner(values);
	const repo = asRecord(data.settings.repository);
	const projectReady = data.is_active && repo?.provider === "github";
	const hasKey = !remove && (saved || entered);
	const save = useMutation({
		mutationFn: () =>
			unwrap(
				apiClient.PUT(endpoint, {
					params: { path: { org, project: data.slug } },
					body: settingsPayload(
						values,
						keyInput.current?.value ?? "",
						remove,
						settings.compatible_url,
					),
				}),
			),
		onSuccess: result => {
			client.setQueryData(autoFixSettingsKey(org, data.slug), result);
			void client.invalidateQueries({ predicate: isAutoFixHistory });
			toast.success(t("common.updated"));
		},
	});
	const conflict = save.error instanceof ApiError && save.error.status === 409;
	const changed =
		entered ||
		remove ||
		values.mode !== settings.mode ||
		values.harness !== settings.harness ||
		values.verification !== settings.verification ||
		values.provider !== settings.provider ||
		values.model !== settings.model ||
		(runner && values.profile !== settings.profile) ||
		values.consent !== settings.consent;
	const blocked = !changed || (enabling && !canEnable(settings, values, projectReady, hasKey));
	function clearInput() {
		if (keyInput.current) keyInput.current.value = "";
		setEntered(false);
	}
	return (
		<>
			<form
				onSubmit={event => {
					event.preventDefault();
					if (!blocked && !save.isPending && !conflict) save.mutate();
				}}
			>
				<fieldset className="min-w-0" disabled={save.isPending}>
					<FieldGroup>
						<div className="grid gap-4 sm:grid-cols-2">
							<Field>
								<FieldLabel htmlFor="af-mode">{t("autofix.modeLabel")}</FieldLabel>
								<NativeSelect
									id="af-mode"
									value={values.mode}
									onChange={event => {
										const mode = modes.find(item => item === event.target.value);
										if (!mode) return;
										const verification =
											mode === "draft_pr" || (mode === "suggest" && values.verification !== "ci")
												? values.verification
												: "static";
										setValues({ ...values, mode, verification, consent: false });
									}}
								>
									{modes.map(mode => (
										<NativeSelectOption key={mode} value={mode}>
											{t(`autofix.mode.${mode}`)}
										</NativeSelectOption>
									))}
								</NativeSelect>
								<FieldDescription>{t(`autofix.info.${values.mode}`)}</FieldDescription>
							</Field>
							<Field>
								<FieldLabel htmlFor="af-harness">{t("autofix.agent")}</FieldLabel>
								<NativeSelect
									id="af-harness"
									value={values.harness}
									onChange={event => {
										const harness = harnesses.find(item => item === event.target.value);
										if (harness) setValues({ ...values, harness });
									}}
								>
									{harnesses.map(name => (
										<NativeSelectOption key={name} value={name}>
											{t(`autofix.harness.${name}`)}
										</NativeSelectOption>
									))}
								</NativeSelect>
							</Field>
							{patch && (
								<Field>
									<FieldLabel htmlFor="af-verification">{t("autofix.checks")}</FieldLabel>
									<NativeSelect
										id="af-verification"
										value={values.verification}
										onChange={event => {
											const verification = checks.find(item => item === event.target.value);
											if (verification) setValues({ ...values, verification });
										}}
									>
										{checks.map(name => (
											<NativeSelectOption
												key={name}
												value={name}
												disabled={name === "ci" && values.mode !== "draft_pr"}
											>
												{t(`autofix.verification.${name}`)}
											</NativeSelectOption>
										))}
									</NativeSelect>
								</Field>
							)}
							{runner && (
								<Field>
									<FieldLabel htmlFor="af-profile">{t("autofix.profile")}</FieldLabel>
									<NativeSelect
										id="af-profile"
										disabled={!settings.profiles.length}
										value={values.profile}
										onChange={event => setValues({ ...values, profile: event.target.value })}
									>
										{!settings.profiles.includes(values.profile) && (
											<NativeSelectOption disabled value={values.profile}>
												{t("autofix.pickProfile")}
											</NativeSelectOption>
										)}
										{settings.profiles.map(name => (
											<NativeSelectOption value={name} key={name}>
												{name}
											</NativeSelectOption>
										))}
									</NativeSelect>
								</Field>
							)}
						</div>
						{(!projectReady ||
							!settings.github_bound ||
							(runner && (!settings.gateway_ready || !settings.profiles.length))) && (
							<div role="status" className="rounded-md bg-muted p-3 text-sm">
								{!projectReady && <p>{t("autofix.projectRequired")}</p>}
								{!settings.github_bound && <p>{t("autofix.bindingRequired")}</p>}
								{runner && !settings.gateway_ready && <p>{t("autofix.gatewayRequired")}</p>}
								{runner && !settings.profiles.length && <p>{t("autofix.profileRequired")}</p>}
							</div>
						)}
						<div className="grid gap-4 sm:grid-cols-2">
							<Field>
								<FieldLabel htmlFor="af-provider">
									{/* Brand marks from Simple Icons */}
									{values.provider !== "compatible" && (
										<img
											src={`/brand/integrations/${values.provider}.svg`}
											className="size-4 dark:invert"
											alt=""
										/>
									)}
									{t("autofix.provider")}
								</FieldLabel>
								<NativeSelect
									id="af-provider"
									value={values.provider}
									onChange={event => {
										const provider = providers.find(item => item === event.target.value);
										if (!provider) return;
										clearInput();
										setRemove(false);
										setValues({ ...values, provider, model: "", consent: false });
									}}
								>
									{providers
										.filter(
											name =>
												name !== "compatible" ||
												settings.compatible_url ||
												values.provider === name,
										)
										.map(name => (
											<NativeSelectOption key={name} value={name}>
												{t(`autofix.providers.${name}`)}
											</NativeSelectOption>
										))}
								</NativeSelect>
								{values.provider === "compatible" && (
									<FieldDescription className="wrap-anywhere">
										{settings.compatible_url || t("autofix.endpointRequired")}
									</FieldDescription>
								)}
							</Field>
							<Field>
								<FieldLabel htmlFor="af-model">{t("autofix.model")}</FieldLabel>
								<Input
									id="af-model"
									maxLength={200}
									required={enabling}
									value={values.model}
									onChange={event => setValues({ ...values, model: event.target.value })}
								/>
							</Field>
						</div>
						<Field>
							<FieldLabel htmlFor="af-key">{t("autofix.key")}</FieldLabel>
							<Input
								id="af-key"
								ref={keyInput}
								type="password"
								autoComplete="new-password"
								maxLength={4096}
								required={enabling && !saved}
								disabled={remove}
								onChange={event => setEntered(Boolean(event.target.value.trim()))}
							/>
							<FieldDescription>
								{t(saved ? "autofix.savedKey" : "autofix.newKey")}
							</FieldDescription>
							{saved && (
								<FieldLabel htmlFor="af-remove">
									<Checkbox
										id="af-remove"
										checked={remove}
										onCheckedChange={checked => {
											clearInput();
											setRemove(checked === true);
											if (checked) setValues({ ...values, mode: "disabled", consent: false });
										}}
									/>
									{t("autofix.deleteKey")}
								</FieldLabel>
							)}
						</Field>
						{enabling && (
							<FieldLabel htmlFor="af-consent">
								<Checkbox
									id="af-consent"
									checked={values.consent}
									onCheckedChange={checked => setValues({ ...values, consent: checked === true })}
								/>
								{t("autofix.consent", {
									provider:
										values.provider === "compatible"
											? settings.compatible_url
											: t(`autofix.providers.${values.provider}`),
								})}
							</FieldLabel>
						)}
						{settings.mode !== "disabled" && (
							<FieldDescription>{t("autofix.revokes")}</FieldDescription>
						)}
						<ErrorAlert
							error={save.isError && t(conflict ? "autofix.conflict" : "autofix.saveError")}
						/>
						<div className="flex flex-wrap items-center justify-end gap-2">
							{conflict && (
								<Button type="button" variant="outline" onClick={reload}>
									{t("autofix.reload")}
								</Button>
							)}
							<Button type="submit" disabled={blocked || conflict}>
								{t("autofix.save")}
							</Button>
						</div>
					</FieldGroup>
				</fieldset>
			</form>
			{runner && <KubernetesConnection org={org} project={data.slug} />}
		</>
	);
}
