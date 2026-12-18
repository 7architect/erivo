import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { ArrowRightIcon } from "@solar-icons/react/linear/arrow-right";
import type { DashboardSummary } from "@/entities/dashboard";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Skeleton } from "@/shared/ui/skeleton";

export function LatencyOverview({ data, pending, href }: {
	data?: DashboardSummary["transactions"];
	pending: boolean;
	href?: string;
}) {
	const { t } = useTranslation();
	const format = useFormatters();
	const percentiles = [
		{ key: "p50", value: data?.p50_ms },
		{ key: "p95", value: data?.p95_ms },
		{ key: "p99", value: data?.p99_ms },
	];
	const maximum = data?.p99_ms ?? 0;

	return (
		<Card className="min-w-0 self-start">
			<CardHeader className="flex flex-wrap items-center justify-between gap-2">
				<CardTitle><h2>{t("overview.performance")}</h2></CardTitle>
				{href && (
					<Button asChild variant="ghost" size="xs">
						<Link to={href}>{t("transactions.title")} <ArrowRightIcon aria-hidden="true" /></Link>
					</Button>
				)}
			</CardHeader>
			<CardContent className="space-y-4">
				{data && data.count > 0 && (
					<div className="border-b pb-3">
						<p className="text-xs text-muted-foreground">{t("transactions.summary.errorRate")}</p>
						<p className="text-2xl font-semibold tabular-nums">{format.percent(data.error_rate)}</p>
					</div>
				)}
				{pending && <Skeleton className="h-28 w-full" />}
				{data && (percentiles.some(({ value }) => value != null) ? (
					<dl aria-label={t("overview.latency")} className="space-y-3">
						{percentiles.map(({ key, value }) => (
							<div key={key} className="grid grid-cols-[2rem_minmax(0,1fr)] items-center gap-3">
								<dt className="font-mono text-xs font-medium text-muted-foreground">{t(`overview.percentiles.${key}`)}</dt>
								<dd className="flex items-center gap-3">
									<span aria-hidden="true" className="h-1.5 flex-1 overflow-hidden rounded-sm bg-muted">
										<span className="block h-full rounded-sm bg-chart-1" style={{ width: `${maximum > 0 ? (value ?? 0) / maximum * 100 : 0}%` }} />
									</span>
									<span className="min-w-16 text-right text-sm font-medium tabular-nums">{format.duration(value)}</span>
								</dd>
							</div>
						))}
					</dl>
				) : <p className="text-sm text-muted-foreground">{t("overview.noLatency")}</p>)}
			</CardContent>
		</Card>
	);
}
