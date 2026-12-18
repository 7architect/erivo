import { useMutation } from "@tanstack/react-query";
import type { Client } from "openapi-fetch";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ErrorAlert } from "@/components/error-alert";
import { OptionPicker, type PickerItem } from "@/components/option-picker";
import type { Ownership } from "@/entities/project";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { ApiError, unwrap } from "@/shared/api/unwrap";
import { Alert, AlertDescription, AlertTitle } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { Checkbox } from "@/shared/ui/checkbox";
import { Label } from "@/shared/ui/label";
import { Spinner } from "@/shared/ui/spinner";

type OwnerTarget = number | `team:${number}`;
type Owners = Record<string, OwnerTarget>;
type Schemas = components["schemas"];
type Assignee = Pick<Ownership, "assignee_team_id" | "assignee_user_id">;
type Preview = Omit<Schemas["CodeownersPreview"], "rules"> & {
	rules: (Pick<Schemas["CodeownersAssignment"], "line" | "pattern"> & Assignee)[];
};
type CodeownersPost<Body, Result> = {
	post: {
		parameters: { path: { org: string; project: string } };
		requestBody: { content: { "application/json": Body } };
		responses: { 200: { content: { "application/json": Result } } };
	};
};

// Reuse the shared client while its generated schema still accepts only user IDs.
const codeownersApi = apiClient as Client<{
	"/api/0/projects/{org}/{project}/codeowners/preview/": CodeownersPost<{ owners: Owners }, Preview>;
	"/api/0/projects/{org}/{project}/codeowners/apply/": CodeownersPost<{ owners: Owners; revision: string }, Schemas["CodeownersApplied"]>;
}>;

type Props = {
	org: string;
	project: string;
	choices: PickerItem[];
	ownerLabel: (rule: Assignee) => string;
	onApplied: () => Promise<void>;
};

