import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { traceQuery } from "@/entities/transaction";
import { CopyButton } from "@/components/copy-button";
import { DataTable } from "@/components/data-table";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { ProjectAvatar } from "@/components/project-avatar";
import { StatusBadge } from "@/components/status-badge";
import { TraceViewer } from "@/components/trace-viewer";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { ApiError } from "@/shared/api/unwrap";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import { TraceTimeline } from "./trace-timeline";
import { Button } from "@/shared/ui/button";
import { ButtonGroup } from "@/shared/ui/button-group";
import { Skeleton } from "@/shared/ui/skeleton";
import { traceTree, type TraceRow } from "./trace-tree";

export function TraceDetailPage() {
	const { org = "", project = "", traceId = "" } = useParams();
	const { t } = useTranslation();
	const format = useFormatters();
	const { params, apply } = useUrlFilters();
	const scope = params.get("scope") === "project" ? "project" : "organization";
	const timeline = params.get("view") === "timeline";
	const { data, isPending, isFetching, error, refetch } = useQuery({
		...traceQuery(org, project, traceId, scope),
		enabled: !timeline,
	});
	const noTransactions = error instanceof ApiError && error.status === 404;
	const rows = useMemo(() => traceTree(data?.transactions ?? []), [data]);
	const waterfall = useMemo(() => rows.map((row) => ({
		...row,
		tags: { ...row.tags, "service.name": row.service },
	})), [rows]);

	function logsHref(slug?: string) {
		const query = new URLSearchParams({ trace: traceId, period: "30d" });
		if (slug) query.set("project", slug);
		return `/o/${org}/logs?${query}`;
	}

	const columns: ColumnDef<TraceRow>[] = [
		{
			accessorKey: "name", header: t("transactions.columns.name"),
			cell: ({ row: { original: item } }) => (
				<div className="flex items-center gap-2 py-1" style={{ paddingLeft: Math.min(item.depth, 12) * 16 }}>
					{item.depth > 0 && <span aria-hidden className="-mt-3 h-3 w-3 rounded-bl border-b border-l border-muted-foreground/60" />}
					<div>
						<Link className="block max-w-72 truncate font-medium hover:underline" title={item.name}
							to={`/o/${org}/p/${item.project_slug}/transactions/${item.id}`}>
							{item.name}
						</Link>
						{item.op && <div className="text-xs text-muted-foreground">{item.op}</div>}
					</div>
				</div>
			),
		},
		{
			accessorKey: "project_slug", header: t("traces.service"),
			cell: ({ row: { original: item } }) => (
				<Link className="flex items-center gap-2 hover:underline" title={t("traces.onlyProject", { project: item.project_slug })}
					to={`/o/${org}/p/${item.project_slug}/traces/${traceId}?scope=project`}>
					<ProjectAvatar name={item.project_name} slug={item.project_slug} size="xs" />
					<div className="max-w-48">
						<div className="truncate">{item.project_name}</div>
						{item.service !== item.project_name && <div className="truncate text-xs text-muted-foreground">{item.service}</div>}
					</div>
				</Link>
			),
		},
		{
			accessorKey: "status", header: t("transactions.columns.status"),
			cell: ({ row: { original: { status } } }) => status
				? <StatusBadge tone={status === "ok" || status === "success" ? "success" : "danger"}>{status}</StatusBadge>
				: "—",
		},
		{
			accessorKey: "startedAt", header: t("transactions.columns.started"),
			cell: ({ row: { original: item } }) => (
				<div className="tabular-nums">
					+{format.duration(item.offset)}
					<div className="text-xs text-muted-foreground">{format.dateTime(item.startedAt)}</div>
				</div>
			),
		},
		{ accessorKey: "durationMs", header: t("transactions.columns.duration"), cell: ({ row }) => format.duration(row.original.durationMs) },
		{
			id: "logs", header: t("logs.title"),
			cell: ({ row: { original: item } }) => (
				<Link className="hover:underline" to={logsHref(item.project_slug)} aria-label={t("traces.projectLogs", { project: item.project_name })}>
					{t("logs.title")}
				</Link>
			),
		},
	];

	return (
		<div className="space-y-3">
			<PageHeader className="max-sm:flex-col" title={t("traces.title")} description={<span className="font-mono break-all">{traceId}</span>} actions={
				<>
					<CopyButton value={traceId} />
					<Button asChild variant="outline">
						<Link to={logsHref(scope === "project" ? project : undefined)}>{t("logs.title")}</Link>
					</Button>
				</>
			} />
			<ButtonGroup aria-label={t("traces.scope")} className="max-w-full">
				{(["organization", "project"] as const).map((value) => (
					<Button key={value} size="sm" className="min-w-0 shrink" variant={scope === value ? "default" : "outline"}
						aria-pressed={scope === value}
						onClick={() => scope !== value && apply({ scope: value, span: null, item: null, transaction: null })}>
						<span className="truncate">{value === "organization" ? t("projects.all") : t("traces.onlyProject", { project })}</span>
					</Button>
				))}
			</ButtonGroup>
			<Tabs value={timeline || noTransactions ? "timeline" : "waterfall"}
				onValueChange={(value) => apply({ view: value === "timeline" ? value : null })}>
				<TabsList className="max-w-full" aria-label={t("traces.title")}>
					<TabsTrigger value="waterfall" disabled={noTransactions}>{t("traces.waterfall")}</TabsTrigger>
					<TabsTrigger value="timeline">{t("traceTimeline.title")}</TabsTrigger>
				</TabsList>
				<TabsContent value="timeline" className="min-w-0 pt-2">
					<TraceTimeline key={`${org}:${project}:${traceId}:${scope}`} org={org} project={project} traceId={traceId} scope={scope} />
				</TabsContent>
				<TabsContent value="waterfall" className="min-w-0 space-y-3 pt-1">
					<ErrorAlert error={error} />
					{error && <Button variant="outline" disabled={isFetching} onClick={() => void refetch()}>{t("common.retry")}</Button>}
					{isPending && <Skeleton className="h-5 w-full" role="status" aria-label={t("common.loading")} />}
					{data && !error && (
						<>
							<dl className="flex flex-wrap gap-x-5 gap-y-1 text-sm tabular-nums [&_dd]:font-medium [&_dt]:text-muted-foreground">
								<div className="flex gap-2"><dt>{t("traces.projects")}</dt><dd>{format.number(new Set(rows.map((item) => item.project_slug)).size)}</dd></div>
								<div className="flex gap-2"><dt>{t("traces.transactions")}</dt><dd>{format.number(data.transaction_count)}</dd></div>
								<div className="flex gap-2"><dt>{t("traces.totalDuration")}</dt><dd>{format.duration(data.total_duration_ms)}</dd></div>
							</dl>
							<TraceViewer key={`${project}:${traceId}:${scope}`} transactions={waterfall} service={project}
								selected={params.get("span")} onSelect={(span) => apply({ span, item: null, transaction: null }, true)} />
						</>
					)}
					{!error && <DataTable columns={columns} data={rows} isLoading={isPending} emptyMessage={t("traces.empty")} />}
				</TabsContent>
			</Tabs>
		</div>
	);
}
