import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Pie, PieChart } from "recharts";
import { Link } from "react-router";
import { ArrowRightIcon } from "@solar-icons/react/linear/arrow-right";
import { DistributionBars, type DistributionItem } from "@/components/distribution-bars";
import { ErrorAlert } from "@/components/error-alert";
import { StatCard } from "@/components/stat-card";
import { TimeSeriesChart } from "@/components/time-series-chart";
import { dashboardSummaryQuery, type DashboardSummary, type DashboardWidget, type StatsPeriod } from "@/entities/dashboard";
import { metricId, metricPointsQuery, metricSummaryQuery } from "@/entities/metric";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { parseApiDate } from "@/shared/lib/format";
import { Button } from "@/shared/ui/button";
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { ChartContainer } from "@/shared/ui/chart";
import { Skeleton } from "@/shared/ui/skeleton";
import { compileFormula, type FormulaValues } from "./formula";
import { matchingMetrics, widgetDisplay } from "./widget-config";

const STATUS_COLORS: Record<string, string> = {
	accepted: "var(--success)",
	filtered: "var(--chart-3)",
	rate_limited: "var(--warning)",
	dropped: "var(--danger)",
	invalid: "var(--chart-5)",
};

type WidgetProps = { org: string; widget: DashboardWidget; period: StatsPeriod; preview?: boolean };

export function WidgetValue(props: WidgetProps & { includeIngestion?: boolean }) {
	switch (props.widget.type) {
		case "metric": return <MetricWidget {...props} />;
		case "formula": return <FormulaWidget {...props} />;
		default: return <SummaryWidget {...props} />;
	}
}

function NumberWidget({ label, value, hint, href }: { label: string; value: string; hint: string; href?: string }) {
	const { t } = useTranslation();
	const card = <StatCard label={label} value={value} hint={hint} />;
	if (!href) return card;
	return <Link to={href} aria-label={t("dashboards.widget.details", { title: `${label} · ${value} · ${hint}` })}
		className="group relative block h-full rounded-lg outline-offset-2 [&>[data-slot=stat-card]]:h-full [&_[data-slot=stat-card-title]]:pr-5 hover:[&>[data-slot=stat-card]]:border-ring">
		{card}
		<ArrowRightIcon className="absolute top-4 right-3 size-4 text-muted-foreground group-hover:text-foreground" />
	</Link>;
}

