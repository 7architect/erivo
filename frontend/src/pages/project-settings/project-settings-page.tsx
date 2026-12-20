import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Controller, useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { useNavigate, useParams } from "react-router";
import { z } from "zod";
import { type Project, projectApi, projectKeys, projectQuery } from "@/entities/project";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { RadioGroup, RadioGroupItem } from "@/shared/ui/radio-group";
import { Skeleton } from "@/shared/ui/skeleton";
import { Switch } from "@/shared/ui/switch";
import { Label } from "@/shared/ui/label";
import { asRecord } from "@/shared/lib/records";
import { AutoFixSettings } from "./autofix-settings";
import { rulesSchema } from "./grouping-rules";
import { RuleList } from "./rule-list";

const schema = rulesSchema.extend({
	name: z.string().trim().min(1),
	platform: z.string().trim(),
	repositoryUrl: z.string().trim().refine(url => !url || (
		/^https:\/\/(github\.com\/[\w.-]+|gitlab\.com(?:\/[\w.-]+)+)\/[\w.-]+\/?$/i.test(url)
		&& !url.split("/").some(part => part === "." || part === "..")
	)),
	branch: z.string().trim().max(200).refine(value => !value || (
		/^[\w.-]+(?:\/[\w.-]+)*$/.test(value) && !value.includes("..") && value !== "."
	)),
	retention_days: z.number().int().min(1).max(3650).nullable(),
	is_active: z.boolean(),
	grouping: z.enum(["default", "stack_message"]),
});
type FormValues = z.infer<typeof schema>;

function readRules(data: Project) {
	const { stacktrace_rules = [], fingerprint_rules = [] } = data.settings;
	return rulesSchema.safeParse({ stacktrace_rules, fingerprint_rules }).data;
}

function formValues(data: Project): FormValues {
	const repo = asRecord(data.settings.repository);
	return {
		name: data.name,
		...(readRules(data) ?? { stacktrace_rules: [], fingerprint_rules: [] }),
		platform: data.platform ?? "",
		repositoryUrl: typeof repo?.url === "string" ? repo.url : "",
		branch: typeof repo?.branch === "string" ? repo.branch : "main",
		retention_days: data.retention_days,
		is_active: data.is_active,
		grouping: data.settings.grouping === "stack_message" ? "stack_message" : "default",
	};
}

export function ProjectSettingsPage() {
	const { org = "", project = "" } = useParams();
	const { t } = useTranslation();
	const { data, error, isPending, refetch } = useQuery(projectQuery(org, project));
	return (
		<div className="w-full min-w-0 max-w-4xl space-y-5">
			<PageHeader title={t("projects.settings.title")} description={data?.slug} />
			{isPending && <Skeleton className="h-72 w-full" />}
			<ErrorAlert error={error} />
			{error && <Button variant="outline" onClick={() => refetch()}>{t("common.retry")}</Button>}
			{data && <ProjectSettingsForm key={data.id} org={org} data={data} />}
		</div>
	);
}

