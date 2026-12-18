import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { Controller, useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router";
import { z } from "zod";
import { releaseApi, releaseKeys, releasesQuery, type Release } from "@/entities/release";
import { projectsQuery } from "@/entities/project";
import { ProjectSelect } from "@/blocks/project-select";
import { OptionPicker } from "@/components/option-picker";
import { SearchField } from "@/components/search-field";
import { DataTable } from "@/components/data-table";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { RelativeTime } from "@/components/relative-time";
import { StatCard } from "@/components/stat-card";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/shared/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/shared/ui/dialog";
import { Field, FieldError, FieldGroup, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";

const schema = z.object({
	version: z.string().trim().min(1),
	ref: z.string().trim().optional(),
	projects: z.array(z.string()),
});
type FormValues = z.infer<typeof schema>;
type Row = Release & { id: string };

export function ReleasesPage() {
	const { org = "" } = useParams();
	const { t } = useTranslation();
	const navigate = useNavigate();
	const format = useFormatters();
	const queryClient = useQueryClient();
	const [open, setOpen] = useState(false);
	const list = useQuery(releasesQuery(org));
	const { data: projects = [], error: projectError } = useQuery(projectsQuery(org));
	const [search, setSearch] = useState("");
	const [project, setProject] = useState<string>();
	const [status, setStatus] = useState<string[]>([]);
	const rows = (list.data ?? []).filter((item) =>
		item.version.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()) &&
		(!project || item.projects.some((item) => item.slug === project)) &&
		(!status.length || Boolean(item.dateReleased) === (status[0] === "released")));
	const published = rows.filter((item) => item.dateReleased).length;
	const filtered = Boolean(search.trim() || project || status.length);
	const detailUrl = (version: string) => `/o/${org}/releases/${encodeURIComponent(version)}${project ? `?${new URLSearchParams({ project })}` : ""}`;
	const form = useForm<FormValues>({ resolver: zodResolver(schema), defaultValues: { version: "", ref: "", projects: [] } });

	const create = useMutation({
		mutationFn: (values: FormValues) => releaseApi.create(org, { version: values.version, ref: values.ref || null, projects: values.projects }),
		onSuccess: async (release) => {
			await queryClient.invalidateQueries({ queryKey: releaseKeys.list(org) });
			setOpen(false);
			form.reset();
			navigate(`/o/${org}/releases/${encodeURIComponent(release.version)}`);
		},
	});

	const columns: ColumnDef<Row, unknown>[] = [
		{
			accessorKey: "version",
			header: t("releases.columns.version"),
			cell: ({ row }) => (
				<Link className="block max-w-sm font-mono text-sm wrap-anywhere whitespace-normal hover:underline" to={detailUrl(row.original.version)} onClick={(e) => e.stopPropagation()}>
					{row.original.version}
				</Link>
			),
		},
		{ accessorKey: "ref", header: t("releases.columns.ref"), cell: ({ row }) => <span className="block max-w-48 truncate" title={row.original.ref ?? undefined}>{row.original.ref ?? "—"}</span> },
		{
			id: "status",
			meta: { className: "max-sm:w-36" },
			header: t("releases.columns.status"),
			cell: ({ row }) =>
				row.original.dateReleased ? <StatusBadge tone="success">{t("releases.released")}</StatusBadge> : <StatusBadge tone="warning">{t("releases.unreleased")}</StatusBadge>,
		},
		{ accessorKey: "dateReleased", header: t("releases.publishedAt"), cell: ({ row }) => row.original.dateReleased ? <RelativeTime value={row.original.dateReleased} /> : "—" },
		{ accessorKey: "dateCreated", header: t("releases.columns.created"), cell: ({ row }) => <RelativeTime value={row.original.dateCreated} /> },
		{
			id: "projects",
			header: t("releases.columns.projects"),
			cell: ({ row }) => <span className="block max-w-56 wrap-anywhere whitespace-normal">{row.original.projects.map((project) => project.name).join(", ") || "—"}</span>,
		},
	];

	return (
		<div className="space-y-6">
			<PageHeader
				title={t("releases.title")}
				description={t("releases.overview")}
				actions={
					<Dialog open={open} onOpenChange={(next) => {
						if (create.isPending) return;
						if (next) {
							create.reset();
							form.reset({ version: "", ref: "", projects: project ? [project] : [] });
						}
						setOpen(next);
					}}>
						<DialogTrigger asChild>
							<Button>{t("releases.create")}</Button>
						</DialogTrigger>
						<DialogContent>
							<DialogHeader>
								<DialogTitle>{t("releases.create")}</DialogTitle>
								<DialogDescription>{t("releases.createDescription")}</DialogDescription>
							</DialogHeader>
							<form id="create-release" className="space-y-4" onSubmit={form.handleSubmit((values) => create.mutate(values))}>
								<FieldGroup>
									<Field>
										<FieldLabel htmlFor="release-version">{t("releases.columns.version")}</FieldLabel>
										<Input id="release-version" maxLength={200} aria-invalid={Boolean(form.formState.errors.version)} placeholder="app@1.2.0" {...form.register("version")} />
										{form.formState.errors.version && <FieldError>{t("common.required")}</FieldError>}
									</Field>
									<Field>
										<FieldLabel htmlFor="release-ref">{t("releases.columns.ref")}</FieldLabel>
										<Input id="release-ref" {...form.register("ref")} />
									</Field>
									<Field>
										<FieldLabel htmlFor="release-projects">{t("releases.projects")}</FieldLabel>
										<Controller name="projects" control={form.control} render={({ field }) => <OptionPicker id="release-projects" label={t("projects.select")} placeholder={t("projects.select")} items={projects.map((item) => ({ value: item.slug, label: item.name }))} values={field.value} onChange={field.onChange} multiple />} />
									</Field>
								</FieldGroup>
								<ErrorAlert error={create.error ?? projectError} />
							</form>
							<DialogFooter>
								<Button type="submit" form="create-release" disabled={create.isPending}>
									{t("common.create")}
								</Button>
							</DialogFooter>
						</DialogContent>
					</Dialog>
				}
			/>
			{list.data && list.data.length > 0 && (
				<div className="grid grid-cols-2 gap-3 sm:grid-cols-3 max-sm:[&>*:first-child]:col-span-2">
					<StatCard label={t("releases.matches")} value={format.number(rows.length)} />
					<StatCard label={t("releases.released")} value={format.number(published)} />
					<StatCard label={t("releases.unreleased")} value={format.number(rows.length - published)} />
				</div>
			)}
			<div className="flex flex-wrap items-center gap-2 max-sm:[&>*]:max-w-full">
				<SearchField className="max-w-sm" label={t("releases.search")} value={search} onChange={setSearch} />
				<ProjectSelect org={org} value={project} onValueChange={setProject} allowAll />
				<OptionPicker label={t("releases.filterStatus")} placeholder={t("releases.allStatuses")} items={["released", "unreleased"].map((value) => ({ value, label: t(`releases.${value}`) }))} values={status} onChange={setStatus} />
				{filtered && <Button variant="ghost" onClick={() => { setProject(undefined); setStatus([]); setSearch(""); }}>{t("common.resetFilters")}</Button>}
			</div>
			<DataTable
				mobileHiddenColumns={["ref", "projects", "dateCreated", "dateReleased"]}
				columns={columns}
				data={rows.map((release) => ({ ...release, id: release.version }))}
				isLoading={list.isPending}
				error={list.error}
				onRetry={() => void list.refetch()}
				emptyMessage={t(filtered ? "common.noResults" : "releases.empty")}
				onRowClick={(row) => navigate(detailUrl(row.version))}
			/>
		</div>
	);
}
