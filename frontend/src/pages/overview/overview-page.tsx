import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { ArrowRightIcon } from "@solar-icons/react/linear/arrow-right";
import { BugIcon } from "@solar-icons/react/linear/bug";
import { PulseIcon } from "@solar-icons/react/linear/pulse";
import { GraphUpIcon } from "@solar-icons/react/linear/graph-up";
import { DocumentTextIcon } from "@solar-icons/react/linear/document-text";
import { ProjectSelect } from "@/blocks/project-select";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { PeriodSelect } from "@/components/period-select";
import { dashboardSummaryQuery, statsPeriods, type StatsPeriod } from "@/entities/dashboard";
import { projectsQuery } from "@/entities/project";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { Button } from "@/shared/ui/button";
import { Card } from "@/shared/ui/card";
import { Empty, EmptyHeader, EmptyTitle, EmptyDescription } from "@/shared/ui/empty";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from "@/shared/ui/dropdown-menu";
import { Skeleton } from "@/shared/ui/skeleton";
import { IngestionOverview } from "./ingestion-overview";
import { LatencyOverview } from "./latency-overview";
import { RecentIssues } from "./recent-issues";

export function OverviewPage() {
	const { org = "" } = useParams();
	const { t } = useTranslation();
	const format = useFormatters();
	const { params, apply } = useUrlFilters();
	const requested = params.get("period") as StatsPeriod | null;
	const period = requested && statsPeriods.includes(requested) ? requested : "24h";
	const project = params.get("project") || undefined;
	const projects = useQuery(projectsQuery(org));
	const empty = projects.data?.length === 0;
	const summary = useQuery({ ...dashboardSummaryQuery(org, period, project, true), enabled: !empty });
	const { data, isPending, error } = summary;
	const base = `/o/${org}`;
	const filters = new URLSearchParams({ period });
	if (project) filters.set("project", project);
	const allIssues = new URLSearchParams(filters);
	allIssues.set("period", "all");
	const singleProject = project ?? (projects.data?.length === 1 ? projects.data[0].slug : undefined);
	const performanceHref = singleProject ? `${base}/p/${singleProject}/transactions?period=${period}` : undefined;
	const quiet = data && !data.events && !data.logs && !data.transactions.count && !data.outcomes.length;
	const periodLabel = t(`periods.${period}`);
	const metrics = [
		{
			label: t("overview.unresolved"),
			icon: <BugIcon aria-hidden="true" className="size-4 shrink-0 text-destructive" />,
			value: data?.issues.unresolved,
			detail: t("overview.issueStatusScope"),
			href: `${base}/issues?${allIssues}`,
		},
		{
			label: t("overview.savedEvents"),
			icon: <PulseIcon aria-hidden="true" className="size-4 shrink-0 text-chart-2" />,
			href: `${base}/issues?${filters}&query=&sort=freq`,
			value: data?.events,
			detail: periodLabel,
		},
		{
			label: t("overview.transactions"),
			icon: <GraphUpIcon aria-hidden="true" className="size-4 shrink-0 text-primary" />,
			value: data?.transactions.count,
			detail: data?.transactions.count
				? t("overview.errorRate", { value: format.percent(data.transactions.error_rate) })
				: periodLabel,
			href: performanceHref,
		},
		{
			label: t("overview.logs"),
			icon: <DocumentTextIcon aria-hidden="true" className="size-4 shrink-0 text-chart-4" />,
			value: data?.logs,
			detail: periodLabel,
			href: `${base}/logs?${filters}`,
		},
	];

	if (empty) return (
		<div className="space-y-5 sm:space-y-6">
			<PageHeader title={t("overview.title")} />
			<Empty className="border">
				<EmptyHeader>
					<EmptyTitle>{t("overview.startTitle")}</EmptyTitle>
					<EmptyDescription>{t("overview.startHint")}</EmptyDescription>
				</EmptyHeader>
				<Button asChild><Link to={`${base}/projects`}>{t("projects.title")} <ArrowRightIcon aria-hidden="true" /></Link></Button>
			</Empty>
		</div>
	);

	return (
		<div className="space-y-5 sm:space-y-6">
			<PageHeader
				title={t("overview.title")}
				className="[&>[data-slot=page-header-actions]]:max-w-full [&_[data-slot=page-header-heading]]:min-w-32"
				actions={
					<>
						<ProjectSelect org={org} value={project} onValueChange={(project) => apply({ project })} allowAll />
						<PeriodSelect value={period} options={statsPeriods} onValueChange={(period) => apply({ period })} />
					</>
				}
			/>
			{projects.error && <div className="space-y-2">
				<ErrorAlert error={projects.error} />
				<Button variant="outline" size="sm" disabled={projects.isFetching} onClick={() => void projects.refetch()}>{t("common.retry")}</Button>
			</div>}
			{error && (
				<div className="flex flex-wrap items-center gap-2">
					<div className="min-w-0 flex-1"><ErrorAlert error={error} /></div>
					<Button variant="outline" size="sm" onClick={() => void summary.refetch()} disabled={summary.isFetching}>
						{t("common.retry")}
					</Button>
				</div>
			)}
			<Card className="py-0">
				<dl aria-busy={isPending} className="grid grid-cols-2 gap-px bg-border lg:grid-cols-4">
					{metrics.map(({ label, value, detail, href, icon }) => (
						<div key={label} className="group relative min-w-0 bg-card px-3 py-3 transition-colors hover:bg-muted sm:px-5 sm:py-4">
							<dt className="min-h-8 text-xs font-medium sm:min-h-5 text-muted-foreground sm:text-sm">
								{href ? (
									<Link to={href} className="flex items-center gap-2 hover:text-foreground after:absolute after:inset-0 focus-visible:after:ring-2 focus-visible:after:ring-ring focus-visible:after:ring-inset">
										{icon}{label}
										<ArrowRightIcon className="ml-auto hidden size-3.5 shrink-0 transition-transform group-hover:translate-x-0.5 sm:block" aria-hidden="true" />
									</Link>
								) : (
									<DropdownMenu>
										<DropdownMenuTrigger asChild>
											<Button variant="ghost" disabled={!projects.data} className="h-auto w-full justify-start p-0 text-left whitespace-normal text-xs sm:text-sm whitespace-normal after:absolute after:inset-0 focus-visible:after:ring-2 focus-visible:after:ring-ring focus-visible:after:ring-inset">
												{icon}{label} <ArrowRightIcon className="ml-auto hidden sm:block" aria-hidden="true" />
											</Button>
										</DropdownMenuTrigger>
										<DropdownMenuContent align="start" className="w-60">
											<DropdownMenuLabel>{t("projects.select")}</DropdownMenuLabel>
											{projects.data?.map(({ slug, name }) => (
												<DropdownMenuItem key={slug} asChild><Link to={`${base}/p/${slug}/transactions?period=${period}`} className="wrap-anywhere">{name}</Link></DropdownMenuItem>
											))}
										</DropdownMenuContent>
									</DropdownMenu>
								)}
							</dt>
							<dd className="mt-1 text-2xl font-semibold tracking-tight wrap-anywhere sm:text-3xl tabular-nums">
								{isPending ? <Skeleton className="my-1 h-6 w-20 max-w-full" /> : value == null ? "—" : format.number(value)}
							</dd>
							<dd className="text-xs text-muted-foreground">{detail}</dd>
						</div>
					))}
				</dl>
			</Card>

			{quiet && (
				<div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-4 text-sm">
					<p>{t("overview.quietHint")}</p>
					<Button variant="outline" asChild size="sm">
						<Link to={singleProject ? `${base}/p/${singleProject}?period=${period}` : `${base}/projects`}>
							{t(singleProject ? "overview.openProject" : "projects.title")} <ArrowRightIcon aria-hidden="true" />
						</Link>
					</Button>
				</div>
			)}
			<RecentIssues org={org} project={project} period={period} filters={filters} />
			{!quiet && (data || isPending) && (
				<div className="grid gap-4 md:grid-cols-2 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)_minmax(0,1fr)]">
					<LatencyOverview data={data?.transactions} pending={isPending} href={performanceHref} />
					<IngestionOverview data={data} pending={isPending} statsHref={`${base}/stats`} filters={filters} />
				</div>
			)}
		</div>
	);
}
