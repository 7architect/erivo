import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { ArrowRightIcon } from "@solar-icons/react/linear/arrow-right";
import { DistributionBars } from "@/components/distribution-bars";
import { TimeSeriesChart } from "@/components/time-series-chart";
import type { DashboardSummary } from "@/entities/dashboard";
import { parseApiDate } from "@/shared/lib/format";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Skeleton } from "@/shared/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "@/shared/ui/toggle-group";

const views = ["total", "accepted", "notAccepted"] as const;
type View = (typeof views)[number];

const colors = {
	total: "var(--chart-1)",
	accepted: "var(--success)",
	notAccepted: "var(--warning)",
};

export function IngestionOverview({ data, pending, statsHref, filters }: {
	data?: DashboardSummary;
	pending: boolean;
	statsHref: string;
	filters: URLSearchParams;
}) {
	const { t } = useTranslation();
	const format = useFormatters();
	const [view, setView] = useState<View>("total");
	const outcomes = data?.outcomes ?? [];
	const total = outcomes.reduce((sum, item) => sum + item.count, 0);
	const accepted = outcomes.find(({ outcome }) => outcome === "accepted")?.count ?? 0;
	const totals = { total, accepted, notAccepted: total - accepted };
	const ingestion = data?.ingestion;
	const points = ingestion?.points.map((point) => ({
		at: parseApiDate(point.bucket),
		value: view === "total" ? point.count : view === "accepted" ? point.accepted : point.count - point.accepted,
	})) ?? [];
	const viewLabel = (view: View) => t(`overview.ingestionViews.${view}`);

	return (
		<div className="grid gap-4 xl:grid-cols-[minmax(0,1.8fr)_minmax(0,1fr)]">
			<Card className="min-w-0">
				<CardHeader>
					<div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
						<div className="space-y-1">
							<CardTitle><h2>{t("overview.ingestion")}</h2></CardTitle>
							{ingestion && <p className="text-xs text-muted-foreground">
								{t(ingestion.interval_seconds === 3600 ? "overview.hourBuckets" : "overview.dayBuckets")}
							</p>}
						</div>
						{total > 0 && points.length > 0 && (
							<ToggleGroup className="max-w-full flex-wrap" type="single" value={view} onValueChange={(value) => { if (value) setView(value as View); }} size="sm" aria-label={t("overview.ingestion")}>
								{views.map((value) => <ToggleGroupItem key={value} value={value} className="px-2 text-xs">{viewLabel(value)}</ToggleGroupItem>)}
							</ToggleGroup>
						)}
					</div>
				</CardHeader>
				<CardContent>
					{pending && <Skeleton className="h-[17.5rem] w-full" />}
					{!pending && total > 0 && points.length > 0 ? (
						<>
							<div className="flex items-center gap-2 text-xs text-muted-foreground">
								<span aria-hidden="true" className="size-2 rounded-sm" style={{ backgroundColor: colors[view] }} />
								<span>{viewLabel(view)}</span>
								<strong className="font-medium text-foreground tabular-nums">{format.number(totals[view])}</strong>
							</div>
							<TimeSeriesChart
								data={points}
								label={viewLabel(view)}
								variant="bars"
								className="h-52 sm:h-64"
								timeZone="UTC"
								color={colors[view]}
							/>
						</>
					) : !pending && data && (
						<p className="grid min-h-52 place-items-center text-center text-sm text-muted-foreground sm:min-h-64">
							{t(total > 0 ? "overview.historyUnavailable" : "overview.noIngestion")}
						</p>
					)}
				</CardContent>
			</Card>
			<Card className="min-w-0">
				<CardHeader className="flex flex-wrap items-center justify-between gap-2">
					<CardTitle><h2>{t("overview.outcomes")}</h2></CardTitle>
					<Button asChild variant="ghost" size="xs">
						<Link to={`${statsHref}?${filters}`}>{t("overview.showStats")} <ArrowRightIcon aria-hidden="true" /></Link>
					</Button>
				</CardHeader>
				<CardContent className="space-y-3">
					{pending && <Skeleton className="h-28 w-full" />}
					{data && (total > 0 ? (
						<>
							<div className="border-b pb-3">
								<p className="text-2xl leading-8 font-semibold tracking-tight tabular-nums">{format.percent(accepted / total)}</p>
								<p className="text-xs text-muted-foreground">{t("overview.acceptedShare")}</p>
							</div>
							<div className="-mx-2.5">
								<DistributionBars maximum={total} items={outcomes.map(({ outcome, count }) => {
									const next = new URLSearchParams(filters);
									next.set("outcome", outcome);
									return {
										key: outcome,
										label: t(`outcomes.${outcome}`, { defaultValue: outcome }),
										value: count,
										formatted: format.number(count),
										detail: format.percent(count / total),
										color: outcome === "accepted" ? colors.accepted : colors.notAccepted,
										to: `${statsHref}?${next}`,
									};
								})} />
							</div>
						</>
					) : <p className="text-sm text-muted-foreground">{t("overview.noIngestion")}</p>)}
				</CardContent>
			</Card>
		</div>
	);
}