function SummaryWidget({ org, widget, period, includeIngestion, preview }: WidgetProps & { includeIngestion?: boolean }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const project = widget.project_slug ?? undefined;
	const display = widgetDisplay(widget);
	const trend = widget.type === "outcomes" && (display === "bars" || display === "line");
	const query = useQuery(dashboardSummaryQuery(org, period, project, includeIngestion || trend));
	const data = query.data;
	const label = widget.title.trim() || t(`dashboards.widget.types.${widget.type}`);
	const total = data?.outcomes.reduce((sum, item) => sum + item.count, 0) ?? 0;
	const hint = t(widget.type === "issues" || widget.type === "issue_status" ? "overview.issueStatusScope" : `periods.${period}`);

	const filters = new URLSearchParams({ period });
	if (project) filters.set("project", project);
	const base = `/o/${org}`;
	const transactionHref = project ? `${base}/p/${encodeURIComponent(project)}/transactions?${filters}` : undefined;
	const context = [project || t("projects.all"), hint].join(" · ");
	if (display === "number") {
		if (query.error) return <ErrorAlert title={label} error={query.error} />;
		if (query.isPending) return <Skeleton className="h-28" />;
		const value = data ? summaryValue(widget.type, data, total, format) : "—";
		let href: string | undefined;
		switch (widget.type) {
			case "issues":
				filters.set("period", "all");
				filters.set("query", "is:unresolved");
				href = `${base}/issues?${filters}`;
				break;
			case "logs": href = `${base}/logs?${filters}`; break;
			case "outcomes": href = `${base}/stats?${filters}`; break;
			case "transactions": case "error_rate": case "p50": case "p95": case "p99":
				href = transactionHref;
		}
		return <NumberWidget label={label} value={value} hint={context} href={preview ? undefined : href} />;
	}

	const series = data?.ingestion;
	const chart = series?.points.map((point) => ({ at: parseApiDate(point.bucket), value: point.count })) ?? [];
	let href: string | undefined = `${base}/stats?${filters}`;
	let items: DistributionItem[] = [];
	if (widget.type === "issue_status") {
		filters.set("period", "all");
		const issuesHref = `${base}/issues?${filters}`;
		href = `${issuesHref}&query=`;
		const issueTotal = data ? data.issues.unresolved + data.issues.resolved + data.issues.ignored : 0;
		const statuses = [
			{ key: "unresolved", color: "var(--warning)" },
			{ key: "resolved", color: "var(--success)" },
			{ key: "ignored", color: "var(--chart-3)" },
		] as const;
		items = statuses.map(({ key, color }) => {
			const value = data?.issues[key] ?? 0;
			return {
				key, color, value, formatted: format.number(value),
				label: t(`issues.status.${key}`),
				detail: format.percent(issueTotal ? value / issueTotal : 0),
				to: preview ? undefined : `${issuesHref}&${new URLSearchParams({ query: `is:${key}` })}`,
			};
		});
	} else if (widget.type === "latency") {
		href = transactionHref;
		const transaction = data?.transactions;
		items = (["p50", "p95", "p99"] as const).flatMap((key) => {
			const value = transaction?.[`${key}_ms`];
			return value == null ? [] : [{ key, label: key, value, formatted: format.duration(value) }];
		});
	} else {
		items = (data?.outcomes ?? []).map(({ outcome, count }) => ({
			key: outcome,
			label: t(`outcomes.${outcome}`, { defaultValue: outcome }),
			value: count,
			formatted: format.number(count),
			detail: format.percent(total ? count / total : 0),
			color: Object.hasOwn(STATUS_COLORS, outcome) ? STATUS_COLORS[outcome] : "var(--chart-1)",
			to: preview ? undefined : `${href}&${new URLSearchParams({ outcome })}`,
		}));
	}
	const hasData = widget.type === "latency" ? items.length > 0 : items.some(({ value }) => value > 0);
	return (
		<ChartWidget title={label} context={context} href={preview ? undefined : href}>
			{query.isPending ? <Skeleton className="h-52" /> : query.error ? <ErrorAlert error={query.error} />
				: !hasData ? <WidgetMessage message={t("dashboards.widget.noData")} />
				: display === "donut" ? <WidgetDonut items={items} label={label} />
				: display === "distribution" ? <DistributionBars maximum={widget.type === "outcomes" ? total : undefined} items={items} />
				: chart.length ? (
					<>
						<p className="mb-1 text-xs text-muted-foreground">
							{t(series?.interval_seconds === 3600 ? "overview.hourBuckets" : "overview.dayBuckets")}
							<span className="ml-2 font-semibold text-foreground tabular-nums">{format.number(total)}</span>
						</p>
						<TimeSeriesChart explore={!preview} data={chart} label={label} variant={display === "line" ? "area" : "bars"} timeZone="UTC" className="h-52" />
					</>
				) : <WidgetMessage message={t("overview.historyUnavailable")} />}
		</ChartWidget>
	);
}

function summaryValue(type: DashboardWidget["type"], data: DashboardSummary, total: number, format: ReturnType<typeof useFormatters>) {
	switch (type) {
		case "issues": return format.number(data.issues.unresolved);
		case "events": return format.number(data.events);
		case "transactions": return format.number(data.transactions.count);
		case "p50": return format.duration(data.transactions.p50_ms);
		case "p95": return format.duration(data.transactions.p95_ms);
		case "p99": return format.duration(data.transactions.p99_ms);
		case "error_rate": return data.transactions.count ? format.percent(data.transactions.error_rate) : "—";
		case "logs": return format.number(data.logs);
		case "outcomes": return format.number(total);
		default: return "—";
	}
}

