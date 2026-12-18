import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { Controller, useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router";
import { z } from "zod";
import { projectApi, projectKeys, projectsQuery, type Project } from "@/entities/project";
import { ConnectSdk, platforms } from "@/blocks/connect-sdk";
import { SearchField } from "@/components/search-field";
import { OptionPicker } from "@/components/option-picker";
import { DataTable } from "@/components/data-table";
import { EmptyState } from "@/components/empty-state";
import { ApiError } from "@/shared/api/unwrap";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { ProjectAvatar } from "@/components/project-avatar";
import { RelativeTime } from "@/components/relative-time";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/shared/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/shared/ui/dialog";
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";

const schema = z.object({
	name: z.string().trim().min(1).max(100),
	slug: z.string().trim().min(1).max(63).regex(/^[a-z0-9][a-z0-9-]*$/),
	platform: z.string().trim().optional(),
});
type FormValues = z.infer<typeof schema>;
type Row = Project & { id: number };

export function ProjectsPage() {
	const { org = "" } = useParams();
	const { t } = useTranslation();
	const navigate = useNavigate();
	const queryClient = useQueryClient();
	const [open, setOpen] = useState(false);
	const list = useQuery(projectsQuery(org));
	const [search, setSearch] = useState("");
	const [state, setState] = useState<string[]>([]);
	const [connection, setConnection] = useState<Pick<Project, "slug" | "platform"> | null>(null);
	const empty = list.data?.length === 0 && !list.error;
	const rows = (list.data ?? []).filter((item) =>
		(item.name + " " + item.slug + " " + (item.platform ?? "")).toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()) &&
		(!state.length || item.is_active === (state[0] === "active")));
	const form = useForm<FormValues>({ resolver: zodResolver(schema), defaultValues: { name: "", slug: "", platform: "" } });

	const create = useMutation({
		mutationFn: (values: FormValues) =>
			projectApi.create(org, { name: values.name, slug: values.slug, platform: values.platform || null }),
		onError: (error) => {
			if (error instanceof ApiError && error.status === 409) {
				form.setError("slug", { type: "conflict" }, { shouldFocus: true });
			}
		},
		onSuccess: async (project) => {
			await queryClient.invalidateQueries({ queryKey: projectKeys.list(org) });
			setOpen(false);
			setSearch("");
			setState([]);
			form.reset();
			setConnection({ slug: project.slug, platform: project.platform });
		},
	});

	const columns: ColumnDef<Row, unknown>[] = [
		{
			accessorKey: "name",
			header: t("projects.columns.name"),
			cell: ({ row }) => (
				<Link className="inline-flex max-w-full items-center gap-2 font-medium hover:underline" to={`/o/${org}/p/${row.original.slug}`} onClick={(e) => e.stopPropagation()}>
					<ProjectAvatar name={row.original.name} slug={row.original.slug} platform={row.original.platform} size="sm" />
					<span className="min-w-0">
						<span className="block truncate">{row.original.name}</span>
						{!row.original.is_active && <span className="text-xs text-muted-foreground sm:hidden">{t("projects.inactive")}</span>}
					</span>
				</Link>
			),
		},
		{ accessorKey: "slug", header: t("projects.columns.slug") },
		{ accessorKey: "platform", header: t("projects.columns.platform"), cell: ({ row }) => row.original.platform ?? "—" },
		{
			accessorKey: "is_active",
			header: t("projects.columns.status"),
			cell: ({ row }) =>
				row.original.is_active ? <StatusBadge tone="success">{t("projects.active")}</StatusBadge> : <StatusBadge>{t("projects.inactive")}</StatusBadge>,
		},
		{ accessorKey: "created_at", header: t("projects.columns.created"), cell: ({ row }) => <RelativeTime value={row.original.created_at} /> },
		{
			id: "connect",
			header: () => null,
			meta: { className: "text-right max-sm:w-40" },
			cell: ({ row }) => row.original.is_active && (
				<Button variant="outline" size="sm" className="h-auto max-w-full whitespace-normal" onClick={() => setConnection(row.original)}>{t("guide.connect")}</Button>
			),
		},
	];

	return (
		<div className="space-y-6">
			<PageHeader
				className="flex-col sm:flex-row"
				title={t("projects.title")}
				description={empty ? undefined : t("projects.description")}
				actions={
					<Dialog open={open} onOpenChange={setOpen}>
						<DialogTrigger asChild>
							<Button>{t("projects.create")}</Button>
						</DialogTrigger>
						<DialogContent className="max-h-[90dvh] grid-cols-[minmax(0,1fr)] overflow-y-auto sm:p-6">
							<DialogHeader>
								<DialogTitle>{t("projects.create")}</DialogTitle>
								<DialogDescription>{t("onboarding.createProject")}</DialogDescription>
							</DialogHeader>
							<form id="create-project" className="space-y-4" onSubmit={form.handleSubmit((values) => { if (!create.isPending) create.mutate(values); })}>
								<FieldGroup>
									<Field>
										<FieldLabel htmlFor="project-name">{t("projects.columns.name")}</FieldLabel>
										<Input id="project-name" maxLength={100} aria-invalid={Boolean(form.formState.errors.name)} {...form.register("name", { onChange: (event) => {
											if (!form.getFieldState("slug").isDirty) {
												const slug = event.target.value.toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 63).replace(/^-|-$/g, "");
												form.setValue("slug", slug, { shouldValidate: form.formState.isSubmitted });
											}
										} })} />
										{form.formState.errors.name && <FieldError>{t("common.required")}</FieldError>}
									</Field>
									<Field>
										<FieldLabel htmlFor="project-slug">{t("projects.columns.slug")}</FieldLabel>
										<Input id="project-slug" autoCapitalize="none" spellCheck={false} aria-describedby="project-slug-hint" aria-invalid={Boolean(form.formState.errors.slug)} {...form.register("slug")} />
										{form.formState.errors.slug
											? <FieldError id="project-slug-hint">{t(form.formState.errors.slug.type === "conflict" ? "onboarding.slugConflict" : "onboarding.slugHint")}</FieldError>
											: <FieldDescription id="project-slug-hint">{t("onboarding.slugHint")}</FieldDescription>}
									</Field>
									<Field>
										<FieldLabel htmlFor="project-platform">{t("projects.columns.platform")}</FieldLabel>
										<Controller name="platform" control={form.control} render={({ field }) => <OptionPicker id="project-platform" label={t("projects.columns.platform")} placeholder={t("onboarding.chooseLater")} items={Object.entries(platforms).map(([value, label]) => ({ value, label }))} values={field.value ? [field.value] : []} onChange={([value]) => field.onChange(value ?? "")} />} />
									</Field>
								</FieldGroup>
								{!(create.error instanceof ApiError && create.error.status === 409) && (
									<ErrorAlert error={create.error instanceof ApiError && create.error.status === 403 ? t("onboarding.projectDenied") : create.error} />
								)}
							</form>
							<DialogFooter>
								<Button type="submit" form="create-project" disabled={create.isPending}>
									{t("common.create")}
								</Button>
							</DialogFooter>
						</DialogContent>
					</Dialog>
				}
			/>
			{connection && (
				<ConnectSdk org={org} project={connection.slug} initialPlatform={connection.platform} onClose={() => setConnection(null)} />
			)}
			{empty && <EmptyState title={t("projects.empty")} description={t("onboarding.firstProject")} />}
			{!empty && <div className="flex flex-wrap items-center gap-2">
				<SearchField className="max-w-sm" label={t("projects.search")} value={search} onChange={setSearch} />
				<OptionPicker label={t("projects.columns.status")} placeholder={t("issues.allStatuses")} items={["active", "inactive"].map((value) => ({ value, label: t(`projects.${value}`) }))} values={state} onChange={setState} />
			</div>}
			{!empty && <DataTable
				mobileHiddenColumns={["slug", "platform", "created_at", "is_active"]}
				columns={columns}
				data={rows}
				isLoading={list.isPending}
				error={list.error}
				onRetry={() => void list.refetch()}
				emptyMessage={t("common.noResults")}
				onRowClick={(row) => navigate(`/o/${org}/p/${row.slug}`)}
			/>}
		</div>
	);
}
