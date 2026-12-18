import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useRef } from "react";
import { useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { AltArrowLeftIcon } from "@solar-icons/react/linear/alt-arrow-left";
import { AltArrowRightIcon } from "@solar-icons/react/linear/alt-arrow-right";
import {
	issueApi,
	hourlyActivity,
	issueEventQuery,
	issueEventsQuery,
	issueQuery,
	issueStatsQuery,
	issueTagValuesQuery,
	issueTagsQuery,
	issueCommentsQuery,
	issueUserReportsQuery,
	issueKeys,
	type Comment,
	type IssueEvent,
	type TagSummary,
	type UserReport,
} from "@/entities/issue";
import { IssueAssigneeSelect, IssueStatusButtons, useInvalidateIssues } from "@/blocks/issue-actions";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { DataTable } from "@/components/data-table";
import { UserAvatar } from "@/components/user-avatar";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { Sparkline } from "@/components/overtrue/sparkline";
import { StatusBadge } from "@/components/status-badge";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/shared/ui/accordion";
import { EventInspector, tagQuery } from "./event-inspector";
import { OptionPicker } from "@/components/option-picker";
import { useIssueFilters } from "./use-issue-filters";
import type { IssueStatus } from "@/entities/issue";
import { PageHeader } from "@/components/page-header";
import { RelativeTime } from "@/components/relative-time";
import { TimeSeriesChart } from "@/components/time-series-chart";
import { useIsMobile } from "@/shared/hooks/use-mobile";
import { parseApiDate } from "@/shared/lib/format";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Button } from "@/shared/ui/button";
import { Card, CardContent } from "@/shared/ui/card";
import { Field, FieldGroup, FieldLabel } from "@/shared/ui/field";
import { Skeleton } from "@/shared/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import { Textarea } from "@/shared/ui/textarea";


