import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { CheckInTable } from "@/blocks/check-in-table";
import { ErrorAlert } from "@/components/error-alert";
import { StatCard } from "@/components/stat-card";
import { StatusBadge } from "@/components/status-badge";
import { monitorChecksQuery, monitorKeys, type UptimeMonitor } from "@/entities/monitor";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Button } from "@/shared/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/shared/ui/collapsible";
import { Empty, EmptyDescription } from "@/shared/ui/empty";
import { Skeleton } from "@/shared/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "@/shared/ui/toggle-group";

const periods = ["24h", "7d", "30d"] as const;

export function UptimeHistory({ monitor, org, project }: { monitor: UptimeMonitor; org: string; project: string }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const [period, setPeriod] = useState<typeof periods[number]>("24h");
	const [showArchive, setShowArchive] = useState(false);
	const archive = useQuery({ ...monitorChecksQuery(org, monitor.slug, project, "uptime"), enabled: showArchive });
	const history = useQuery({
		queryKey: [...monitorKeys.uptime(org, project), monitor.id, period],
		queryFn: () => unwrap(apiClient.GET("/api/0/projects/{org}/{project}/uptime-monitors/{monitor_id}/checks/", {
			params: { path: { org, project, monitor_id: monitor.id }, query: { period, limit: 100 } },
		})),
		refetchInterval: 60_000,
	});
	const { data } = history;
	return (
		<div className="space-y-4 px-4 pb-6">
			<div className="flex flex-wrap items-center justify-between gap-2">
				<ToggleGroup type="single" variant="outline" value={period} aria-label={t("common.period")} onValueChange={(value) => {
					const next = periods.find((item) => item === value);
					if (next) setPeriod(next);
				}}>
					{periods.map((key) => <ToggleGroupItem key={key} value={key}>{t(`pulse.${key}`)}</ToggleGroupItem>)}
				</ToggleGroup>
				<Button size="sm" variant="outline" disabled={history.isFetching} onClick={() => void history.refetch()}>{t(history.error ? "common.retry" : "common.refresh")}</Button>
			</div>
			<ErrorAlert error={history.error} />
			{history.isPending && <Skeleton className="h-40" />}
			{data && (data.total_checks === 0 ? <Empty className="border"><EmptyDescription>{t("pulse.empty")}</EmptyDescription></Empty> : <>
				<div className="grid grid-cols-2 gap-3">
					<StatCard label={t("pulse.availability")} value={data.availability_percent == null ? "—" : format.percent(data.availability_percent / 100)} hint={data.availability_percent == null ? t("pulse.unavailable") : undefined} />
					<StatCard label={t("pulse.latency")} value={format.duration(data.average_latency_ms)} />
				</div>
				<dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
					{[
						{ key: "total", value: data.total_checks }, { key: "success", value: data.successful_checks },
						{ key: "failed", value: data.failed_checks }, { key: "unknown", value: data.unknown_checks },
					].map(({ key, value }) => <div key={key}>
						<dt className="text-xs text-muted-foreground">{t(`pulse.${key}`)}</dt>
						<dd className="font-medium tabular-nums">{format.number(value)}</dd>
					</div>)}
				</dl>
				<p className="text-xs leading-relaxed text-muted-foreground">{t("pulse.explain")}</p>
				<h2 className="font-medium">{t("pulse.recent", { shown: data.checks.length, total: format.number(data.total_checks) })}</h2>
				<ol className="divide-y">
					{data.checks.map((check) => <li key={check.id} className="space-y-1 py-3">
						<div className="flex flex-wrap items-center justify-between gap-2">
							<StatusBadge tone={check.status === "ok" ? "success" : check.status === "error" ? "danger" : "neutral"}>
								{t(check.status === "unknown" ? "pulse.unknown" : `monitors.status.${check.status}`)}
							</StatusBadge>
							<time className="text-xs tabular-nums" dateTime={check.timestamp}>{format.dateTime(check.timestamp)}</time>
						</div>
						{check.reason && <p>{t(`pulse.${check.reason}`)}</p>}
						<div className="flex flex-wrap gap-x-4 text-xs text-muted-foreground tabular-nums">
							{check.http_status != null && <span>{t("pulse.http", { code: check.http_status })}</span>}
							{check.duration_ms != null && <span>{format.duration(check.duration_ms)}</span>}
							<span>{t("pulse.attempts", { count: check.attempts })}</span>
						</div>
					</li>)}
				</ol>
			</>)}
			<Collapsible open={showArchive} onOpenChange={setShowArchive}>
				<CollapsibleTrigger asChild><Button variant="outline">{t("pulse.archive")}</Button></CollapsibleTrigger>
				<CollapsibleContent className="space-y-3 pt-3">
					<p className="text-xs text-muted-foreground">{t("pulse.archiveHint", { slug: monitor.slug })}</p>
					<CheckInTable data={archive.data ?? []} pending={archive.isPending} error={archive.error} onRetry={() => void archive.refetch()} />
				</CollapsibleContent>
			</Collapsible>
		</div>
	);
}
