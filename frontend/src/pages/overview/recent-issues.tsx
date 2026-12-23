import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { ArrowRightIcon } from "@solar-icons/react/linear/arrow-right";
import { IssueActivity, IssueAssignee, IssuePriority, IssueSource, IssueStatusBadge } from "@/components/issue-cells";
import { ErrorAlert } from "@/components/error-alert";
import { RelativeTime } from "@/components/relative-time";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/shared/ui/table";
import type { StatsPeriod } from "@/entities/dashboard";
import { issuesQuery } from "@/entities/issue";
import { membersQuery } from "@/entities/organization";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Button } from "@/shared/ui/button";
import { Skeleton } from "@/shared/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "@/shared/ui/toggle-group";

const views = ["date", "freq", "fatal", "user"] as const;

export function RecentIssues({ org, project, period, filters }: {
	org: string;
	project?: string;
	period: StatsPeriod;
	filters: URLSearchParams;
}) {
	const { t } = useTranslation();
	const format = useFormatters();
	const [view, setView] = useState<typeof views[number]>("date");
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
	const now = Date.now();
	const href = `/o/${org}/issues`;
	const selection = new URLSearchParams(filters);
	selection.set("query", search);
	selection.set("sort", sort);

	const listHref = `${href}?${selection}`;
	const { data: members } = useQuery({ ...membersQuery(org), enabled: issues.some(issue => issue.assignedTo?.type === "user") });
	const { data: teams } = useQuery({
		queryKey: ["teams", org],
		queryFn: () => unwrap(apiClient.GET("/api/0/organizations/{org}/teams/", { params: { path: { org } } })),
		enabled: issues.some(issue => issue.assignedTo?.type === "team"),
	});

	return (
		<section className="@container min-w-0 space-y-2" aria-busy={query.isPending}>
			<div className="flex flex-wrap items-center gap-x-2 gap-y-2 sm:gap-x-4">
				<h2 className="text-sm font-semibold tracking-tight sm:text-base">{t(view === "date" ? "overview.recentIssues" : "overview.unresolved")}</h2>
				<ToggleGroup type="single" value={view} className="max-w-full flex-wrap justify-start max-sm:grid max-sm:grid-cols-2 max-sm:gap-1 @max-2xl:order-last @max-2xl:basis-full" size="sm"
					aria-label={t("overview.unresolved")} onValueChange={(value) => { if (value) setView(value as typeof view); }}>
					{views.map((value) => <ToggleGroupItem key={value} value={value}>{t(`overview.queue.${value}`)}</ToggleGroupItem>)}
				</ToggleGroup>
				<Button asChild variant="link" size="sm" className="ms-auto px-0">
					<Link to={listHref}>{t("overview.showIssues")} <ArrowRightIcon /></Link>
				</Button>
			</div>
			<p className="text-xs text-muted-foreground">{t("overview.queueScope")}</p>
			{query.isPending && <Skeleton className="h-52" />}
			{query.error && (
				<div className="space-y-2">
					<ErrorAlert error={query.error} />
					<Button variant="outline" size="xs" onClick={() => void query.refetch()} disabled={query.isFetching}>
						{t("common.retry")}
					</Button>
				</div>
			)}
			{query.data && (issues.length ? (
				<Table className="table-fixed border-y text-[13px] tabular-nums">
					<TableHeader className="bg-muted/45 @max-2xl:sr-only">
						<TableRow className="text-xs [&_th]:h-8 [&_th]:truncate [&_th]:text-muted-foreground">
							<TableHead>{t("issues.columns.issue")}</TableHead>
							<TableHead className="hidden w-24 @3xl:table-cell">{t("issues.fields.priority")}</TableHead>
							<TableHead className="hidden w-28 @3xl:table-cell">{t("issues.columns.status")}</TableHead>
							<TableHead className="hidden w-32 @4xl:table-cell">{t("issues.activity24h")}</TableHead>
							<TableHead className="hidden w-20 text-end @2xl:table-cell">{t("issues.columns.events")}</TableHead>
							<TableHead className="hidden w-28 text-end @2xl:table-cell">{t("issues.columns.users")}</TableHead>
							<TableHead className="hidden w-32 text-end @2xl:table-cell">{t("issues.columns.lastSeen")}</TableHead>
							<TableHead className="hidden w-36 @5xl:table-cell">{t("issues.columns.assignee")}</TableHead>
						</TableRow>
					</TableHeader>
					<TableBody>
						{issues.map(issue => {
							const id = issue.assignedTo?.id;
							const assignee = issue.assignedTo?.type === "team"
								? t("triage.team", { name: teams?.find(team => String(team.id) === id)?.slug ?? id })
								: members?.find(member => String(member.id) === id)?.email ?? id ?? t("issues.unassigned");
							return (
								<TableRow key={issue.id} className="relative hover:bg-primary/5 focus-within:bg-primary/5">
									<TableCell>
										<Link to={`${href}/${issue.id}`} state={{ from: listHref }}
											className="line-clamp-2 text-sm leading-5 font-semibold whitespace-normal wrap-anywhere after:absolute after:inset-0 hover:text-primary hover:underline focus-visible:outline-ring" title={issue.title}>{issue.title}</Link>
										<IssueSource issue={issue} />
										<div className="flex flex-wrap gap-x-3 text-xs text-muted-foreground @2xl:hidden">
											<span>{t("issues.columns.events")}: <b className="text-foreground">{format.number(Number(issue.count))}</b></span>
											<span>{t("issues.columns.users")}: {format.number(issue.userCount)}</span>
											<RelativeTime value={issue.lastSeen} />
										</div>
									</TableCell>
									<TableCell className="hidden truncate @3xl:table-cell">
										<IssuePriority priority={issue.priority} />
									</TableCell>
									<TableCell className="hidden truncate @3xl:table-cell"><IssueStatusBadge status={issue.status} /></TableCell>
									<TableCell className="hidden @4xl:table-cell">
										<IssueActivity issue={issue} now={now} />
									</TableCell>
									<TableCell className="hidden truncate text-end font-semibold @2xl:table-cell">{format.number(Number(issue.count))}</TableCell>
									<TableCell className="hidden truncate text-end @2xl:table-cell">{format.number(issue.userCount)}</TableCell>
									<TableCell className="hidden text-end text-xs text-muted-foreground @2xl:table-cell [&_time]:whitespace-normal"><RelativeTime value={issue.lastSeen} /></TableCell>
									<TableCell className="hidden truncate @5xl:table-cell"><IssueAssignee assignedTo={issue.assignedTo} label={assignee} /></TableCell>
								</TableRow>
							);
						})}
					</TableBody>
				</Table>
			) : <p role="status" className="text-sm text-muted-foreground">{t(view === "fatal" ? "overview.noFatal" : "overview.noRecentIssues")}</p>)}
		</section>
	);
}
