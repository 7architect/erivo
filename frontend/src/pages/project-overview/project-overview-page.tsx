import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { ArrowRightIcon } from "@solar-icons/react/linear/arrow-right";
import { ConnectSdk } from "@/blocks/connect-sdk";
import { DistributionBars } from "@/components/distribution-bars";
import { ErrorAlert } from "@/components/error-alert";
import { DetailList } from "@/components/overtrue/detail-list";
import { PageHeader } from "@/components/page-header";
import { PeriodSelect } from "@/components/period-select";
import { RelativeTime } from "@/components/relative-time";
import { StatusBadge } from "@/components/status-badge";
import { dashboardSummaryQuery, statsPeriods, type StatsPeriod } from "@/entities/dashboard";
import { issuesQuery } from "@/entities/issue";
import { projectQuery } from "@/entities/project";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "@/shared/ui/empty";
import { Skeleton } from "@/shared/ui/skeleton";

export function ProjectOverviewPage() {
	const { org = "", project = "" } = useParams();
	const { t } = useTranslation();
	const format = useFormatters();
	const { params, apply } = useUrlFilters();
	const requested = params.get("period") as StatsPeriod | null;
	const period = requested && statsPeriods.includes(requested) ? requested : "24h";
	const base = `/o/${org}`;
	const filters = new URLSearchParams({ project, period });
	const transactionsHref = `${base}/p/${project}/transactions?period=${period}`;
	const [connecting, setConnecting] = useState(false);
	const details = useQuery(projectQuery(org, project));
	const summary = useQuery(dashboardSummaryQuery(org, period, project));
	const { data } = summary;
	const transactions = data?.transactions;
	const total = data?.outcomes.reduce((sum, item) => sum + item.count, 0);
	const quiet = data && !total && !data.events && !data.logs && !data.transactions.count;
	const metrics = [
		{ label: t("overview.unresolved"), value: data?.issues.unresolved, href: `${base}/issues?project=${project}&period=all`, scope: t("overview.issueStatusScope") },
		{ label: t("overview.savedEvents"), value: data?.events, href: `${base}/issues?${filters}&query=&sort=freq` },
		{ label: t("overview.transactions"), value: transactions?.count, href: transactionsHref },
		{ label: t("overview.logs"), value: data?.logs, href: `${base}/logs?${filters}` },
	];

	return (
		<div className="space-y-4">
			{connecting && <ConnectSdk org={org} project={project} initialPlatform={details.data?.platform} onClose={() => setConnecting(false)} />}
			<PageHeader
				title={details.data?.name ?? project}
				className="[&>[data-slot=page-header-actions]]:max-w-full [&>[data-slot=page-header-heading]]:min-w-40"
				description={<span className="wrap-anywhere">{[project, details.data?.platform, details.data?.is_active === false ? t("projects.inactive") : null].filter(Boolean).join(" · ")}</span>}
				actions={<>
					{!quiet && <Button variant="outline" onClick={() => setConnecting(true)}>{t("guide.connect")}</Button>}
					<PeriodSelect value={period} options={statsPeriods} onValueChange={(period) => apply({ period })} />
				</>}
			/>
			<ErrorAlert error={details.error} />
			{summary.error && <div className="space-y-2">
				<ErrorAlert error={summary.error} />
				<Button variant="outline" onClick={() => void summary.refetch()} disabled={summary.isFetching}>{t("common.retry")}</Button>
			</div>}
			{quiet && (
				<Empty className="border">
					<EmptyHeader>
						<EmptyTitle>{t("overview.quietTitle")}</EmptyTitle>
						<EmptyDescription>{t("overview.quietHint")}</EmptyDescription>
					</EmptyHeader>
					<div className="flex flex-wrap justify-center gap-2">
						<Button onClick={() => setConnecting(true)}>{t("guide.connect")}</Button>
						<Button asChild variant="outline"><Link to={`${base}/stats?${filters}`}>{t("overview.showStats")}</Link></Button>
					</div>
				</Empty>
			)}
			<Card className="py-0">
				<nav aria-label={t("overview.title")} className="grid grid-cols-2 gap-px bg-border lg:grid-cols-4">
					{metrics.map(({ label, value, href, scope }) => (
						<Link key={label} to={href} className="min-w-0 space-y-1 bg-card p-3 hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset sm:px-4">
							<div className="flex min-h-5 items-center justify-between gap-2 text-xs font-medium text-muted-foreground">
								{label}<ArrowRightIcon className="size-3.5 shrink-0" aria-hidden="true" />
							</div>
							{summary.isPending ? <Skeleton className="h-8 w-20 max-w-full" /> : <p className="text-[1.65rem] leading-8 font-semibold tracking-tight wrap-anywhere tabular-nums">{value == null ? "—" : format.number(value)}</p>}
							<p className="text-xs text-muted-foreground">{scope ?? t(`periods.${period}`)}</p>
						</Link>
					))}
				</nav>
			</Card>
			<div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.8fr)_minmax(0,1fr)]">
				<div className="min-w-0 space-y-4">
					<ProjectIssues org={org} project={project} period={period} />
					{data && !quiet && (
						<Card>
							<CardHeader className="flex flex-wrap items-center justify-between gap-2">
								<CardTitle><h2>{t("overview.outcomes")}</h2></CardTitle>
								<Button asChild variant="ghost" size="sm"><Link to={`${base}/stats?${filters}`}>{t("overview.showStats")} <ArrowRightIcon aria-hidden="true" /></Link></Button>
							</CardHeader>
							<CardContent>
								{total ? <DistributionBars maximum={total} items={data.outcomes.map(({ outcome, count }) => ({
									key: outcome,
									label: t(`outcomes.${outcome}`, { defaultValue: outcome }),
									value: count,
									formatted: format.number(count),
									detail: format.percent(count / total),
									color: outcome === "accepted" ? "var(--success)" : "var(--warning)",
									to: `${base}/stats?${filters}&outcome=${encodeURIComponent(outcome)}`,
								}))} /> : <p className="text-muted-foreground">{t("overview.noIngestion")}</p>}
							</CardContent>
						</Card>
					)}
				</div>
				<div className="min-w-0 space-y-4">
					{transactions && !quiet && <Card>
						<CardHeader className="flex flex-wrap items-center justify-between gap-2">
							<CardTitle><h2>{t("overview.performance")}</h2></CardTitle>
							<Button asChild variant="ghost" size="sm"><Link to={transactionsHref}>{t("transactions.title")} <ArrowRightIcon aria-hidden="true" /></Link></Button>
						</CardHeader>
						<CardContent>
							{transactions.count ? <DetailList items={[
								{ id: "errors", label: t("transactions.summary.errorRate"), value: format.percent(transactions.error_rate) },
								{ id: "p50", label: t("overview.percentiles.p50"), value: format.duration(transactions.p50_ms) },
								{ id: "p95", label: t("overview.percentiles.p95"), value: format.duration(transactions.p95_ms) },
								{ id: "p99", label: t("overview.percentiles.p99"), value: format.duration(transactions.p99_ms) },
							]} /> : <p className="text-muted-foreground">{t("overview.noLatency")}</p>}
						</CardContent>
					</Card>}
					<Card>
						<CardHeader><CardTitle><h2>{t("projects.overview.details")}</h2></CardTitle></CardHeader>
						<CardContent>
							<DetailList items={[
								{ id: "platform", label: t("projects.columns.platform"), value: details.data?.platform ?? "—" },
								{ id: "retention", label: t("projects.overview.retention"), value: details.data?.retention_days ?? t("projects.overview.defaultRetention") },
								{ id: "created", label: t("projects.columns.created"), value: details.data ? format.dateTime(details.data.created_at) : "—" },
								{ id: "issues", label: t("projects.overview.issueCounter"), value: details.data ? format.number(details.data.issue_counter) : "—" },
							]} />
						</CardContent>
					</Card>
				</div>
			</div>
		</div>
	);
}

