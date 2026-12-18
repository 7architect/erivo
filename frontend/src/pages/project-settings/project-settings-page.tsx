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

const schema = z.object({
	name: z.string().trim().min(1),
	platform: z.string().trim(),
	retention_days: z.number().int().min(1).max(3650).nullable(),
	is_active: z.boolean(),
	grouping: z.enum(["default", "stack_message"]),
});
type FormValues = z.infer<typeof schema>;

function formValues(data: Project): FormValues {
	return {
		name: data.name,
		platform: data.platform ?? "",
		retention_days: data.retention_days,
		is_active: data.is_active,
		grouping: data.settings.grouping === "stack_message" ? "stack_message" : "default",
	};
}

export function ProjectSettingsPage() {
	const { org = "", project = "" } = useParams();
	const { t } = useTranslation();
	const { data, error, isPending } = useQuery(projectQuery(org, project));
	return (
		<div className="max-w-2xl space-y-5">
			<PageHeader title={t("projects.settings.title")} description={data?.slug} />
			{isPending && <Skeleton className="h-72 w-full" />}
			<ErrorAlert error={error} />
			{data && <ProjectSettingsForm key={data.id} org={org} data={data} />}
		</div>
	);
}

function ProjectSettingsForm({ org, data }: { org: string; data: Project }) {
	const project = data.slug;
	const { t } = useTranslation();
	const navigate = useNavigate();
	const queryClient = useQueryClient();
	const form = useForm<FormValues>({
		resolver: zodResolver(schema),
		values: formValues(data),
		resetOptions: { keepDirtyValues: true },
	});
	const { dirtyFields, isDirty, errors } = form.formState;

	const save = useMutation({
		mutationFn: (values: FormValues) =>
			projectApi.update(org, project, {
				name: dirtyFields.name ? values.name : undefined,
				platform: dirtyFields.platform ? values.platform || null : undefined,
				retention_days: dirtyFields.retention_days ? values.retention_days : undefined,
				is_active: dirtyFields.is_active ? values.is_active : undefined,
				settings: dirtyFields.grouping ? { ...data.settings, grouping: values.grouping } : undefined,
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
					<CardContent className="space-y-3">
						<Controller
							control={form.control}
							name="grouping"
							render={({ field }) => (
								<RadioGroup aria-labelledby="grouping-title" aria-describedby="grouping-notice"
									value={field.value} onValueChange={field.onChange}>
									{schema.shape.grouping.options.map((mode) => (
										<FieldLabel key={mode} className="w-full cursor-pointer rounded-lg border p-3">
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
					</CardContent>
				</Card>
				<ErrorAlert error={save.error} />
				<div className="flex gap-2">
					<Button type="submit" disabled={!isDirty || save.isPending}>{t("common.save")}</Button>
					{isDirty && <Button type="button" variant="ghost" disabled={save.isPending} onClick={() => { form.reset(formValues(data)); save.reset(); }}>
						{t("common.cancel")}
					</Button>}
				</div>
			</form>
			<Card className="border-destructive/40">
				<CardHeader>
					<CardTitle>{t("projects.settings.danger")}</CardTitle>
					<CardDescription>{t("projects.settings.deleteDescription")}</CardDescription>
				</CardHeader>
				<CardContent>
					<ErrorAlert error={remove.error} />
					<ConfirmDialog
						trigger={<Button variant="destructive">{t("projects.settings.delete")}</Button>}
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
