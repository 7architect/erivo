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
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { ProjectAvatar } from "@/components/project-avatar";
import { RelativeTime } from "@/components/relative-time";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/shared/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/shared/ui/dialog";
import { Field, FieldError, FieldGroup, FieldLabel } from "@/shared/ui/field";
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
	const [created, setCreated] = useState<Pick<Project, "slug" | "platform"> | null>(null);
	const rows = (list.data ?? []).filter((item) =>
		(item.name + " " + item.slug + " " + (item.platform ?? "")).toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()) &&
		(!state.length || item.is_active === (state[0] === "active")));
	const form = useForm<FormValues>({ resolver: zodResolver(schema), defaultValues: { name: "", slug: "", platform: "" } });

	const create = useMutation({
		mutationFn: (values: FormValues) =>
			projectApi.create(org, { name: values.name, slug: values.slug, platform: values.platform || null }),
		onSuccess: async (project) => {
			await queryClient.invalidateQueries({ queryKey: projectKeys.list(org) });
			setOpen(false);
			form.reset();
			setCreated({ slug: project.slug, platform: project.platform });
		},
	});

	const columns: ColumnDef<Row, unknown>[] = [
		{
			accessorKey: "name",
			header: t("projects.columns.name"),
			cell: ({ row }) => (
				<Link className="inline-flex items-center gap-2 font-medium hover:underline" to={`/o/${org}/p/${row.original.slug}`} onClick={(e) => e.stopPropagation()}>
					<ProjectAvatar name={row.original.name} slug={row.original.slug} platform={row.original.platform} size="sm" />
					{row.original.name}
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
	];

	return (
		<div className="space-y-6">
			<PageHeader
				title={t("projects.title")}
				description={t("projects.description")}
				actions={
					<Dialog open={open} onOpenChange={setOpen}>
						<DialogTrigger asChild>
							<Button>{t("projects.create")}</Button>
						</DialogTrigger>
						<DialogContent>
							<DialogHeader>
								<DialogTitle>{t("projects.create")}</DialogTitle>
								<DialogDescription>{t("projects.createDescription")}</DialogDescription>
							</DialogHeader>
							<form id="create-project" className="space-y-4" onSubmit={form.handleSubmit((values) => create.mutate(values))}>
								<FieldGroup>
									<Field>
										<FieldLabel htmlFor="project-name">{t("projects.columns.name")}</FieldLabel>
										<Input id="project-name" aria-invalid={Boolean(form.formState.errors.name)} {...form.register("name", { onChange: (event) => {
											if (!form.getFieldState("slug").isDirty) {
												const slug = event.target.value.toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 63).replace(/^-|-$/g, "");
												form.setValue("slug", slug);
											}
										} })} />
										{form.formState.errors.name && <FieldError>{t("common.invalidValue")}</FieldError>}
									</Field>
									<Field>
										<FieldLabel htmlFor="project-slug">{t("projects.columns.slug")}</FieldLabel>
										<Input id="project-slug" aria-invalid={Boolean(form.formState.errors.slug)} {...form.register("slug")} />
										{form.formState.errors.slug && <FieldError>{t("common.invalidValue")}</FieldError>}
									</Field>
									<Field>
										<FieldLabel htmlFor="project-platform">{t("projects.columns.platform")}</FieldLabel>
										<Controller name="platform" control={form.control} render={({ field }) => <OptionPicker id="project-platform" label={t("projects.columns.platform")} placeholder={t("projects.columns.platform")} items={Object.entries(platforms).map(([value, label]) => ({ value, label }))} values={field.value ? [field.value] : []} onChange={([value]) => field.onChange(value ?? "")} />} />
									</Field>
								</FieldGroup>
								<ErrorAlert error={create.error} />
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
			{created && (
				<ConnectSdk org={org} project={created.slug} initialPlatform={created.platform} onClose={() => setCreated(null)} />
			)}
			<div className="flex flex-wrap items-center gap-2">
				<SearchField className="max-w-sm" label={t("projects.search")} value={search} onChange={setSearch} />
				<OptionPicker label={t("projects.columns.status")} placeholder={t("issues.allStatuses")} items={["active", "inactive"].map((value) => ({ value, label: t(`projects.${value}`) }))} values={state} onChange={setState} />
			</div>
			<DataTable
				columns={columns}
				data={rows}
				isLoading={list.isPending}
				error={list.error}
				onRetry={() => void list.refetch()}
				emptyMessage={t("projects.empty")}
				onRowClick={(row) => navigate(`/o/${org}/p/${row.slug}`)}
			/>
		</div>
	);
}