function MetricWidget({ org, widget, period, preview }: WidgetProps) {
	const { t } = useTranslation();
	const format = useFormatters();
	const project = widget.project_slug ?? "";
	const label = widget.title.trim() || widget.metric_name || t("dashboards.widget.types.metric");
	const display = widgetDisplay(widget);
	const configured = Boolean(project && widget.metric_name);
	const summary = useQuery({ ...metricSummaryQuery(org, project, period), enabled: configured });
	const matches = matchingMetrics(widget, summary.data ?? []);
	const metric = matches.length === 1 ? matches[0] : undefined;
	const identity = metric ? { name: metric.name, type: metric.type, unit: metric.unit } : undefined;
	const series = useQuery({ ...metricPointsQuery(org, project, period, identity), enabled: Boolean(identity && display !== "number") });
	const context = [project, metric?.unit, t(`periods.${period}`)].filter(Boolean).join(" · ");
	const href = !preview && metric ? `/o/${org}/p/${encodeURIComponent(project)}/metrics?${new URLSearchParams({ period, metric: metricId(metric) })}` : undefined;
	const missing = t(!configured ? "dashboards.widget.metricProjectRequired"
		: matches.length > 1 ? "dashboards.widget.metricAmbiguous" : "dashboards.widget.noData");
	if (display === "number") {
		if (summary.error) return <ErrorAlert title={label} error={summary.error} />;
		if (configured && summary.isPending) return <Skeleton className="h-28" />;
		return <NumberWidget href={href} label={label} value={metric ? [format.number(metric.avg), metric.unit].filter(Boolean).join(" ") : "—"} hint={metric ? t("dashboards.widget.average", { context }) : missing} />;
	}

	const points = (series.data ?? []).map((point) => ({ at: parseApiDate(point.timestamp), value: point.value }))
		.filter(({ at }) => Number.isFinite(at)).sort((left, right) => left.at - right.at);
	const pending = configured && (summary.isPending || Boolean(metric && series.isPending));
	return (
		<ChartWidget title={label} context={context} href={href}>
			{pending ? <Skeleton className="h-52" /> : summary.error || series.error ? <ErrorAlert error={summary.error ?? series.error} />
				: points.length ? (
					<>
						<TimeSeriesChart explore={!preview} data={points} label={metric?.unit || widget.metric_name || label} variant={display === "bars" ? "bars" : "area"} className="h-52" />
						<p className="text-xs text-muted-foreground">{t("metrics.pointsLimit")}</p>
					</>
				) : <WidgetMessage message={metric ? t("metrics.noPoints") : missing} />}
		</ChartWidget>
	);
}

