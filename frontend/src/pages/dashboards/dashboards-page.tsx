import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router";
import { AddCircleIcon } from "@solar-icons/react/linear/add-circle";
import { ArrowRightIcon } from "@solar-icons/react/linear/arrow-right";
import { ChartIcon } from "@solar-icons/react/linear/chart";
import { PulseIcon } from "@solar-icons/react/linear/pulse";
import { RefreshIcon } from "@solar-icons/react/linear/refresh";
import { WidgetIcon } from "@solar-icons/react/linear/widget";
import { ProjectSelect } from "@/blocks/project-select";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { PeriodSelect } from "@/components/period-select";
import { SearchField } from "@/components/search-field";
import { dashboardApi, dashboardKeys, dashboardsQuery, statsPeriods, type DashboardConfig } from "@/entities/dashboard";
import { meQuery } from "@/entities/session";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { Alert, AlertTitle } from "@/shared/ui/alert";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardTitle } from "@/shared/ui/card";
import { Skeleton } from "@/shared/ui/skeleton";
import { Tabs, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import { DashboardCanvas } from "./dashboard-canvas";
import { presetNames } from "./presets";
import { dashboardPeriod, parseWidgets } from "./widget-config";

const presetIcons = { overview: WidgetIcon, performance: PulseIcon, ingestion: ChartIcon };

export function DashboardsPage() {
	const { org = "", dashboardId } = useParams();
	const { t } = useTranslation();
	const list = useQuery(dashboardsQuery(org));
	const user = useQuery(meQuery());
	const dashboards = list.data ?? [];
	const selected = dashboards.find((item) => String(item.id) === dashboardId);
	const path = `/o/${org}/dashboards`;
	const { params, apply } = useUrlFilters();
	const search = params.get("query") ?? "";
	const filter = params.get("scope");
	const scope = filter === "mine" || filter === "shared" ? filter : "all";
	const library = new URLSearchParams();
	if (search) library.set("query", search);
	if (scope !== "all") library.set("scope", scope);
	const filters = library.size ? `?${library}` : "";
	const term = search.trim().toLocaleLowerCase();
	const matches = dashboards.filter((item) => {
		if (scope === "mine" && item.user_id !== user.data?.id) return false;
		if (scope === "shared" && !item.shared) return false;
		return !term || item.name.toLocaleLowerCase().includes(term)
			|| parseWidgets(item).some(({ title }) => title.toLocaleLowerCase().includes(term));
	});
	const create = `${path}/new`;
	const feedback = <>
		{list.isPending && <Skeleton className="h-44" />}
		{(list.error || user.error) && <div className="space-y-2">
			<ErrorAlert error={list.error ?? user.error} />
			<Button variant="outline" onClick={() => {
				if (list.error) void list.refetch();
				if (user.error) void user.refetch();
			}}>{t("common.retry")}</Button>
		</div>}
	</>;

	if (dashboardId) return <div className="space-y-4">
		<Link className="text-sm text-muted-foreground hover:underline" to={path + filters}>{t("dashboards.back")}</Link>
		{feedback}
		{selected ? <DashboardDetail org={org} dashboard={selected} owned={selected.user_id === user.data?.id} />
			: list.isSuccess && <EmptyState title={t("common.noResults")} />}
	</div>;

	return (
		<div className="space-y-7">
			<PageHeader title={t("dashboards.title")} className="max-sm:flex-col" actions={
				<Button asChild><Link to={create}><AddCircleIcon />{t("dashboards.create")}</Link></Button>
			} />
			<section className="space-y-3">
				<h2 className="text-sm font-semibold">{t("dashboards.ui.templates")}</h2>
				<div className="grid gap-3 lg:grid-cols-3">
					{presetNames.map((name) => {
						const Icon = presetIcons[name];
						return <Link key={name} to={`${create}?preset=${name}`} className="group rounded-xl outline-offset-2">
							<Card className="h-full bg-muted/30 py-4 transition-colors group-hover:border-ring group-hover:bg-muted/60">
								<CardContent className="flex items-start gap-3 px-4">
									<Icon className="size-9 shrink-0 rounded-lg border bg-card p-2 text-chart-1" />
									<div className="min-w-0 flex-1 space-y-1">
										<CardTitle className="text-sm wrap-anywhere">{t(`dashboards.ui.${name}`)}</CardTitle>
										<CardDescription className="text-xs leading-5">{t(`dashboards.ui.${name}Hint`)}</CardDescription>
									</div>
									<ArrowRightIcon className="size-4 shrink-0 text-muted-foreground group-hover:text-foreground" />
								</CardContent>
							</Card>
						</Link>;
					})}
				</div>
			</section>
			<section className="space-y-4 border-t pt-5">
				<h2 className="flex items-center gap-2 text-sm font-semibold" aria-live="polite" aria-atomic="true">{t("dashboards.ui.library")}
					{list.data && <Badge variant="secondary">{matches.length}</Badge>}
				</h2>
				{feedback}
				{dashboards.length > 0 && <>
					<div className="flex flex-wrap items-center justify-between gap-3">
						<Tabs value={scope} onValueChange={(value) => apply({ scope: value === "all" ? null : value })}>
							<TabsList aria-label={t("dashboards.ui.library")}>
								<TabsTrigger value="all">{t("dashboards.ui.all")}</TabsTrigger>
								<TabsTrigger value="mine" disabled={!user.data}>{t("dashboards.ui.mine")}</TabsTrigger>
								<TabsTrigger value="shared">{t("dashboards.shared")}</TabsTrigger>
							</TabsList>
						</Tabs>
						<SearchField className="max-w-sm" label={t("dashboards.ui.search")} value={search} onChange={(query) => apply({ query: query || null }, true)} />
					</div>
					<div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
						{matches.map((item) => {
							const widgets = parseWidgets(item);
							return <Link key={item.id} to={`${path}/${item.id}${filters}`} className="group min-w-0 rounded-xl outline-offset-2">
								<Card className="h-full gap-3 transition-colors group-hover:border-ring">
									<CardContent className="flex h-full flex-col gap-3">
										<div className="flex items-center justify-between gap-2">
											<Badge variant={item.shared ? "secondary" : "outline"}>{t(item.shared ? "dashboards.shared" : "dashboards.personal")}</Badge>
											<ArrowRightIcon className="size-4 text-muted-foreground group-hover:text-foreground" />
										</div>
										<CardTitle className="wrap-anywhere">{item.name}</CardTitle>
										<CardDescription className="line-clamp-2 wrap-anywhere">{widgets.map(({ title }) => title).join(" · ")}</CardDescription>
										<div className="mt-auto flex items-center gap-2 border-t pt-3 text-xs text-muted-foreground">
											<WidgetIcon className="size-4" />{t("dashboards.widgets")} · {item.widgets.length}
										</div>
									</CardContent>
								</Card>
							</Link>;
						})}
					</div>
					{!matches.length && <EmptyState title={t("common.noResults")} action={
						<Button variant="outline" onClick={() => apply({ query: null, scope: null })}>{t("common.resetFilters")}</Button>
					} />}
				</>}
				{list.isSuccess && !dashboards.length && <EmptyState title={t("dashboards.empty")} description={t("dashboards.emptyDescription")} />}
			</section>
		</div>
	);
}

function DashboardDetail({ org, dashboard, owned }: { org: string; dashboard: DashboardConfig; owned: boolean }) {
	const { t } = useTranslation();
	const navigate = useNavigate();
	const client = useQueryClient();
	const { params, apply } = useUrlFilters();
	const period = dashboardPeriod(params);
	const project = params.get("project") || undefined;
	const path = `/o/${org}/dashboards`;
	const widgets = parseWidgets(dashboard);
	const invalid = widgets.length !== dashboard.widgets.length;
	const visible = project ? widgets.filter((widget) => !widget.project_slug || widget.project_slug === project)
		.map((widget) => ({ ...widget, project_slug: project })) : widgets;
	const hidden = widgets.length - visible.length;
	const [refreshing, setRefreshing] = useState(false);
	async function refresh() {
		setRefreshing(true);
		try {
			await Promise.all([
				client.refetchQueries({ queryKey: dashboardKeys.list(org), type: "active" }),
				client.refetchQueries({ queryKey: ["metrics", org], type: "active" }),
			]);
		} finally {
			setRefreshing(false);
		}
	}
	const remove = useMutation({
		mutationFn: () => dashboardApi.remove(org, dashboard.id),
		onSuccess: () => {
			void client.invalidateQueries({ queryKey: dashboardKeys.list(org), exact: true });
			navigate(path, { replace: true });
		},
	});
	return <>
		<PageHeader title={dashboard.name} className="max-sm:flex-col" eyebrow={
			<><Badge variant="secondary">{t(dashboard.shared ? "dashboards.shared" : "dashboards.personal")}</Badge>{t("dashboards.widgets")} · {visible.length}</>
		} actions={owned && <>
			<ConfirmDialog trigger={<Button variant="ghost" className="text-destructive">{t("common.delete")}</Button>}
				title={<span className="wrap-anywhere">{t("dashboards.deleteTitle", { name: dashboard.name })}</span>} description={t("dashboards.ui.removeHint")}
				pending={remove.isPending} onConfirm={() => remove.mutateAsync()} />
			{!invalid && <Button asChild><Link to={`${path}/${dashboard.id}/edit${params.size ? `?${params}` : ""}`}>{t("common.edit")}</Link></Button>}
		</>} />
		{invalid && <Alert variant="destructive"><AlertTitle>{t("dashboards.ui.invalidWidgets")}</AlertTitle></Alert>}
		<div className="space-y-2 rounded-xl border bg-muted/20 p-3">
			<div className="flex flex-wrap items-center gap-2">
				<div className="grid w-full min-w-0 sm:w-56"><ProjectSelect org={org} value={project} onValueChange={(project) => apply({ project })} allowAll /></div>
				<PeriodSelect value={period} options={statsPeriods} onValueChange={(period) => apply({ period })} />
				<Button variant="outline" className="ml-auto" onClick={refresh} disabled={refreshing}>
					<RefreshIcon className={refreshing ? "animate-spin" : undefined} />{t("common.refresh")}
				</Button>
				{(project || period !== "24h") && <Button variant="ghost" size="sm" onClick={() => apply({ project: null, period: null })}>{t("common.resetFilters")}</Button>}
			</div>
			{widgets.some((widget) => widget.project_slug) && <p className="text-xs leading-5 text-muted-foreground" role="status">
				{hidden ? t("dashboards.ui.hidden", { count: hidden }) : t("dashboards.ui.scope")}
			</p>}
		</div>
		{hidden && !visible.length ? <EmptyState title={t("common.noResults")} action={
			<Button variant="outline" onClick={() => apply({ project: null })}>{t("projects.all")}</Button>
		} /> : <DashboardCanvas org={org} widgets={visible} period={period} />}
	</>;
}