export function IssueDetailPage() {
	const { org = "", issueId = "" } = useParams();
	const { t, i18n } = useTranslation();
	const isMobile = useIsMobile();
	const navigate = useNavigate();
	const format = useFormatters();
	const location = useLocation();
	const { params, apply } = useIssueFilters();
	const fallback = `/o/${org}/issues`;
	const from = (location.state as { from?: string } | null)?.from;
	const backTo = from === fallback || from?.startsWith(fallback + "?") ? from : fallback;
	const issue = useQuery(issueQuery(org, issueId));
	const stats = useQuery(issueStatsQuery(issueId));
	const events = useQuery(issueEventsQuery(org, issueId));
	const latestId = params.get("event") || events.data?.[0]?.id;
	const selectedIndex = (events.data ?? []).findIndex(({ id }) => id === latestId);
	const newer = selectedIndex > 0 ? events.data?.[selectedIndex - 1]?.id : undefined;
	const older = selectedIndex >= 0 ? events.data?.[selectedIndex + 1]?.id : undefined;
	const latest = useQuery({ ...issueEventQuery(org, issueId, latestId ?? ""), enabled: Boolean(latestId) });
	const invalidate = useInvalidateIssues(org);

	const remove = useMutation({
		mutationFn: () => issueApi.remove(org, issueId),
		onSuccess: async () => {
			await invalidate();
			navigate(backTo);
		},
	});

	const data = issue.data;
	const grouping = data?.metadata?.groupingStrategy;
	const activity = hourlyActivity(stats.data ?? []);
	const tab = params.get("tab");
	const compactDate = new Intl.DateTimeFormat(i18n.language, {
		day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
	});
	function eventLabel(event: IssueEvent) {
		const id = event.id.slice(0, 8);
		const timestamp = parseApiDate(event.dateCreated);
		if (isMobile && Number.isFinite(timestamp)) return `${id} · ${compactDate.format(timestamp)}`;
		return `${format.dateTime(event.dateCreated)} · ${id}`;
	}

	const details = useRef<HTMLDivElement>(null);
	function selectEvent(event?: string) {
		if (details.current && details.current.getBoundingClientRect().top < 0) {
			details.current.scrollIntoView({ block: "start" });
		}
		const compare = params.get("compare");
		apply({ event, tab: null, compare: compare === event ? null : compare });
	}

	return (
		<div className="min-w-0 space-y-3">
			{issue.isPending && <Skeleton className="h-32 w-full" />}
			<ErrorAlert error={issue.error} />
			{issue.error && <div className="flex gap-2">
				<Button variant="outline" onClick={() => issue.refetch()}>{t("common.retry")}</Button>
				<Button asChild variant="ghost"><Link to={backTo}>{t("issues.backToList")}</Link></Button>
			</div>}
			{data && (
				<>
					<PageHeader
						className="[&_[data-slot=page-header-heading]]:basis-96 [&_[data-slot=page-header-actions]]:max-w-full [&_[data-slot=page-header-eyebrow]]:flex-wrap"
						eyebrow={<>
							<Link className="flex shrink-0 items-center gap-1 hover:text-foreground" to={backTo}><AltArrowLeftIcon />{t("issues.backToList")}</Link>
							<span className="max-w-full truncate">{data.project.name}</span>
							<code>{data.shortId}</code>
							<StatusBadge tone={data.level === "error" || data.level === "fatal" ? "danger" : data.level === "warning" ? "warning" : "neutral"}>{data.level}</StatusBadge>
						</>}
						title={data.title}
						description={data.culprit && <span className="font-mono wrap-anywhere">{data.culprit}</span>}
						meta={(grouping === "sdk" || grouping === "stack" || grouping === "stack_message" || grouping === "message")
							? t(`issues.detail.grouping.${grouping}`) : undefined}
						actions={<>
							<IssueAssigneeSelect org={org} issueId={issueId} assignedTo={data.assignedTo?.id} />
							<ConfirmDialog
								trigger={<Button variant="ghost" size="sm" className="text-muted-foreground hover:text-destructive">{t("issues.delete")}</Button>}
								title={t("issues.deleteOneTitle")}
								description={t("issues.deleteDescription")}
								pending={remove.isPending}
								onConfirm={() => remove.mutateAsync()}
							/>
						</>}
					/>
					<ErrorAlert error={remove.error} />
					<div className="flex flex-wrap items-center justify-between gap-3">
						<IssueStatusButtons org={org} issueId={issueId} status={data.status as IssueStatus} metadata={data.metadata} />
						<dl className="grid grid-cols-2 gap-x-5 gap-y-1 text-xs tabular-nums sm:flex sm:flex-wrap [&_dd]:font-medium [&_dt]:text-muted-foreground">
							<div><dt>{t("issues.columns.events")}</dt><dd>{format.number(Number(data.count))}</dd></div>
							<div><dt>{t("issues.columns.users")}</dt><dd>{format.number(data.userCount)}</dd></div>
							<div><dt>{t("issues.detail.firstSeen")}</dt><dd><RelativeTime value={data.firstSeen} /></dd></div>
							<div><dt>{t("issues.detail.lastSeen")}</dt><dd><RelativeTime value={data.lastSeen} /></dd></div>
						</dl>
					</div>
				</>
			)}
			{data && (
				<Tabs value={tab && ["events", "tags", "comments", "reports"].includes(tab) ? tab : "details"} onValueChange={(tab) => apply({ tab: tab === "details" ? null : tab })}>
					<TabsList variant="line" className="w-full flex-wrap justify-start border-b group-data-horizontal/tabs:h-auto [&_button]:h-8 [&_button]:flex-none max-sm:[&_button]:text-[0.8rem]">
						<TabsTrigger value="details">{t("issues.tabs.details")}</TabsTrigger>
						<TabsTrigger value="events">{t("issues.tabs.events")}</TabsTrigger>
						<TabsTrigger value="tags">{t("issues.tabs.tags")}</TabsTrigger>
						<TabsTrigger value="comments">{t("issues.tabs.comments")}</TabsTrigger>
						<TabsTrigger value="reports">{t("issues.tabs.reports")}</TabsTrigger>
					</TabsList>
					<TabsContent ref={details} value="details" className="min-w-0 scroll-mt-(--header-height) space-y-2">
						<Accordion type="single" collapsible className="rounded-lg border bg-card px-3">
							<AccordionItem value="activity">
								<AccordionTrigger className="min-w-0 items-center gap-3 py-1.5 text-xs">
									{t("issues.detail.frequency")}
									{stats.isPending ? <Skeleton className="h-6 w-24" /> : stats.data && <>
										<strong className="tabular-nums">{format.number(activity.reduce((sum, point) => sum + point.value, 0))}</strong>
										<Sparkline data={activity.map(point => point.value)} label={t("issues.detail.frequency")} className="h-6 min-w-0 w-24 sm:w-44" />
									</>}
								</AccordionTrigger>
								<AccordionContent className="h-auto">
									{stats.data && <TimeSeriesChart data={activity} label={t("issues.columns.events")} className="h-40" variant="bars" explore />}
								</AccordionContent>
							</AccordionItem>
						</Accordion>
						<ErrorAlert error={stats.error} title={t("issues.detail.frequency")} />
						{Boolean(events.data?.length) && <div className="sticky top-(--header-height) z-10 flex min-w-0 items-center gap-2 bg-background py-1">
							<h2 className="hidden text-sm font-semibold sm:block">{t("issues.detail.selectedEvent")}</h2>
							<Button size="icon" variant="outline" aria-label={t("issues.detail.newerEvent")} title={t("issues.detail.newerEvent")} disabled={!newer} onClick={() => selectEvent(newer)}><AltArrowLeftIcon /></Button>
							<div className="min-w-0 [&>button]:max-w-full">
								<OptionPicker label={t("issues.detail.selectedEvent")} placeholder={t("issues.detail.latestEvent")}
									items={(events.data ?? []).map(event => ({ value: event.id, label: eventLabel(event) }))}
									values={latestId ? [latestId] : []} onChange={([event]) => selectEvent(event)} />
							</div>
							<Button size="icon" variant="outline" aria-label={t("issues.detail.olderEvent")} title={t("issues.detail.olderEvent")} disabled={!older} onClick={() => selectEvent(older)}><AltArrowRightIcon /></Button>
							{selectedIndex >= 0 && <span className="ml-auto text-xs whitespace-nowrap text-muted-foreground tabular-nums" aria-live="polite">
								<span className="hidden sm:inline">{t("issues.detail.eventPosition", { index: selectedIndex + 1, count: events.data?.length })}</span>
								<span className="sm:hidden">{selectedIndex + 1}/{events.data?.length}</span>
							</span>}
						</div>}
						{(!latestId && events.isPending || latestId && latest.isPending) && <Skeleton className="h-40" />}
						<ErrorAlert error={events.error} title={t("issues.detail.eventsFailed")} />
						<ErrorAlert error={latest.error} title={t("issues.detail.eventFailed")} />
						{(events.error || latest.error) && <Button variant="outline" onClick={() => events.error ? events.refetch() : latest.refetch()}>{t("common.retry")}</Button>}
						{latest.data && latestId && <EventInspector key={latestId} event={latest.data} project={data.project.slug} org={org} issueId={issueId} events={events.data ?? []} />}
						{!latestId && !events.isPending && !events.error && <EmptyState title={t("issues.detail.noEvents")} description={t("issues.detail.noStoredEvents")} />}
					</TabsContent>
					<TabsContent value="events">
						<EventsTable events={events.data ?? []} loading={events.isPending} error={events.error} onRetry={events.refetch} onSelect={selectEvent} />
					</TabsContent>
					<TabsContent value="tags">
						<TagsSection org={org} issueId={issueId} />
					</TabsContent>
					<TabsContent value="comments">
						<CommentsSection org={org} issueId={issueId} />
					</TabsContent>
					<TabsContent value="reports">
						<UserReportsSection org={org} issueId={issueId} />
					</TabsContent>
				</Tabs>
			)}
		</div>
	);
}

