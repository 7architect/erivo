import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ErrorAlert } from "@/components/error-alert";
import type { Issue, IssueUpdate } from "@/entities/issue";
import { releasesQuery } from "@/entities/release";
import { ApiError } from "@/shared/api/unwrap";
import { Button } from "@/shared/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/shared/ui/dialog";
import { Field, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";

export function IssueConditions({ org, issues, pending, error, close, save }: {
	org: string;
	issues: Issue[];
	pending: boolean;
	error: unknown;
	close: () => void;
	save: (body: IssueUpdate) => void;
}) {
	const { t } = useTranslation();
	const [mode, setMode] = useState("snooze");
	const [validation, setValidation] = useState("");
	const commit = mode === "commit";
	const needsRelease = mode === "release" || commit;
	const releases = useQuery({ ...releasesQuery(org), enabled: needsRelease });
	const projects = [...new Set(issues.map(issue => issue.project.slug))];
	const choices = projects.map(slug => new Set((releases.data ?? [])
		.filter(release => release.projects.some(project => project.slug === slug))
		.flatMap(release => commit ? release.ref ? [release.ref] : [] : [release.version])));
	const common = Array.from(choices[0] ?? []).filter(value => choices.every(set => set.has(value)));

	function submit(form: FormData) {
		if (mode === "next") return save({ status: "resolved", resolveInNextRelease: true });
		if (needsRelease) {
			const target = String(form.get("target"));
			return save(commit ? { status: "resolved", resolveInCommit: target } : { status: "resolved", resolveInRelease: target });
		}
		const date = form.get("until");
		const until = date ? new Date(String(date)) : undefined;
		const count = Number(form.get("events"));
		const users = Number(form.get("users"));
		if (!until && !count && !users) return setValidation("triage.required");
		if (until && !(until.getTime() > Date.now())) return setValidation("triage.future");
		save({ status: "ignored", ignoreUntil: until?.toISOString(), ignoreCount: count || undefined, ignoreUserCount: users || undefined });
	}

	return (
		<Dialog open onOpenChange={open => { if (!open && !pending) close(); }}>
			<DialogContent showCloseButton={!pending} className="max-h-[90dvh] overflow-y-auto">
				<DialogHeader>
					<DialogTitle>{t("triage.conditions")}</DialogTitle>
					<DialogDescription className="wrap-anywhere">{issues.length === 1 ? issues[0].shortId : t("issues.selected", { count: issues.length })}</DialogDescription>
				</DialogHeader>
				<form className="min-w-0 space-y-4" onChange={() => setValidation("")} onSubmit={event => {
					event.preventDefault();
					if (!pending) submit(new FormData(event.currentTarget));
				}}>
					<Field>
						<FieldLabel htmlFor="condition-mode">{t("triage.mode")}</FieldLabel>
						<NativeSelect className="w-full" id="condition-mode" disabled={pending} value={mode} onChange={event => setMode(event.target.value)}>
							<NativeSelectOption value="snooze">{t("triage.snooze")}</NativeSelectOption>
							<NativeSelectOption value="next">{t("issues.triage.nextRelease")}</NativeSelectOption>
							<NativeSelectOption value="release">{t("triage.release")}</NativeSelectOption>
							<NativeSelectOption value="commit">{t("triage.commit")}</NativeSelectOption>
						</NativeSelect>
					</Field>
					{mode === "snooze" && <fieldset className="grid min-w-0 gap-3 sm:grid-cols-2" disabled={pending}>
						<Field className="sm:col-span-2">
							<FieldLabel htmlFor="until">{t("triage.until")}</FieldLabel>
							<Input id="until" name="until" type="datetime-local" />
						</Field>
						{["events", "users"].map(key => <Field key={key}>
							<FieldLabel htmlFor={key}>{t(`triage.${key}`)}</FieldLabel>
							<Input id={key} name={key} type="number" min={1} max={10000} />
						</Field>)}
					</fieldset>}
					{needsRelease && <Field>
						<FieldLabel htmlFor="condition-target">{t(commit ? "triage.ref" : "triage.version")}</FieldLabel>
						<Input key={mode} id="condition-target" list="issue-releases" name="target" maxLength={1024} required disabled={pending} />
						<datalist id="issue-releases">{common.map(value => <option key={value} value={value} />)}</datalist>
						{releases.isPending && <span role="status">{t("common.loading")}</span>}
						{releases.isSuccess && !common.length && <span className="text-xs text-muted-foreground">{t("triage.noRelease")}</span>}
						{releases.error && <><ErrorAlert error={releases.error} /><Button type="button" variant="outline" onClick={() => releases.refetch()}>{t("common.retry")}</Button></>}
					</Field>}
					<p className="text-sm text-muted-foreground">{t(needsRelease ? "triage.releaseHint" : mode === "next" ? "issues.triage.releaseHint" : "triage.snoozeHint")}</p>
					{validation && <p role="alert" className="text-sm text-destructive">{t(validation)}</p>}
					<ErrorAlert error={error instanceof ApiError && error.code === "invalid_resolution" ? t("triage.invalid") : error} />
					<DialogFooter>
						<Button type="button" variant="outline" onClick={close} disabled={pending}>{t("common.cancel")}</Button>
						<Button type="submit" disabled={pending}>{t(pending ? "common.loading" : "triage.apply")}</Button>
					</DialogFooter>
				</form>
			</DialogContent>
		</Dialog>
	);
}