export function CodeownersImport({ org, project, choices, ownerLabel, onApplied }: Props) {
	const { t } = useTranslation();
	const params = { path: { org, project } };
	const [confirmed, setConfirmed] = useState(false);
	const [accounts, setAccounts] = useState<string[]>([]);
	const [mapping, setMapping] = useState(new Map<string, OwnerTarget>());
	const preview = useMutation({
		mutationFn: (owners: Owners) => unwrap(codeownersApi.POST(
			"/api/0/projects/{org}/{project}/codeowners/preview/", { params, body: { owners } },
		)),
		onSuccess: (data) => {
			const names = new Set(mapping.keys());
			for (const warning of data.warnings) {
				if (warning.code === "unsupported_pattern") continue;
				for (const name of warning.owners ?? []) names.add(name);
			}
			setAccounts([...names]);
		},
	});
	const apply = useMutation({
		mutationFn: (body: { owners: Owners; revision: string }) => unwrap(codeownersApi.POST(
			"/api/0/projects/{org}/{project}/codeowners/apply/",
			{ params, body },
		)),
		onSuccess: async () => {
			preview.reset();
			setAccounts([]);
			setMapping(new Map());
			await onApplied();
		},
	});
	const result = preview.data;
	const revision = result?.revision;
	const previewOwners = preview.variables;
	const busy = preview.isPending || apply.isPending;
	const error = preview.error ?? apply.error;
	const disabledCount = result?.disable_rule_ids?.length ?? 0;
	const empty = result && !result.rules.length && !result.warnings.length;
	function importError() {
		if (!(error instanceof ApiError)) return error;
		if (error.code === "codeowners_unresolved") return t("projects.ownership.blocked");
		if (error.status === 409 || (apply.isError && error.status === 422)) return t("projects.ownership.stale");
		if (error.status === 403) return t("projects.ownership.forbidden");
		if (error.status === 503) return t("projects.ownership.unavailable");
		if (error.code === "repository_unconfigured") return t("projects.ownership.setup");
		if (error.code === "codeowners_not_found") return t("projects.ownership.missing");
		if (error.code === "codeowners_limit") return t("projects.ownership.limit");
		return error;
	}

	return (
		<Card className="min-w-0 [overflow-wrap:anywhere]">
			<CardHeader>
				<CardTitle>{t("projects.ownership.importTitle")}</CardTitle>
				<CardDescription>{t("projects.ownership.importHint")}</CardDescription>
			</CardHeader>
			<CardContent className="space-y-4" aria-busy={busy}>
				{accounts.length > 0 && (
					<section className="space-y-2">
						<h3 className="font-medium">{t("projects.ownership.mapping")}</h3>
						<p className="text-muted-foreground">{t("projects.ownership.mappingHint")}</p>
						<div className="max-h-72 space-y-3 overflow-y-auto p-1">
							{accounts.map((name) => (
								<div key={name} className="grid items-center gap-1 sm:grid-cols-2 sm:gap-4">
									<span className="font-mono text-xs">{name}</span>
									<OptionPicker
										label={name}
										placeholder={t("projects.ownership.pickOwner")}
										items={choices}
										values={mapping.has(name) ? [String(mapping.get(name))] : []}
										disabled={busy || !choices.length}
										onChange={([value]) => {
											const next = new Map(mapping);
											if (value) next.set(name, value.startsWith("team:") ? value as `team:${number}` : Number(value));
											else next.delete(name);
											setMapping(next);
											preview.reset();
											apply.reset();
										}}
									/>
								</div>
							))}
						</div>
					</section>
				)}
				{result && (
					<section className="space-y-3 border-t pt-4" aria-live="polite">
						<p className="font-mono text-xs text-muted-foreground">{result.source}</p>
						{result.warnings.length > 0 && (
							<Alert>
								<AlertTitle>{t("projects.ownership.warnings", { total: result.warnings.length })}</AlertTitle>
								<AlertDescription className="max-h-40 overflow-y-auto">
									{result.warnings.map((warning) => (
										<p key={warning.line}>
											{t("projects.ownership.line", { line: warning.line })} · {t(`projects.ownership.warning.${warning.code}`)} {warning.owners?.join(", ")}
										</p>
									))}
								</AlertDescription>
							</Alert>
						)}
						<h3 className="font-medium">{t("projects.ownership.previewTitle", { total: result.rules.length })}</h3>
						{result.rules.length > 0 && (
							<ul className="max-h-64 divide-y overflow-y-auto rounded-md border">
								{result.rules.map((rule) => (
									<li key={`${rule.line}:${rule.pattern}`} className="grid gap-1 px-3 py-2 sm:grid-cols-[7rem_1fr_1fr]">
										<span className="text-muted-foreground">{t("projects.ownership.line", { line: rule.line })}</span>
										<code>{rule.pattern}</code>
										<span>{ownerLabel(rule)}</span>
									</li>
								))}
							</ul>
						)}
						{empty && <p>{t("projects.ownership.emptyFile")}</p>}
						<p className="text-muted-foreground">{t(revision ? "projects.ownership.preserve" : "projects.ownership.blocked")}</p>
						{disabledCount > 0 && (
							<Label className="items-start leading-5">
								<Checkbox checked={confirmed} disabled={busy} onCheckedChange={(checked) => setConfirmed(checked === true)} />
								{t("projects.ownership.disable", { total: disabledCount })}
							</Label>
						)}
					</section>
				)}
				{apply.data && <p role="status">{t("projects.ownership.applied", {
					total: apply.data.rule_ids.length, disabled: apply.data.disabled_rule_ids.length,
				})}</p>}
				<ErrorAlert error={importError()} />
				<div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
					<Button variant="outline" disabled={busy} onClick={() => {
						apply.reset();
						setConfirmed(false);
						preview.mutate(Object.fromEntries(mapping));
					}}>
						{preview.isPending && <Spinner aria-label={t("common.loading")} />}
						{t(result || accounts.length ? "projects.ownership.refreshPreview" : "projects.ownership.preview")}
					</Button>
					{revision && previewOwners && (result.rules.length > 0 || disabledCount > 0) && !apply.isError && (
						<Button disabled={busy || (disabledCount > 0 && !confirmed)} onClick={() => apply.mutate({ revision, owners: previewOwners })}>
							{apply.isPending && <Spinner aria-label={t("common.loading")} />}
							{t("projects.ownership.apply")}
						</Button>
					)}
					{(result || accounts.length > 0 || error) && (
						<Button variant="ghost" disabled={busy} onClick={() => {
							preview.reset();
							apply.reset();
							setMapping(new Map());
							setAccounts([]);
						}}>{t("common.cancel")}</Button>
					)}
				</div>
			</CardContent>
		</Card>
	);
}