function EventsTable({ events, loading, error, onRetry, onSelect }: { onRetry: () => void; events: IssueEvent[]; loading: boolean; error: unknown; onSelect: (event: string) => void }) {
	const { t } = useTranslation();
	const columns: ColumnDef<IssueEvent, unknown>[] = [
		{ accessorKey: "eventID", header: t("issues.detail.eventId"), cell: ({ row }) => <Button variant="link" size="xs" className="font-mono" onClick={() => onSelect(row.original.eventID)}>{row.original.eventID.slice(0, 12)}</Button> },
		{ accessorKey: "dateCreated", header: t("issues.events.time"), cell: ({ row }) => <RelativeTime value={row.original.dateCreated} /> },
		{ accessorKey: "title", header: t("issues.columns.issue"), meta: { className: "min-w-48 max-w-lg whitespace-normal wrap-anywhere" } },
		{ accessorKey: "platform", header: t("issues.events.platform") },
		{ accessorKey: "release", header: t("issues.events.release"), cell: ({ row }) => row.original.release ?? "—" },
		{ accessorKey: "environment", header: t("issues.events.environment"), cell: ({ row }) => row.original.environment ?? "—" },
	];
	return <DataTable columns={columns} data={events} onRetry={onRetry} onRowClick={event => onSelect(event.id)} isLoading={loading} error={error} emptyMessage={t("issues.detail.noEvents")} />;
}

function TagsSection({ org, issueId }: { org: string; issueId: string }) {
	const { t } = useTranslation();
	const tags = useQuery(issueTagsQuery(org, issueId));

	return (
		<Card>
			<CardContent className="space-y-2">
				<ErrorAlert error={tags.error} />
				{tags.isPending && <Skeleton className="h-24" />}
				{tags.data?.length === 0 && <p className="text-sm text-muted-foreground">{t("issues.tags.empty")}</p>}
				<Accordion type="multiple">
					{tags.data?.map((tag: TagSummary) => (
						<AccordionItem key={tag.key} value={tag.key}>
							<AccordionTrigger className="min-w-0 items-center gap-3">
								<span className="flex-1 wrap-anywhere">{tag.key}</span>
								<span className="text-xs text-muted-foreground">{t("issues.tags.unique", { count: tag.uniqueValues })}</span>
							</AccordionTrigger>
							<AccordionContent className="h-auto"><TagValues org={org} issueId={issueId} tagKey={tag.key} /></AccordionContent>
						</AccordionItem>
					))}
				</Accordion>
			</CardContent>
		</Card>
	);
}