function ProjectSettingsForm({ org, data }: { org: string; data: Project }) {
	const project = data.slug;
	const rulesAvailable = Boolean(readRules(data));
	const { t } = useTranslation();
	const navigate = useNavigate();
	const queryClient = useQueryClient();
	const form = useForm<FormValues>({
		resolver: zodResolver(schema),
		values: formValues(data),
		resetOptions: { keepDirtyValues: true },
	});
	const { dirtyFields, isDirty, errors } = form.formState;

	const repoChanged = dirtyFields.repositoryUrl || dirtyFields.branch;
	const save = useMutation({
		mutationFn: (values: FormValues) =>
			projectApi.update(org, project, {
				name: dirtyFields.name ? values.name : undefined,
				platform: dirtyFields.platform ? values.platform || null : undefined,
				retention_days: dirtyFields.retention_days ? values.retention_days : undefined,
				is_active: dirtyFields.is_active ? values.is_active : undefined,
				settings: repoChanged || (rulesAvailable && (dirtyFields.grouping || dirtyFields.stacktrace_rules || dirtyFields.fingerprint_rules)) ? {
					...data.settings,
					...(repoChanged && {
						repository: values.repositoryUrl ? {
							provider: new URL(values.repositoryUrl).hostname === "github.com" ? "github" : "gitlab",
							url: values.repositoryUrl, branch: values.branch || "main",
						} : undefined,
					}),
					...(dirtyFields.grouping && { grouping: values.grouping }),
					...(dirtyFields.stacktrace_rules && { stacktrace_rules: values.stacktrace_rules }),
					...(dirtyFields.fingerprint_rules && { fingerprint_rules: values.fingerprint_rules }),
				} : undefined,
			}),
		onSuccess: async (projectData) => {
			form.reset(formValues(projectData));
			await queryClient.invalidateQueries({ queryKey: projectKeys.list(org) });
			await queryClient.invalidateQueries({ queryKey: projectKeys.detail(org, project) });
			toast.success(t("common.updated"));
		},
	});
	const remove = useMutation({
		mutationFn: () => projectApi.remove(org, project),
		onSuccess: async () => {
			await queryClient.invalidateQueries({ queryKey: projectKeys.list(org) });
			navigate(`/o/${org}/projects`);
		},
	});

	return (
		<>
			<form id="project-settings" className="space-y-4" onSubmit={form.handleSubmit((values) => save.mutate(values))}>
				<fieldset className="min-w-0 space-y-4" disabled={save.isPending || remove.isPending}>
					<Card>
						<CardHeader>
							<CardTitle>{t("projects.settings.general")}</CardTitle>
						</CardHeader>
						<CardContent>
							<FieldGroup className="gap-4">
								<div className="grid gap-4 sm:grid-cols-2">
									<Field>
										<FieldLabel htmlFor="project-settings-name">{t("projects.columns.name")}</FieldLabel>
										<Input id="project-settings-name" {...form.register("name")} />
										{errors.name && <FieldError>{t("common.invalidValue")}</FieldError>}
									</Field>
									<Field>
										<FieldLabel htmlFor="project-settings-platform">{t("projects.columns.platform")}</FieldLabel>
										<Input id="project-settings-platform" {...form.register("platform")} />
										{errors.platform && <FieldError>{t("common.invalidValue")}</FieldError>}
									</Field>
								</div>
								<Field>
									<FieldLabel htmlFor="project-settings-retention">{t("projects.settings.retention")}</FieldLabel>
									<Input id="project-settings-retention" className="max-w-40" type="number" min={1} max={3650}
										{...form.register("retention_days", { setValueAs: (value: string) => value === "" ? null : Number(value) })} />
									{errors.retention_days && <FieldError>{t("common.invalidValue")}</FieldError>}
									<FieldDescription>{t("projects.settings.retentionHint")}</FieldDescription>
								</Field>
								<div className="grid gap-4 sm:grid-cols-[2fr_1fr]">
									<Field>
										<FieldLabel htmlFor="project-repo">{t("autofix.repository")}</FieldLabel>
										<Input id="project-repo" type="url" {...form.register("repositoryUrl")} />
										{errors.repositoryUrl && <FieldError>{t("autofix.invalidRepository")}</FieldError>}
									</Field>
									<Field>
										<FieldLabel htmlFor="project-branch">{t("autofix.branch")}</FieldLabel>
										<Input id="project-branch" maxLength={200} {...form.register("branch")} />
										{errors.branch && <FieldError>{t("common.invalidValue")}</FieldError>}
									</Field>
								</div>
								<FieldDescription>{t("autofix.repositoryHint")}</FieldDescription>
								<Field orientation="horizontal">
									<Controller
										control={form.control}
										name="is_active"
										render={({ field }) => <Switch id="project-active" checked={field.value} onCheckedChange={field.onChange} />}
									/>
									<Label htmlFor="project-active">{t("projects.settings.active")}</Label>
								</Field>
							</FieldGroup>
						</CardContent>
					</Card>
					<Card>
						<CardHeader>
							<CardTitle id="grouping-title">{t("projects.settings.grouping.title")}</CardTitle>
							<CardDescription>{t("projects.settings.grouping.sdk")}</CardDescription>
						</CardHeader>
						<CardContent className="space-y-4">
							<Controller
								control={form.control}
								name="grouping"
								render={({ field }) => (
									<RadioGroup className="sm:grid-cols-2" disabled={!rulesAvailable} aria-labelledby="grouping-title" aria-describedby="grouping-notice"
										value={field.value} onValueChange={field.onChange}>
										{schema.shape.grouping.options.map((mode) => (
											<FieldLabel key={mode} className="w-full cursor-pointer items-start rounded-lg border p-3 leading-relaxed">
												<RadioGroupItem value={mode} />
												{t(`projects.settings.grouping.${mode}`)}
											</FieldLabel>
										))}
									</RadioGroup>
								)}
							/>
							<FieldDescription>{t("projects.settings.grouping.example")}</FieldDescription>
							<p id="grouping-notice" className="rounded-md bg-muted px-3 py-2 text-sm">
								{t("projects.settings.grouping.notice")}
							</p>
							{rulesAvailable ? (
								<>
									<Controller control={form.control} name="stacktrace_rules" render={({ field }) => (
										<RuleList kind="stacktrace_rules" rules={field.value} onChange={field.onChange} />
									)} />
									<Controller control={form.control} name="fingerprint_rules" render={({ field }) => (
										<RuleList kind="fingerprint_rules" rules={field.value} onChange={field.onChange} />
									)} />
								</>
							) : <FieldError>{t("projects.rules.unreadable")}</FieldError>}
						</CardContent>
					</Card>
				</fieldset>
				<div data-dirty={isDirty} className="space-y-2 data-[dirty=true]:sticky bottom-2 z-10 rounded-xl border bg-card p-3 shadow-sm">
					<ErrorAlert error={save.error} />
					<div className="flex flex-wrap items-center justify-end gap-2">
						{isDirty && <span className="mr-auto text-sm text-muted-foreground" role="status">{t("projects.rules.unsaved")}</span>}
						<Button type="submit" disabled={!isDirty || save.isPending || remove.isPending}>{t("common.save")}</Button>
						{isDirty && <Button type="button" variant="ghost" disabled={save.isPending} onClick={() => { form.reset(formValues(data)); save.reset(); }}>
							{t("common.cancel")}
						</Button>}
					</div>
				</div>
			</form>
			<AutoFixSettings org={org} data={data} />
			<Card className="border-destructive/40">
				<CardHeader>
					<CardTitle>{t("projects.settings.danger")}</CardTitle>
					<CardDescription>{t("projects.settings.deleteDescription")}</CardDescription>
				</CardHeader>
				<CardContent>
					<ErrorAlert error={remove.error} />
					<ConfirmDialog
						trigger={<Button disabled={save.isPending} variant="destructive">{t("projects.settings.delete")}</Button>}
						title={t("projects.settings.deleteTitle", { name: data.name })}
						description={t("projects.settings.deleteDescription")}
						pending={remove.isPending}
						onConfirm={() => remove.mutateAsync()}
					/>
				</CardContent>
			</Card>
		</>
	);
}
