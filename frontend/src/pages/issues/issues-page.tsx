import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshIcon } from "@solar-icons/react/linear/refresh";
import { EmptyState } from "@/components/empty-state";
import { useLayoutEffect, useRef, useState } from "react";
import { useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Link, useLocation, useParams } from "react-router";
import {
	issueApi,
	issueFilterValuesQuery,
	issueSorts,
	issueViewsQuery,
	issuesQuery,
	type IssueListFilters,
	type IssueSort,
} from "@/entities/issue";
import { statsPeriods, type StatsPeriod } from "@/entities/dashboard";
import { membersQuery } from "@/entities/organization";
import { projectsQuery } from "@/entities/project";
import { releasesQuery } from "@/entities/release";
import { meQuery } from "@/entities/session";
import { CursorPagination } from "@/components/cursor-pagination";
import { OptionPicker } from "@/components/option-picker";
import { useIsMobile } from "@/shared/hooks/use-mobile";
import { CloseCircleIcon } from "@solar-icons/react/linear/close-circle";
import { FilterIcon } from "@solar-icons/react/linear/filter";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { apiClient } from "@/shared/api/client";
import { ApiError, unwrap } from "@/shared/api/unwrap";
import { IssueSearch } from "./issue-search";
import { IssueTable } from "./issue-table";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { PeriodSelect } from "@/components/period-select";
import { Button } from "@/shared/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/shared/ui/dialog";
import { Field, FieldError, FieldGroup, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/shared/ui/select";
import { Switch } from "@/shared/ui/switch";
import { Label } from "@/shared/ui/label";

const defaultQuery = "is:unresolved";
const presets = [
	{ query: defaultQuery, label: "issues.status.unresolved" },
	{ query: "is:unresolved priority:high", label: "triage.urgent" },
	{ query: "assigned:me", label: "issues.assignedToMe" },
	{ query: "assigned:none", label: "issues.unassigned" },
	{ query: "", label: "issues.allStatuses" },
] as const;

export function IssuesPage() {
	const { org = "" } = useParams();
	return <IssueList key={org} org={org} />;
}

function IssueList({ org }: { org: string }) {
	const { t } = useTranslation();
	const queryClient = useQueryClient();
	const { params, apply, cursorHref } = useUrlFilters();
	const query = params.get("query") ?? defaultQuery;
	const projects = params.getAll("project");
	const environments = params.getAll("environment");
	const requestedPeriod = params.get("period") as StatsPeriod | "all" | null;
	const period = requestedPeriod === "all" || (requestedPeriod && statsPeriods.includes(requestedPeriod))
		? requestedPeriod
		: "24h";
	const requestedSort = params.get("sort") as IssueSort | null;
	const sort = requestedSort && issueSorts.includes(requestedSort) ? requestedSort : "date";
	const viewId = params.get("view");
	const cursor = params.get("cursor") ?? undefined;

	const filters: IssueListFilters = {
		query,
		projects: projects.length ? projects : undefined,
		environments: environments.length ? environments : undefined,
		statsPeriod: period === "all" ? undefined : period,
		sort,
	};
	const [searchRevision, setSearchRevision] = useState(0);
	const [viewOpen, setViewOpen] = useState(false);
	const mobile = useIsMobile();
	const [filtersOpen, setFiltersOpen] = useState(false);
	const location = useLocation();
	const results = useRef<HTMLDivElement>(null);
	const restored = useRef<string | null>(null);

	const list = useQuery(issuesQuery(org, filters, cursor));
	const { data, isPending, error } = list;
	const { data: views = [] } = useQuery(issueViewsQuery(org));
	const { data: allProjects = [] } = useQuery(projectsQuery(org));
	const { data: allEnvironments = [] } = useQuery(issueFilterValuesQuery(org, projects, "environment"));
	const { data: tags = [] } = useQuery(issueFilterValuesQuery(org, projects));
	const { data: members = [] } = useQuery(membersQuery(org));
	const { data: releases = [] } = useQuery(releasesQuery(org));
	const teams = useQuery({
		queryKey: ["teams", org],
		queryFn: () => unwrap(apiClient.GET("/api/0/organizations/{org}/teams/", { params: { path: { org } } })),
	});
	const teamOptions = (teams.data ?? []).map(team => ({ value: `team:${team.id}`, label: t("triage.team", { name: team.slug }) }));
	const { data: user } = useQuery(meQuery());

	const activeView = views.find((view) => String(view.id) === viewId);
	const invalid = error instanceof ApiError && error.code === "invalid_query" ? error.message : undefined;
	const rows = data?.items ?? [];
	useLayoutEffect(() => {
		const id = window.history.state?.focusedIssue ?? location.state?.issueId;
		if (!id || list.isFetching || restored.current === location.key) return;
		restored.current = location.key;
		const link = document.getElementById(`issue-link-${id}`);
		const target = link ?? results.current;
		target?.focus({ preventScroll: true });
		target?.scrollIntoView({ block: link ? "center" : "start" });
	}, [location, list.isFetching]);
	const platforms = [...new Set([...allProjects.map((project) => project.platform), ...rows.map((row) => row.platform)])]
		.flatMap((value) => value ? [{ value, label: value }] : []);
	const applyView = (id: string) => {
		const view = views.find((item) => String(item.id) === id);
		if (!view) return;
		setSearchRevision((value) => value + 1);
		apply({
			view: id,
			query: view.query,
			sort: view.sort,
			period: view.period,
			project: view.project_slugs?.length ? view.project_slugs : view.project_slug,
			environment: view.environments,
		});
	};
	const deleteView = useMutation({
		mutationFn: (id: number) => issueApi.removeView(org, id),
		onSuccess: () => {
			void queryClient.invalidateQueries({ queryKey: ["issues", org, "views"] });
			apply({ view: null });
		},
	});
	const allTime = !query && !projects.length && !environments.length && period === "all";
	const quiet = query === defaultQuery && !projects.length && !environments.length && period === "24h";
	function reset() {
		setSearchRevision((value) => value + 1);
		apply({ query: null, project: null, environment: null, period: null, sort: null, view: null });
	}
	const sortPicker = (
		<Select value={sort} onValueChange={(value) => apply({ sort: value, view: null })}>
			<SelectTrigger aria-label={t("common.sort")} className="w-auto"><SelectValue /></SelectTrigger>
			<SelectContent>
				{issueSorts.map((item) => <SelectItem key={item} value={item}>{t(`issues.sort.${item}`)}</SelectItem>)}
			</SelectContent>
		</Select>
	);
	return (
		<div className="min-w-0 space-y-3 sm:space-y-4">
			<PageHeader
				title={t("issues.title")}
				className="items-center [&_[data-slot=page-header-actions]]:min-w-0 [&_[data-slot=page-header-actions]]:max-w-full [&_button]:max-w-full"
				actions={<>
					{views.length > 0 && <OptionPicker
						label={t("issues.views.title")}
						placeholder={t("issues.views.title")}
						items={views.map((view) => ({ value: String(view.id), label: `${view.name} · ${t(view.shared ? "dashboards.shared" : "dashboards.personal")}` }))}
						values={viewId ? [viewId] : []}
						onChange={([id]) => id ? applyView(id) : apply({ view: null })}
					/>}
					{activeView && activeView.user_id === user?.id && (
						<ConfirmDialog
							trigger={<Button variant="ghost" size="sm">{t("issues.views.delete")}</Button>}
							title={t("issues.views.delete")}
							pending={deleteView.isPending}
							onConfirm={() => deleteView.mutateAsync(activeView.id)}
						/>
					)}
					<Button variant="outline" onClick={() => setViewOpen(true)}>{t("issues.views.save")}</Button>
					<Button variant="ghost" size="icon" aria-label={t("common.refresh")} title={t("common.refresh")} disabled={list.isFetching} onClick={() => void list.refetch()}>
						<RefreshIcon className={list.isFetching ? "motion-safe:animate-spin" : undefined} />
					</Button>
				</>}
			/>
			<section aria-label={t("issues.search")} className="space-y-2 [&_button]:max-w-full">
				<div className="flex flex-wrap items-center gap-2">
					{mobile && <Button variant="outline" aria-expanded={filtersOpen} onClick={() => setFiltersOpen(!filtersOpen)}>
						<FilterIcon />{t("issues.inbox.filters")}
					</Button>}
					{!mobile || filtersOpen ? <>
						<OptionPicker
							label={t("projects.select")}
							placeholder={t("projects.all")}
							items={allProjects.map((project) => ({ value: project.slug, label: project.name }))}
							values={projects}
							onChange={(project) => apply({ project, environment: null, view: null })}
							multiple
						/>
						<OptionPicker
							label={t("issues.environment")}
							placeholder={t("issues.allEnvironments")}
							items={allEnvironments.map((value) => ({ value, label: value }))}
							values={environments}
							onChange={(environment) => apply({ environment, view: null })}
							multiple
						/>
						<PeriodSelect value={period} options={[...statsPeriods, "all"] as const} onValueChange={(period) => apply({ period, view: null })} />
						{mobile && sortPicker}
					</> : <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground">
						{[...projects, ...environments, t(`periods.${period}`), t(`issues.sort.${sort}`)].join(" · ")}
					</span>}
					{query === defaultQuery && <Button variant="secondary" size="sm" onClick={() => apply({ query: "", view: null })}>
						{t("issues.status.unresolved")} <CloseCircleIcon />
					</Button>}
					{!query && <span className="text-sm text-muted-foreground">{t("issues.allStatuses")}</span>}
					{(!quiet || sort !== "date" || viewId || cursor) && <Button variant="ghost" size="sm" className="ml-auto text-muted-foreground" onClick={reset}>{t("common.resetFilters")}</Button>}
				</div>
				<div className="flex items-start gap-2">
					<IssueSearch
						revision={searchRevision}
						org={org}
						projects={projects}
						query={query}
						presets={presets.map(({ query, label }) => ({ value: query, label: t(label) }))}
						onApply={(next) => apply({ query: next, view: null })}
						invalid={invalid}
						tags={tags}
						assignees={[...teamOptions, ...members.map((member) => ({ value: String(member.id), label: member.email }))]}
						releases={releases.map((release) => ({ value: release.version, label: release.version }))}
						platforms={platforms}
					/>
					{!mobile && sortPicker}
				</div>
			</section>
			<div role="region" aria-label={t("issues.results")} ref={results} tabIndex={-1} className="scroll-mt-24 focus-visible:ring-2 focus-visible:ring-ring">
				<span className="sr-only" role="status">{list.isFetching ? t("common.loading") : data && t("common.pageRows", { count: rows.length })}</span>
				{!invalid && (!isPending && !error && !rows.length ? (
					<EmptyState
						title={cursor ? t("issues.empty") : allTime ? t("issues.emptyTitle") : quiet ? t("issues.inbox.quiet") : t("issues.empty")}
						description={cursor || quiet ? undefined : allTime ? t("issues.emptyDescription") : t("issues.inbox.noMatches")}
						action={cursor ? (
							<Button variant="outline" onClick={() => apply({})}>{t("issues.inbox.firstPage")}</Button>
						) : allTime ? (
							<Button asChild variant="outline"><Link to={`/o/${org}/projects`}>{t("nav.projects")}</Link></Button>
						) : (
							<Button variant="outline" onClick={() => apply({ query: "", project: null, environment: null, period: "all", view: null })}>{t("issues.inbox.showAll")}</Button>
						)}
					/>
				) : (
					<IssueTable
						key={params.toString()}
						org={org}
						rows={rows}
						members={members}
						teams={teamOptions}
						userId={user?.id}
						isLoading={isPending}
						error={error}
						onRetry={() => void list.refetch()}
					/>
				))}
			</div>
			<CursorPagination previous={data?.previous} next={data?.next} count={data?.items.length} href={cursorHref} />
			<SaveViewDialog
				open={viewOpen}
				onOpenChange={setViewOpen}
				org={org}
				query={query}
				sort={sort}
				period={period}
				projects={projects}
				environments={environments}
				onSaved={() => void queryClient.invalidateQueries({ queryKey: ["issues", org, "views"] })}
			/>
		</div>
	);
}

function SaveViewDialog({
	open,
	onOpenChange,
	org,
	query,
	sort,
	period,
	projects,
	environments,
	onSaved,
}: {
	open: boolean;
	onOpenChange: (open: boolean) => void;
	org: string;
	query: string;
	sort: IssueSort;
	period: StatsPeriod | "all";
	projects: string[];
	environments: string[];
	onSaved: () => void;
}) {
	const { t } = useTranslation();
	const form = useForm<{ name: string; shared: boolean }>({ defaultValues: { name: "", shared: false } });
	const save = useMutation({
		mutationFn: (values: { name: string; shared: boolean }) =>
			issueApi.createView(org, {
				name: values.name,
				query,
				sort,
				period,
				project_slug: projects.length === 1 ? projects[0] : null,
				project_slugs: projects,
				environments,
				shared: values.shared,
			}),
		onSuccess: () => {
			onSaved();
			onOpenChange(false);
			form.reset();
		},
	});

	return (
		<Dialog open={open} onOpenChange={onOpenChange}>
			<DialogContent>
				<DialogHeader>
					<DialogTitle>{t("issues.views.save")}</DialogTitle>
					<DialogDescription className="wrap-anywhere">{[query || t("issues.allStatuses"), projects.join(", "), environments.join(", "), t(`periods.${period}`)].filter(Boolean).join(" · ")}</DialogDescription>
				</DialogHeader>
				<form id="save-view" className="space-y-4" onSubmit={form.handleSubmit((values) => save.mutate(values))}>
					<FieldGroup>
						<Field>
							<FieldLabel htmlFor="view-name">{t("issues.views.name")}</FieldLabel>
							<Input id="view-name" aria-invalid={Boolean(form.formState.errors.name)} {...form.register("name", { required: t("common.required"), maxLength: 100 })} />
								<FieldError errors={[form.formState.errors.name]} />
						</Field>
						<Field orientation="horizontal">
							<Switch id="view-shared" checked={form.watch("shared")} onCheckedChange={(checked) => form.setValue("shared", checked)} />
							<Label htmlFor="view-shared">{t("issues.views.shared")}</Label>
						</Field>
					</FieldGroup>
					<ErrorAlert error={save.error} />
				</form>
				<DialogFooter>
					<Button type="submit" form="save-view" disabled={save.isPending}>
						{t("common.save")}
					</Button>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}