function TagValues({ org, issueId, tagKey }: { org: string; issueId: string; tagKey: string }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const values = useQuery(issueTagValuesQuery(issueId, tagKey));
	if (values.isPending) {
		return <Skeleton className="mt-3 h-16" />;
	}
	return (
		<ul className="space-y-1 text-sm">
			{values.error && <li><ErrorAlert error={values.error} /></li>}
			{values.data?.map((value) => (
				<li key={value.value} className="flex justify-between gap-4">
					<Link className="font-mono text-xs wrap-anywhere text-primary hover:underline" to={`/o/${org}/issues?${new URLSearchParams({ query: tagQuery(tagKey, value.value) })}`}>{value.value}</Link>
					<span className="text-muted-foreground" title={t("issues.tags.lastSeen")}>
						{format.number(value.timesSeen)}
					</span>
				</li>
			))}
		</ul>
	);
}

function CommentsSection({ org, issueId }: { org: string; issueId: string }) {
	const { t } = useTranslation();
	const queryClient = useQueryClient();
	const comments = useQuery(issueCommentsQuery(org, issueId));
	const form = useForm<{ body: string }>({ defaultValues: { body: "" } });
	const add = useMutation({
		mutationFn: (body: string) => issueApi.addComment(org, issueId, body),
		onSuccess: () => {
			form.reset();
			void queryClient.invalidateQueries({ queryKey: issueKeys.comments(org, issueId) });
		},
	});
	const remove = useMutation({
		mutationFn: (commentId: number) => issueApi.removeComment(org, issueId, commentId),
		onSuccess: () => queryClient.invalidateQueries({ queryKey: issueKeys.comments(org, issueId) }),
	});

	return (
		<div className="space-y-4">
			<form className="space-y-3" onSubmit={form.handleSubmit((values) => add.mutate(values.body))}>
				<FieldGroup>
					<Field>
						<FieldLabel htmlFor="comment-body">{t("issues.comments.new")}</FieldLabel>
						<Textarea id="comment-body" rows={3} required {...form.register("body", { required: true })} />
					</Field>
				</FieldGroup>
				<ErrorAlert error={add.error} />
				<Button type="submit" disabled={add.isPending}>{t("issues.comments.add")}</Button>
			</form>
			<ErrorAlert error={comments.error} />
			{comments.isPending && <Skeleton className="h-20" />}
			<ul className="space-y-3">
				{comments.data?.length === 0 && <EmptyState title={t("issues.comments.empty")} />}
				{comments.data?.map((comment: Comment) => (
					<li key={comment.id} className="rounded-lg border p-3">
						<div className="mb-2 flex flex-wrap items-center justify-between gap-1 text-xs text-muted-foreground">
							<span className="flex min-w-0 items-center gap-2">
								<UserAvatar email={comment.author} size="sm" />
								<span className="truncate">{comment.author ?? "—"}</span>
							</span>
							<span className="flex items-center gap-3">
								<RelativeTime value={comment.created_at} />
								<ConfirmDialog
									trigger={<Button type="button" variant="ghost" size="xs">{t("common.delete")}</Button>}
									title={t("issues.comments.removeTitle")}
									pending={remove.isPending}
									onConfirm={() => remove.mutateAsync(comment.id)}
								/>
							</span>
						</div>
						<p className="whitespace-pre-wrap wrap-anywhere text-sm">{comment.body}</p>
					</li>
				))}
			</ul>
		</div>
	);
}

function UserReportsSection({ org, issueId }: { org: string; issueId: string }) {
	const { t } = useTranslation();
	const reports = useQuery(issueUserReportsQuery(org, issueId));
	const columns: ColumnDef<UserReport & { id: string }, unknown>[] = [
		{ accessorKey: "name", header: t("issues.reports.name"), cell: ({ row }) => row.original.name ?? "—" },
		{ accessorKey: "email", header: t("issues.reports.email"), cell: ({ row }) => row.original.email ?? "—" },
		{ accessorKey: "comments", header: t("issues.reports.comments") },
		{ accessorKey: "timestamp", header: t("issues.events.time"), cell: ({ row }) => <RelativeTime value={row.original.timestamp} /> },
	];
	return (
		<DataTable
			columns={columns}
			data={(reports.data ?? []).map((report) => ({ ...report, id: report.id }))}
			isLoading={reports.isPending}
			error={reports.error}
			onRetry={() => void reports.refetch()}
			emptyMessage={t("issues.reports.empty")}
		/>
	);
}