function ProjectIssues({ org, project, period }: { org: string; project: string; period: StatsPeriod }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const [fatal, setFatal] = useState(false);
	const query = fatal ? "is:unresolved level:fatal" : "is:unresolved";
	const issues = useQuery({
		...issuesQuery(org, { query, projects: [project], statsPeriod: period, sort: "freq", limit: 5 }),
		refetchInterval: 30_000,
	});
	const filters = new URLSearchParams({ project, period, query, sort: "freq" });
	const href = `/o/${org}/issues`;

	return (
		<Card aria-busy={issues.isPending}>
			<CardHeader className="gap-2">
				<div className="flex flex-wrap items-center justify-between gap-2">
					<CardTitle><h2>{t("overview.unresolved")} · {t(`periods.${period}`)}</h2></CardTitle>
					<Button asChild variant="ghost" size="sm"><Link to={`${href}?${filters}`}>{t("overview.showIssues")} <ArrowRightIcon aria-hidden="true" /></Link></Button>
				</div>
				<Button variant={fatal ? "secondary" : "outline"} className="w-fit" size="sm" aria-pressed={fatal} onClick={() => setFatal(!fatal)}>{t("overview.fatalOnly")}</Button>
				<p className="text-xs text-muted-foreground">{t("overview.projectQueueScope")}</p>
			</CardHeader>
			<CardContent>
				{issues.isPending && <Skeleton className="h-28" />}
				{issues.error && <div className="space-y-2">
					<ErrorAlert error={issues.error} />
					<Button variant="outline" size="sm" onClick={() => void issues.refetch()} disabled={issues.isFetching}>{t("common.retry")}</Button>
				</div>}
				{issues.data && (issues.data.items.length ? (
					<ul className="-mx-4 -mb-4 divide-y border-t">
						{issues.data.items.map((issue) => (
							<li key={issue.id}>
								<Link to={`${href}/${issue.id}`} className="block space-y-1 px-4 py-3 hover:bg-muted/40 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring">
									<p className="line-clamp-2 font-medium wrap-anywhere" title={issue.title}>{issue.title}</p>
									<div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground tabular-nums">
										<StatusBadge tone={issue.level === "error" || issue.level === "fatal" ? "danger" : "neutral"}>{issue.level}</StatusBadge>
										<span className="truncate font-mono">{issue.shortId}</span>
										<span>{t("issues.columns.events")}: <strong className="text-foreground">{format.number(Number(issue.count))}</strong></span>
										<span>{t("issues.columns.users")}: {format.number(issue.userCount)}</span>
										<span className="ms-auto"><RelativeTime value={issue.lastSeen} /></span>
									</div>
								</Link>
							</li>
						))}
					</ul>
				) : <p role="status" className="text-muted-foreground">{t(fatal ? "overview.noFatal" : "overview.noRecentIssues")}</p>)}
			</CardContent>
		</Card>
	);
}
