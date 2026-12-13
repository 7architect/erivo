import { useState } from "react";
import { ConnectSdk } from "@/blocks/connect-sdk";
import { useQuery } from "@tanstack/react-query";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { projectOutcomesQuery, statsPeriods, type StatsPeriod } from "@/entities/dashboard";
import { projectQuery } from "@/entities/project";
import { transactionSummaryQuery } from "@/entities/transaction";
import { DetailList } from "@/components/overtrue/detail-list";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/shared/ui/button";
import { PeriodSelect } from "@/components/period-select";
import { StatCard } from "@/components/stat-card";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Skeleton } from "@/shared/ui/skeleton";

export function ProjectOverviewPage() {
	const { org = "", project = "" } = useParams();
	const { t } = useTranslation();
	const format = useFormatters();
	const { params, apply } = useUrlFilters();
	const requested = params.get("period") as StatsPeriod | null;
	const period = requested && statsPeriods.includes(requested) ? requested : "24h";
	const base = `/o/${org}/p/${project}`;
	const [connecting, setConnecting] = useState(false);
	const details = useQuery(projectQuery(org, project));
	const outcomes = useQuery(projectOutcomesQuery(org, project));
	const summary = useQuery(transactionSummaryQuery(org, project, period));

	const outcomeTotals = new Map<string, number>();
	for (const item of outcomes.data ?? []) {
		outcomeTotals.set(item.outcome, (outcomeTotals.get(item.outcome) ?? 0) + item.count);
	}

	return (
		<div className="space-y-6">
			{connecting && <ConnectSdk org={org} project={project} initialPlatform={details.data?.platform} onClose={() => setConnecting(false)} />}
			<ErrorAlert error={details.error ?? outcomes.error ?? summary.error} />
			<PageHeader title={details.data?.name ?? project} description={[details.data?.slug, details.data?.platform, details.data?.is_active === false ? t("projects.inactive") : null].filter(Boolean).join(" · ")} actions={
				<><Button onClick={() => setConnecting(true)}>{t("guide.connect")}</Button><PeriodSelect value={period} options={statsPeriods} onValueChange={(period) => apply({ period })} /></>
			} />
			<div className="flex flex-wrap gap-2">
				<Button variant="secondary" size="sm" asChild><Link to={`/o/${org}/issues?project=${project}&period=${period}`}>{t("overview.showIssues")}</Link></Button>
				<Button variant="secondary" size="sm" asChild><Link to={`/o/${org}/logs?project=${project}&period=${period}`}>{t("overview.showLogs")}</Link></Button>
				<Button variant="secondary" size="sm" asChild><Link to={`${base}/transactions?period=${period}`}>{t("transactions.title")}</Link></Button>
			</div>
			<div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
				<StatCard label={t("transactions.summary.count")} value={summary.data ? format.number(summary.data.count) : "—"} />
				<StatCard label="p50" value={format.duration(summary.data?.p50_ms)} />
				<StatCard label="p95" value={format.duration(summary.data?.p95_ms)} />
				<StatCard
					label={t("transactions.summary.errorRate")}
					value={summary.data ? format.percent(summary.data.error_rate) : "—"}
				/>
			</div>
			<div className="grid gap-4 lg:grid-cols-2">
				<Card>
					<CardHeader>
						<CardTitle>{t("projects.overview.details")}</CardTitle>
					</CardHeader>
					<CardContent>
						<DetailList
							items={[
								{ id: "platform", label: t("projects.columns.platform"), value: details.data?.platform ?? "—" },
								{ id: "retention", label: t("projects.overview.retention"), value: details.data?.retention_days ?? t("projects.overview.defaultRetention") },
								{ id: "created", label: t("projects.columns.created"), value: details.data ? format.dateTime(details.data.created_at) : "—" },
								{ id: "issues", label: t("projects.overview.issueCounter"), value: details.data ? format.number(details.data.issue_counter) : "—" },
							]}
						/>
					</CardContent>
				</Card>
				<Card>
					<CardHeader>
						<div className="flex flex-wrap items-center justify-between gap-2"><CardTitle>{t("projects.overview.outcomes")}</CardTitle><Button asChild variant="outline" size="xs"><Link to={`/o/${org}/stats?project=${project}`}>{t("overview.showStats")}</Link></Button></div>
					</CardHeader>
					<CardContent>
						{outcomes.isPending && <Skeleton className="h-24" />}
						<ul className="space-y-2 text-sm">
							{[...outcomeTotals.entries()].map(([outcome, count]) => (
								<li key={outcome} className="flex justify-between">
									<span>{t(`outcomes.${outcome}`, { defaultValue: outcome })}</span>
									<span className="tabular-nums">{format.number(count)}</span>
								</li>
							))}
							{outcomes.data && outcomes.data.length === 0 && <li className="text-muted-foreground">{t("common.empty")}</li>}
						</ul>
					</CardContent>
				</Card>
			</div>
		</div>
	);
}
