import { useState } from "react";
import { ArrowDownIcon } from "@solar-icons/react/linear/arrow-down";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router";
import { ErrorAlert } from "@/components/error-alert";
import { RelativeTime } from "@/components/relative-time";
import { StatusBadge } from "@/components/status-badge";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/shared/ui/collapsible";
import { Skeleton } from "@/shared/ui/skeleton";
import { Spinner } from "@/shared/ui/spinner";

type Project = { org: string; project: string };

const regressionsKey = ({ org, project }: Project) => ["performance-regressions", org, project] as const;

function getRegressions({ org, project }: Project, signal: AbortSignal) {
	return unwrap(apiClient.GET("/api/0/projects/{org}/{project}/performance/regressions/", {
		params: { path: { org, project } }, signal,
	}));
}

type Regression = Awaited<ReturnType<typeof getRegressions>>[number];

export function PerformanceIssues(props: Project) {
	const { t } = useTranslation();
	const format = useFormatters();
	const [expanded, setExpanded] = useState(false);
	const query = useQuery({
		queryKey: regressionsKey(props),
		queryFn: ({ signal }) => getRegressions(props, signal),
	});
	const rows = query.data ?? [];

	return (
		<Card>
			<CardHeader>
				<div className="flex flex-wrap items-center justify-between gap-2">
					<CardTitle>{t("perf.title")}</CardTitle>
					<Button size="sm" variant="ghost" disabled={query.isFetching} onClick={() => void query.refetch()}>
						{query.isFetching && <Spinner aria-label={t("common.loading")} />}
						{t(query.isError ? "common.retry" : "common.refresh")}
					</Button>
				</div>
				<CardDescription>{t("perf.scope")}</CardDescription>
			</CardHeader>
			<CardContent className="space-y-2">
				<ErrorAlert error={query.error} />
				{query.isPending && <Skeleton className="h-16" />}
				{query.isSuccess && !rows.length && <p className="text-sm text-muted-foreground">{t("perf.empty")}</p>}
				<div className="divide-y">
					{(expanded ? rows : rows.slice(0, 3)).map((row) => (
						<RegressionRow key={row.id} {...props} row={row} />
					))}
				</div>
				{rows.length > 3 && (
					<Button variant="outline" size="sm" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
						{expanded ? t("perf.less") : t("perf.all", { total: format.number(rows.length) })}
					</Button>
				)}
			</CardContent>
		</Card>
	);
}

function RegressionRow({ org, project, row }: Project & { row: Regression }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const [params] = useSearchParams();
	const filter = new URLSearchParams(params);
	filter.delete("cursor");
	filter.set("name", row.transaction);
	const client = useQueryClient();
	const queryKey = regressionsKey({ org, project });
	const confirm = useMutation({
		mutationFn: () => unwrap(apiClient.PUT("/api/0/projects/{org}/{project}/performance/regressions/{regression_id}/confirm/", {
			params: { path: { org, project, regression_id: row.id } },
		})),
		onSuccess: (updated) => {
			client.setQueryData<Regression[]>(queryKey, (rows) => rows?.map((item) => item.id === updated.id ? updated : item));
		},
		onSettled: () => client.invalidateQueries({ queryKey }),
	});
	const change = row.baselineP95Ms > 0 ? (row.currentP95Ms - row.baselineP95Ms) / row.baselineP95Ms : null;
	const windows = [
		{ label: t("perf.baseline"), start: row.baselineStart, end: row.windowStart, count: row.baselineCount, p95: row.baselineP95Ms },
		{ label: t("perf.current"), start: row.windowStart, end: row.windowEnd, count: row.currentCount, p95: row.currentP95Ms },
	];
	const filterLabel = t("perf.filter", { name: row.transaction });

	return (
		<Collapsible className="space-y-3 py-3 first:pt-0 last:pb-0">
			<div className="flex flex-wrap items-center gap-x-6 gap-y-2">
				<div className="min-w-0 flex-auto basis-56 space-y-1">
					<Link className="font-medium underline-offset-4 hover:underline [overflow-wrap:anywhere]" aria-label={filterLabel} title={filterLabel} to={`?${filter}#transaction-results`}>
						{row.transaction}
					</Link>
					<div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
						<span aria-live="polite">
							<StatusBadge tone={row.status === "recovered" ? "success" : row.status === "confirmed" ? "danger" : "warning"}>
								{t(`perf.${row.status}`)}
							</StatusBadge>
						</span>
						{row.environment && <span className="[overflow-wrap:anywhere]">{row.environment}</span>}
						<RelativeTime value={row.windowEnd} />
					</div>
				</div>
				<div className="space-y-1">
					<div className="flex flex-wrap items-baseline gap-2 tabular-nums">
						<span className="text-muted-foreground">p95 {format.duration(row.baselineP95Ms)} →</span>
						<strong>{format.duration(row.currentP95Ms)}</strong>
						{change != null && <span className="text-xs">{change > 0 && "+"}{format.percent(change)}</span>}
					</div>
					<CollapsibleTrigger asChild>
						<Button variant="ghost" size="xs" className="group -ml-1.5 text-muted-foreground">
							{t("perf.compare")} <ArrowDownIcon className="group-aria-expanded:rotate-180" />
						</Button>
					</CollapsibleTrigger>
				</div>
				<div className="flex flex-wrap items-center gap-2">
					{row.issueId == null ? (
						<span className="text-xs text-muted-foreground">{t("perf.unavailable")}</span>
					) : (
						<Button variant="outline" size="sm" asChild>
							<Link to={`/o/${org}/issues/${row.issueId}`}>{t("perf.issue", { id: row.issueId })}</Link>
						</Button>
					)}
					{row.status === "detected" && (
						<Button size="sm" disabled={confirm.isPending} onClick={() => confirm.mutate()}>
							{confirm.isPending && <Spinner aria-hidden />}
							{t(confirm.isPending ? "perf.confirming" : "perf.confirm")}
						</Button>
					)}
				</div>
			</div>
			{row.status === "detected" && <ErrorAlert title={t("perf.confirmError")} error={confirm.error} />}
			<CollapsibleContent className="grid gap-3 rounded-md bg-muted/50 p-3 text-xs text-muted-foreground md:grid-cols-2">
				{windows.map((period) => (
					<div key={period.start} className="space-y-1">
						<p className="font-medium text-foreground">{period.label} · p95 {format.duration(period.p95)}</p>
						<p>{format.dateTime(period.start)} – {format.dateTime(period.end)}</p>
						<p>{t("perf.samples", { total: format.number(period.count) })}</p>
					</div>
				))}
				{row.confirmedAt && <p>{t("perf.confirmedAt", { time: format.dateTime(row.confirmedAt) })}</p>}
				{row.recoveredAt && <p>{t("perf.recoveredAt", { time: format.dateTime(row.recoveredAt) })}</p>}
			</CollapsibleContent>
		</Collapsible>
	);
}
