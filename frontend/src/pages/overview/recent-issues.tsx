import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { ArrowRightIcon } from "@solar-icons/react/linear/arrow-right";
import { ErrorAlert } from "@/components/error-alert";
import { RelativeTime } from "@/components/relative-time";
import { StatusBadge } from "@/components/status-badge";
import type { StatsPeriod } from "@/entities/dashboard";
import { issuesQuery } from "@/entities/issue";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Skeleton } from "@/shared/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "@/shared/ui/toggle-group";

const views = ["freq", "fatal", "user", "date"] as const;

export function RecentIssues({ org, project, period, filters }: {
	org: string;
	project?: string;
	period: StatsPeriod;
	filters: URLSearchParams;
}) {
	const { t } = useTranslation();
	const format = useFormatters();
	const [view, setView] = useState<typeof views[number]>("freq");
	const search = view === "fatal" ? "is:unresolved level:fatal" : "is:unresolved";
	const sort = view === "fatal" ? "freq" : view;
	const query = useQuery({
		...issuesQuery(org, {
			query: search,
			projects: project ? [project] : undefined,
			statsPeriod: period,
			sort,
			limit: 5,
		}),
		refetchInterval: 30_000,
	});
	const issues = query.data?.items ?? [];
	const href = `/o/${org}/issues`;
	const selection = new URLSearchParams(filters);
	selection.set("query", search);
	selection.set("sort", sort);

	return (
		<Card className="min-w-0" aria-busy={query.isPending}>
			<CardHeader className="gap-2">
				<div className="flex flex-wrap items-center justify-between gap-2">
					<CardTitle><h2>{t("overview.unresolved")} · {t(`periods.${period}`)}</h2></CardTitle>
					<Button asChild variant="ghost" size="sm">
						<Link to={`${href}?${selection}`}>{t("overview.showIssues")} <ArrowRightIcon aria-hidden="true" /></Link>
					</Button>
				</div>
				<ToggleGroup type="single" value={view} className="max-w-full flex-wrap justify-start" size="sm"
					aria-label={t("overview.unresolved")} onValueChange={(value) => { if (value) setView(value as typeof view); }}>
					{views.map((value) => <ToggleGroupItem key={value} value={value}>{t(`overview.queue.${value}`)}</ToggleGroupItem>)}
				</ToggleGroup>
				<p className="text-xs text-muted-foreground">{t("overview.queueScope")}</p>
			</CardHeader>
			<CardContent>
				{query.isPending && <Skeleton className="h-28 w-full" />}
				{query.error && (
					<div className="space-y-2">
						<ErrorAlert error={query.error} />
						<Button variant="outline" size="xs" onClick={() => void query.refetch()} disabled={query.isFetching}>
							{t("common.retry")}
						</Button>
					</div>
				)}
				{query.data && (issues.length ? (
					<ul className="-mx-4 -mb-4 divide-y border-t">
						{issues.map((issue) => (
							<li key={issue.id}>
								<Link to={`${href}/${issue.id}`} className="block space-y-1 px-4 py-3 hover:bg-muted/40 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring">
									<div className="flex items-start gap-2">
										<StatusBadge tone={issue.level === "fatal" || issue.level === "error" ? "danger" : issue.level === "warning" ? "warning" : "neutral"}>{issue.level}</StatusBadge>
										<p className="line-clamp-2 font-medium wrap-anywhere" title={issue.title}>{issue.title}</p>
									</div>
									<div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground tabular-nums">
										<span className="truncate font-mono">{issue.shortId}</span>
										<span>{t("issues.columns.events")}: <strong className="text-foreground">{format.number(Number(issue.count))}</strong></span>
										<span>{t("issues.columns.users")}: {format.number(issue.userCount)}</span>
										<span className="ms-auto"><RelativeTime value={issue.lastSeen} /></span>
									</div>
								</Link>
							</li>
						))}
					</ul>
				) : <p role="status" className="text-sm text-muted-foreground">{t(view === "fatal" ? "overview.noFatal" : "overview.noRecentIssues")}</p>)}
			</CardContent>
		</Card>
	);
}
