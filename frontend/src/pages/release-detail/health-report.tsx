import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { CartesianGrid, Line, LineChart, XAxis, YAxis } from "recharts";
import type { components } from "@/shared/api/schema";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Button } from "@/shared/ui/button";
import { ChartContainer, ChartTooltip, ChartTooltipContent } from "@/shared/ui/chart";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/shared/ui/dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/shared/ui/table";

type Report = components["schemas"]["ReleaseHealthReport"];
type Version = Report["current"];

export function HealthReport({ org, report }: { org: string; report: Report }) {
	const { t, i18n } = useTranslation();
	const format = useFormatters();
	const { current, comparison, delta } = report;
	const versions = comparison ? [current, comparison] : [current];
	const hasSessions = versions.some(({ totals }) => totals.sessions > 0);
	const hasAggregates = versions.some(({ totals }) => totals.aggregateSessions > 0);
	const percent = new Intl.NumberFormat(i18n.language, { style: "percent", maximumFractionDigits: 2 });
	function change(value: number) {
		const magnitude = Math.abs(value);
		if (magnitude > 0 && magnitude < 0.01) {
			return value.toLocaleString(i18n.language, { signDisplay: "always", maximumSignificantDigits: 2 });
		}
		const boundary = magnitude > 99.99 && magnitude < 100;
		const prefix = boundary ? (value > 0 ? ">" : "<") : "";
		const points = boundary ? Math.sign(value) * 99.99 : value;
		return prefix + points.toLocaleString(i18n.language, { signDisplay: "exceptZero", maximumFractionDigits: 2 });
	}

	function rate(value: number | null) {
		if (value === null) return "—";
		if (value > 0 && value < 0.01) return `<${percent.format(0.0001)}`;
		if (value > 99.99 && value < 100) return `>${percent.format(0.9999)}`;
		return percent.format(value / 100);
	}

	function stability(item: Version, metric: "crashFreeSessions" | "crashFreeUsers") {
		const missed = item.violations.find((violation) => violation.metric === metric);
		const diff = item === current ? delta?.[metric] : null;
		return (
			<>
				<strong className="text-base sm:text-lg">{rate(item.totals[metric])}</strong>
				{diff != null && (
					<div className={diff < 0 ? "text-xs text-destructive" : "text-xs text-muted-foreground"}>
						{t("releases.health.change", { value: change(diff) })}
					</div>
				)}
				{missed && <div className="text-xs text-destructive">{t("releases.health.missed")} · {rate(missed.threshold)}</div>}
			</>
		);
	}

	function issues(item: Version, key: "newIssues" | "fixedIssues") {
		const { count, issueIds } = item[key];
		if (!issueIds.length) return format.number(count);
		const title = `${t(`releases.health.${key}`)} · ${item.version}`;
		return (
			<Dialog>
				<DialogTrigger asChild>
					<Button variant="link" className="h-auto p-0 underline" aria-label={`${title}: ${count}`}>{format.number(count)}</Button>
				</DialogTrigger>
				<DialogContent>
					<DialogHeader>
						<DialogTitle className="wrap-anywhere">{title}</DialogTitle>
						<DialogDescription>{t("releases.health.recent")}</DialogDescription>
					</DialogHeader>
					<div className="flex max-h-[50dvh] flex-wrap gap-2 overflow-auto">
						{issueIds.map((id) => <Button key={id} asChild variant="outline"><Link to={`/o/${org}/issues/${id}`}>#{id}</Link></Button>)}
					</div>
				</DialogContent>
			</Dialog>
		);
	}

	function row(label: string, render: (item: Version) => ReactNode) {
		return (
			<TableRow>
				<TableHead scope="row" className="wrap-anywhere whitespace-normal">{label}</TableHead>
				{versions.map((item) => <TableCell key={item.version} className="text-right wrap-anywhere whitespace-normal">{render(item)}</TableCell>)}
			</TableRow>
		);
	}

	return (
		<div className="space-y-3" aria-live="polite">
			<p className="text-xs text-muted-foreground">{format.dateTime(report.start)} – {format.dateTime(report.end)}</p>
			{!hasSessions && !hasAggregates && <p className="text-sm">{t("releases.health.noData")}</p>}
			<Table className="table-fixed tabular-nums max-sm:text-xs max-sm:[&_tr>*]:px-1">
				<TableHeader>
					<TableRow>
						<TableHead className="w-2/5 whitespace-normal">{t("releases.health.metric")}</TableHead>
						{versions.map((item, index) => (
							<TableHead key={item.version} className="py-2 text-right font-mono wrap-anywhere whitespace-normal">
								{hasSessions && <span className={index ? "mr-1 inline-block w-4 border-t-2 border-dashed border-chart-3 align-middle" : "mr-1 inline-block w-4 border-t-2 border-chart-1 align-middle"} />}
								{item.version}
							</TableHead>
						))}
					</TableRow>
				</TableHeader>
				<TableBody>
					{hasSessions && (
						<>
							{row(t("releases.health.sessions"), (item) => stability(item, "crashFreeSessions"))}
							{row(t("releases.health.users"), (item) => stability(item, "crashFreeUsers"))}
							{row(t("releases.health.sessionTotal"), (item) => format.number(item.totals.sessions))}
							{row(t("releases.health.userTotal"), (item) => format.number(item.totals.users))}
							{row(t("releases.health.shareSessions"), (item) => rate(item.adoption.sessions))}
							{row(t("releases.health.shareUsers"), (item) => rate(item.adoption.users))}
							{row(t("releases.health.errors"), (item) => format.number(item.totals.errors))}
						</>
					)}
					{hasAggregates && row(t("releases.health.aggregates"), (item) => format.number(item.totals.aggregateSessions))}
					{hasAggregates && row(t("releases.health.crashed"), (item) => format.number(item.totals.aggregateCrashed))}
					{row(t("releases.health.newIssues"), (item) => issues(item, "newIssues"))}
					{row(t("releases.health.fixedIssues"), (item) => issues(item, "fixedIssues"))}
				</TableBody>
			</Table>
			<div className="space-y-1 text-xs text-muted-foreground">
				{comparison && <p>{t("releases.health.delta")}</p>}
				{hasSessions && versions.some((item) => item.totals.sessions && !item.totals.users) && <p>{t("releases.health.noUsers")}</p>}
				<p>{t("releases.health.notes")}</p>
				<p>{t("releases.health.fixesNote")}</p>
			</div>
			{hasSessions && <Trend report={report} rate={rate} />}
			{report.groupBy && hasSessions && (
				<section className="space-y-3 border-t pt-4">
					<p className="text-xs text-muted-foreground">{t("releases.health.topGroups")}</p>
					{versions.map((item) => item.groups?.length ? (
						<div key={item.version} className="max-h-80 overflow-y-auto">
							<h3 className="font-mono text-sm wrap-anywhere">{item.version}</h3>
							<Table className="table-fixed tabular-nums max-sm:text-xs max-sm:[&_tr>*]:px-1">
								<TableHeader>
									<TableRow>
										<TableHead className="whitespace-normal">{t(`releases.health.${report.groupBy}`)}</TableHead>
										<TableHead className="text-right whitespace-normal">{t("releases.health.sessions")}</TableHead>
										<TableHead className="text-right whitespace-normal">{t("releases.health.users")}</TableHead>
									</TableRow>
								</TableHeader>
								<TableBody>
									{item.groups.map((group) => (
										<TableRow key={JSON.stringify(group.value)}>
											<TableHead scope="row" className="wrap-anywhere whitespace-normal">{group.value || t("releases.health.unknown")}</TableHead>
											<TableCell className="text-right whitespace-normal">{rate(group.crashFreeSessions)} <span className="text-muted-foreground">({format.number(group.sessions)})</span></TableCell>
											<TableCell className="text-right whitespace-normal">{rate(group.crashFreeUsers)} <span className="text-muted-foreground">({format.number(group.users)})</span></TableCell>
										</TableRow>
									))}
								</TableBody>
							</Table>
						</div>
					) : null)}
				</section>
			)}
		</div>
	);
}

function Trend({ report, rate }: { report: Report; rate: (value: number | null) => string }) {
	const { t, i18n } = useTranslation();
	const { current, comparison } = report;
	const date = new Intl.DateTimeFormat(i18n.language, {
		timeZone: "UTC", month: "short", day: "numeric",
		...(report.interval === "hour" ? { hour: "numeric", minute: "numeric" } : {}),
	});
	const points = current.series.map((point, index) => ({
		at: date.format(new Date(point.bucketStart)),
		current: point.crashFreeSessions,
		comparison: comparison?.series[index]?.crashFreeSessions ?? null,
	}));
	return (
		<figure className="space-y-3 pt-2">
			<figcaption className="text-sm font-medium">{t("releases.health.trend")}</figcaption>
			<ChartContainer className="h-48 w-full aspect-auto" config={{ current: { label: current.version }, comparison: { label: comparison?.version } }}>
				<LineChart data={points} margin={{ right: 8, top: 8 }}>
					<CartesianGrid vertical={false} />
					<XAxis dataKey="at" tickLine={false} axisLine={false} minTickGap={24} />
					<YAxis domain={[0, 100]} tickFormatter={rate} tickLine={false} axisLine={false} width={48} />
					<ChartTooltip content={<ChartTooltipContent className="max-w-[65vw] wrap-anywhere" formatter={(value, name) => (
						<span>{name === "current" ? current.version : comparison?.version}: {rate(Number(value))}</span>
					)} />} />
					<Line dataKey="current" stroke="var(--chart-1)" strokeWidth={2} dot={{ r: 2 }} isAnimationActive={false} />
					{comparison && <Line dataKey="comparison" stroke="var(--chart-3)" strokeDasharray="4 3" strokeWidth={2} dot={{ r: 2 }} isAnimationActive={false} />}
				</LineChart>
			</ChartContainer>
		</figure>
	);
}