function FormulaWidget({ org, widget, period, includeIngestion, preview }: WidgetProps & { includeIngestion?: boolean }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const formula = compileFormula(widget.formula ?? "");
	const label = widget.title.trim() || t("dashboards.widget.types.formula");
	const project = widget.project_slug ?? undefined;
	const display = widgetDisplay(widget);
	const trend = display === "line" || display === "bars";
	const metricRequired = Boolean(formula?.variables.has("metric"));
	const metricConfigured = Boolean(project && widget.metric_name && metricRequired);
	const summary = useQuery({ ...dashboardSummaryQuery(org, period, project, includeIngestion || trend), enabled: Boolean(formula) });
	const metrics = useQuery({ ...metricSummaryQuery(org, project ?? "", period), enabled: metricConfigured });
	const matches = matchingMetrics(widget, metrics.data ?? []);
	const metric = metricRequired && matches.length === 1 ? matches[0].avg : null;
	const error = formula ? summary.error ?? (metricConfigured ? metrics.error : null) : null;
	const pending = Boolean(formula && (summary.isPending || metricConfigured && metrics.isPending));
	const data = summary.data;
	const accepted = data?.outcomes.find((item) => item.outcome === "accepted")?.count ?? 0;
	const total = data?.outcomes.reduce((sum, item) => sum + item.count, 0) ?? 0;
	const values: FormulaValues = data ? {
		events: data.events,
		logs: data.logs,
		transactions: data.transactions.count,
		error_rate: data.transactions.count ? data.transactions.error_rate : null,
		p50: data.transactions.p50_ms,
		p95: data.transactions.p95_ms,
		p99: data.transactions.p99_ms,
		...data.issues,
		accepted,
		ingested: total,
		not_accepted: total - accepted,
		metric,
	} : {};
	const valueText = widget.number_format === "percent" ? format.percent : widget.number_format === "duration" ? format.duration : format.number;
	const issueVariables = ["unresolved", "resolved", "ignored"] as const;
	const onlyIssueCounts = formula && formula.variables.size > 0 && [...formula.variables].every((name) => issueVariables.some((key) => key === name));
	const context = [project || t("projects.all"), t(onlyIssueCounts ? "overview.issueStatusScope" : `periods.${period}`)].filter(Boolean).join(" · ");
	const filters = new URLSearchParams({ period });
	if (project) filters.set("project", project);
	const href = !preview && formula?.canPlot ? `/o/${org}/stats?${filters}` : undefined;
	const source = t("dashboards.ui.source", { name: widget.formula });
	if (display === "number") {
		if (pending) return <Skeleton className="h-28" />;
		if (error) return <ErrorAlert title={label} error={error} />;
		const value = formula?.evaluate(values);
		const unavailable = !formula ? "dashboards.formula.invalid"
			: metricRequired && !metricConfigured ? "dashboards.widget.metricProjectRequired"
			: metricRequired && matches.length > 1 ? "dashboards.widget.metricAmbiguous"
			: "dashboards.formula.noResult";
		return <NumberWidget href={href} label={label} value={value == null ? "—" : valueText(value)} hint={value == null ? t(unavailable) : `${context} · ${source}`} />;
	}

	const series = data?.ingestion;
	const points = series?.points.map((point) => ({
		at: parseApiDate(point.bucket),
		value: formula?.evaluate({ ingested: point.count, accepted: point.accepted, not_accepted: point.count - point.accepted }) ?? null,
	})) ?? [];
	return (
		<ChartWidget title={label} context={`${context} · ${source}`} href={href}>
			{pending ? <Skeleton className="h-52" /> : error ? <ErrorAlert error={error} />
				: points.some(({ value }) => value !== null) ? (
					<>
						<p className="text-xs text-muted-foreground">{t(series?.interval_seconds === 3600 ? "overview.hourBuckets" : "overview.dayBuckets")}</p>
						<TimeSeriesChart explore={!preview} data={points} label={label} variant={display === "bars" ? "bars" : "area"} formatValue={valueText} timeZone="UTC" className="h-52" />
					</>
				) : <WidgetMessage message={t("dashboards.formula.noResult")} />}
		</ChartWidget>
	);
}

function WidgetDonut({ items, label }: { items: DistributionItem[]; label: string }) {
	const format = useFormatters();
	const total = items.reduce((sum, item) => sum + item.value, 0);
	const data = items.filter(({ value }) => value > 0).map((item) => ({ ...item, fill: item.color }));
	return (
		<div className="grid items-center gap-2 @container">
			<div className="grid items-center gap-2 @xl:grid-cols-[minmax(0,0.7fr)_minmax(0,1.3fr)]">
				<div className="relative min-w-0">
					<ChartContainer config={{}} className="aspect-auto h-40 w-full" aria-label={label}>
						<PieChart accessibilityLayer>
							<Pie data={data} dataKey="value" nameKey="label" innerRadius="66%" outerRadius="88%" paddingAngle={2} stroke="none" isAnimationActive={false} />
						</PieChart>
					</ChartContainer>
					{format.number(total).length < 10 && <span className="pointer-events-none absolute inset-0 grid place-items-center text-sm font-semibold tabular-nums">{format.number(total)}</span>}
				</div>
				<DistributionBars items={items} maximum={total} />
			</div>
		</div>
	);
}

function ChartWidget({ title, context, href, children }: { title: string; context: string; href?: string; children: React.ReactNode }) {
	const { t } = useTranslation();
	return (
		<Card className="h-full min-w-0">
			<CardHeader>
				<CardTitle className="wrap-anywhere">{title}</CardTitle>
				<CardDescription className="text-xs wrap-anywhere">{context}</CardDescription>
				{href && <CardAction><Button asChild size="icon-sm" variant="ghost"><Link to={href} aria-label={t("dashboards.widget.details", { title })}><ArrowRightIcon /></Link></Button></CardAction>}
			</CardHeader>
			<CardContent>{children}</CardContent>
		</Card>
	);
}

function WidgetMessage({ message }: { message: string }) {
	return <p className="grid min-h-40 place-items-center text-center text-sm text-muted-foreground">{message}</p>;
}
