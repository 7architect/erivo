import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useEffect, useRef, useState } from "react";
import { useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { MenuDotsIcon } from "@solar-icons/react/linear/menu-dots";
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
	type Issue,
	type IssueUpdate,
	type TagSummary,
	type UserReport,
} from "@/entities/issue";
import { useInvalidateIssues } from "@/blocks/issue-actions";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { DataTable } from "@/components/data-table";
import { UserAvatar } from "@/components/user-avatar";
import { EmptyState } from "@/components/empty-state";
import { IssuePriority, IssueStatusBadge } from "@/components/issue-cells";
import { ErrorAlert } from "@/components/error-alert";
import { StatusBadge } from "@/components/status-badge";
import { EventInspector, tagQuery } from "./event-inspector";
import { OptionPicker } from "@/components/option-picker";
import { useIssueFilters } from "./use-issue-filters";
import { membersQuery } from "@/entities/organization";
import { releasesQuery } from "@/entities/release";
import { apiClient } from "@/shared/api/client";
import { ApiError, unwrap } from "@/shared/api/unwrap";
import { AltArrowDownIcon } from "@solar-icons/react/linear/alt-arrow-down";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/shared/ui/accordion";
import { ButtonGroup } from "@/shared/ui/button-group";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/shared/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/shared/ui/dropdown-menu";
import { Input } from "@/shared/ui/input";
import { IssueAnalysis } from "./issue-analysis";
import { IssueFingerprints } from "./issue-fingerprints";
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
	const { from, openedEvent } = (location.state ?? {}) as { from?: string; openedEvent?: string };
	const backTo = from === fallback || from?.startsWith(fallback + "?") ? from : fallback;
	const issue = useQuery(issueQuery(org, issueId));
	const stats = useQuery(issueStatsQuery(issueId));
	const events = useQuery(issueEventsQuery(org, issueId));
	const latestId = events.data?.[0]?.id;
	const requestedId = params.get("event")?.replaceAll("-", "");
	const selectedId = requestedId || openedEvent || latestId;
	// Pin the implicit selection to this history entry, including when returning from a trace.
	useEffect(() => {
		if (!requestedId && !openedEvent && latestId) {
			navigate(location.pathname + location.search + location.hash, {
				replace: true, preventScrollReset: true, state: { ...location.state, openedEvent: latestId },
			});
		}
	}, [requestedId, openedEvent, latestId, location, navigate]);
	const selectedIndex = (events.data ?? []).findIndex(({ id }) => id === selectedId);
	const newer = selectedIndex > 0 ? events.data?.[selectedIndex - 1]?.id : undefined;
	const older = selectedIndex >= 0 ? events.data?.[selectedIndex + 1]?.id : undefined;
	const selected = useQuery({ ...issueEventQuery(org, issueId, selectedId ?? ""), enabled: Boolean(selectedId) });
	const invalidate = useInvalidateIssues(org);

	const remove = useMutation({
		mutationFn: () => issueApi.remove(org, issueId),
		onSuccess: async () => {
			await invalidate();
			navigate(backTo, { state: { issueId } });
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
	function selectEvent(event = latestId) {
		if (details.current && details.current.getBoundingClientRect().top < 0) {
			details.current.scrollIntoView({ block: "start" });
		}
		const compare = params.get("compare");
		apply({ event, tab: null, compare: compare === event ? null : compare });
	}

	const summary = data && (
		<section className="min-w-0 space-y-3">
			<dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-xs tabular-nums [&_dd]:mt-0.5 [&_dd]:font-medium [&_dt]:text-muted-foreground">
				<div><dt>{t("issues.columns.events")}</dt><dd className="text-2xl tracking-tight">{format.number(Number(data.count))}</dd></div>
				<div><dt>{t("issues.columns.users")}</dt><dd className="text-2xl tracking-tight">{format.number(data.userCount)}</dd></div>
				<div><dt>{t("issues.detail.firstSeen")}</dt><dd><RelativeTime value={data.firstSeen} /></dd></div>
				<div><dt>{t("issues.detail.lastSeen")}</dt><dd><RelativeTime value={data.lastSeen} /></dd></div>
			</dl>
			<h2 className="border-t pt-3 text-sm font-semibold">{t("issues.detail.frequency")}</h2>
			{stats.isPending && <Skeleton className="h-28" />}
			{stats.data && <TimeSeriesChart data={activity} label={t("issues.columns.events")} className="h-40" variant="bars" explore />}
			<ErrorAlert error={stats.error} title={t("issues.detail.frequency")} />
		</section>
	);

	return (
		<div className="min-w-0 space-y-3">
			{issue.isPending && <Skeleton className="h-32 w-full" />}
			<ErrorAlert error={issue.error} />
			{issue.error && <div className="flex gap-2">
				<Button variant="outline" onClick={() => issue.refetch()}>{t("common.retry")}</Button>
				<Button asChild variant="ghost"><Link to={backTo} state={{ issueId }}>{t("issues.backToList")}</Link></Button>
			</div>}
			{data && (
				<>
					<PageHeader
						className="[&_[data-slot=page-header-heading]]:basis-96 [&_[data-slot=page-header-actions]]:max-w-full max-sm:[&_[data-slot=page-header-actions]]:w-full [&_[data-slot=page-header-eyebrow]]:flex-wrap"
						eyebrow={<>
							<Link className="flex shrink-0 items-center gap-1 hover:text-foreground" to={backTo} state={{ issueId }}><AltArrowLeftIcon />{t("issues.backToList")}</Link>
							<span className="max-w-full truncate border-l pl-2">{data.project.name}</span>
							<code className="text-foreground">{data.shortId}</code>
							<StatusBadge tone={data.level === "error" || data.level === "fatal" ? "danger" : data.level === "warning" ? "warning" : "neutral"}>{data.level}</StatusBadge>
						</>}
						title={data.title}
						description={data.culprit && <span className="font-mono wrap-anywhere">{data.culprit}</span>}
						meta={(grouping === "sdk" || grouping === "stack" || grouping === "stack_message" || grouping === "message")
							? t(`issues.detail.grouping.${grouping}`) : undefined}
						actions={<>
							<IssueOwnership key={issueId} org={org} issue={data} />
							<DropdownMenu>
								<DropdownMenuTrigger asChild>
									<Button size="icon" variant="ghost" aria-label={t("issues.inbox.actions", { id: data.shortId })}><MenuDotsIcon /></Button>
								</DropdownMenuTrigger>
								<DropdownMenuContent align="end" className="w-auto">
									<ConfirmDialog
										trigger={<DropdownMenuItem variant="destructive" onSelect={event => event.preventDefault()}>{t("issues.delete")}</DropdownMenuItem>}
										title={t("issues.deleteOneTitle")}
										description={t("issues.deleteDescription")}
										pending={remove.isPending}
										onConfirm={() => remove.mutateAsync()}
									/>
								</DropdownMenuContent>
							</DropdownMenu>
						</>}
					/>
					<ErrorAlert error={remove.error} />
					<IssueStatusActions key={issueId} org={org} issue={data} />
				</>
			)}
			{data && (
				<Tabs value={tab && ["events", "tags", "comments", "reports", "analysis", "grouping"].includes(tab) ? tab : "details"} onValueChange={(tab) => apply({ tab: tab === "details" ? null : tab })}>
					<TabsList variant="line" className="w-full flex-wrap justify-start border-b group-data-horizontal/tabs:h-auto [&_button]:h-8 [&_button]:flex-none max-sm:[&_button]:text-[0.8rem]">
						<TabsTrigger value="details">{t("issues.tabs.details")}</TabsTrigger>
						<TabsTrigger value="analysis">{t("triage.analysis")}</TabsTrigger>
						<TabsTrigger value="grouping">{t("triage.grouping")}</TabsTrigger>
						<TabsTrigger value="events">{t("issues.tabs.events")}</TabsTrigger>
						<TabsTrigger value="tags">{t("issues.tabs.tags")}</TabsTrigger>
						<TabsTrigger value="comments">{t("issues.tabs.comments")}</TabsTrigger>
						<TabsTrigger value="reports">{t("issues.tabs.reports")}</TabsTrigger>
					</TabsList>
					<TabsContent ref={details} value="details" className="min-w-0 scroll-mt-(--header-height) space-y-2">
						{Boolean(events.data?.length) && <div className="sticky top-(--header-height) z-10 flex min-w-0 flex-wrap items-center gap-2 border-b bg-background py-2">
							<h2 className="hidden text-sm font-semibold sm:block">{t("issues.detail.selectedEvent")}</h2>
							<Button size="icon" variant="outline" aria-label={t("issues.detail.newerEvent")} title={t("issues.detail.newerEvent")} disabled={!newer} onClick={() => selectEvent(newer)}><AltArrowLeftIcon /></Button>
							<div className="min-w-0 max-sm:flex-1 [&>button]:max-w-full">
								<OptionPicker label={t("issues.detail.selectedEvent")} placeholder={t("issues.detail.latestEvent")}
									items={(events.data ?? []).map(event => ({ value: event.id, label: eventLabel(event) }))}
									values={selectedId ? [selectedId] : []} onChange={([event]) => selectEvent(event)} />
							</div>
							<Button size="icon" variant="outline" aria-label={t("issues.detail.olderEvent")} title={t("issues.detail.olderEvent")} disabled={!older} onClick={() => selectEvent(older)}><AltArrowRightIcon /></Button>
							{latestId && latestId !== selectedId && <Button size="sm" variant="secondary" onClick={() => selectEvent(latestId)}>
								{t(requestedId ? "issues.detail.latestEvent" : "issues.detail.openNew")}
							</Button>}
							{selectedIndex >= 0 && <span className="ml-auto text-xs whitespace-nowrap text-muted-foreground tabular-nums" aria-live="polite">
								<span className="hidden sm:inline">{t("issues.detail.eventPosition", { index: selectedIndex + 1, count: events.data?.length })}</span>
								<span className="sm:hidden">{selectedIndex + 1}/{events.data?.length}</span>
							</span>}
						</div>}
						{(!selectedId && events.isPending || selectedId && selected.isPending) && <Skeleton className="h-40" />}
						<ErrorAlert error={events.error} title={t("issues.detail.eventsFailed")} />
						<ErrorAlert error={selected.error} title={t("issues.detail.eventFailed")} />
						{(events.error || selected.error) && <Button variant="outline" onClick={() => events.error ? events.refetch() : selected.refetch()}>{t("common.retry")}</Button>}
						{selected.data && selectedId && <EventInspector key={selectedId} summary={summary} event={selected.data} project={data.project.slug} org={org} issueId={issueId} events={events.data ?? []} />}
						{!selectedId && !events.isPending && !events.error && <EmptyState title={t("issues.detail.noEvents")} description={t("issues.detail.noStoredEvents")} />}
						{!selected.data && summary}
					</TabsContent>
					<TabsContent value="analysis" className="min-w-0">
						{tab === "analysis" && <IssueAnalysis key={issueId} issueId={Number(data.id)} />}
					</TabsContent>
					<TabsContent value="grouping" className="min-w-0">
						{tab === "grouping" && <IssueFingerprints key={issueId} issueId={Number(data.id)} />}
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

function IssueOwnership({ org, issue }: { org: string; issue: Issue }) {
	const { t } = useTranslation();
	const project = issue.project.slug;
	const members = useQuery(membersQuery(org));
	const teams = useQuery({
		queryKey: ["teams", org, "project", Number(issue.project.id), project],
		queryFn: () => unwrap(apiClient.GET("/api/0/projects/{org}/{project}/teams/", { params: { path: { org, project } } })),
	});
	const invalidate = useInvalidateIssues(org);
	const update = useMutation({
		mutationFn: (body: IssueUpdate) => issueApi.update(org, issue.id, body),
		onSuccess: invalidate,
	});
	const assignee = issue.assignedTo;
	const value = assignee ? `${assignee.type}:${assignee.id}` : "none";
	return (
		<div className="flex min-w-0 max-w-full flex-wrap gap-2 max-sm:flex-1">
			<DropdownMenu>
				<DropdownMenuTrigger asChild>
					<Button variant="outline" disabled={update.isPending}>
						<span className="text-muted-foreground max-sm:sr-only">{t("issues.fields.priority")}</span>
						<IssuePriority priority={issue.priority} />
						<AltArrowDownIcon />
					</Button>
				</DropdownMenuTrigger>
				<DropdownMenuContent>
					{(["high", "medium", "low"] as const).map(priority => (
						<DropdownMenuItem key={priority} disabled={issue.priority === priority} onSelect={() => update.mutate({ priority })}><IssuePriority priority={priority} /></DropdownMenuItem>
					))}
				</DropdownMenuContent>
			</DropdownMenu>
			<div className="min-w-0 max-w-full max-sm:flex-1 [&>button]:max-w-full [&>button]:w-52">
				<OptionPicker label={t("issues.columns.assignee")} placeholder={t("issues.unassigned")} disabled={update.isPending}
					values={[value]} allowClear={false}
					items={[
						{ value: "none", label: t("issues.unassigned") },
						...(teams.data?.teams ?? []).map(team => ({ value: `team:${team.id}`, label: t("triage.team", { name: team.slug }) })),
						...(members.data ?? []).map(member => ({ value: `user:${member.id}`, label: member.email })),
					]}
					onChange={([next]) => { if (next !== value) update.mutate({ assignedTo: next === "none" ? null : next }); }} />
			</div>
			{(teams.isPending || members.isPending) && <span role="status" className="text-xs text-muted-foreground">{t("common.loading")}</span>}
			{(teams.error || members.error) && <Button variant="ghost" onClick={() => teams.error ? teams.refetch() : members.refetch()}>{t("common.retry")}</Button>}
			<ErrorAlert error={teams.error ?? members.error ?? update.error} />
		</div>
	);
}

function IssueStatusActions({ org, issue }: { org: string; issue: Issue }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const invalidate = useInvalidateIssues(org);
	const [mode, setMode] = useState<"snooze" | "release" | "commit" | null>(null);
	const [validation, setValidation] = useState("");
	const releases = useQuery({ ...releasesQuery(org), enabled: mode === "release" || mode === "commit" });
	const choices = new Set((releases.data ?? [])
		.filter(release => release.projects.some(project => project.slug === issue.project.slug))
		.flatMap(release => mode === "commit" ? release.ref ? [release.ref] : [] : [release.version]));
	const update = useMutation({
		mutationFn: (body: IssueUpdate) => issueApi.update(org, issue.id, body),
		onSuccess: async () => {
			await invalidate();
			setMode(null);
		},
	});
	const { status, statusDetails: details } = issue;
	const deadline = details.ignoreUntil ? new Date(details.ignoreUntil) : null;
	const localDeadline = deadline && deadline.getTime() > Date.now()
		? new Date(deadline.getTime() - deadline.getTimezoneOffset() * 60000).toISOString().slice(0, 19)
		: undefined;
	const conditional = Object.keys(details).length > 0;
	const snooze = mode === "snooze";
	const summary = [
		details.resolveInNextRelease && t("issues.triage.nextRelease"),
		details.resolveInRelease && `${t("triage.version")}: ${details.resolveInRelease}`,
		details.resolveInCommit && `${t("triage.ref")}: ${details.resolveInCommit}`,
		details.ignoreUntil && t("issues.triage.until", { date: format.dateTime(details.ignoreUntil) }),
		details.ignoreCount && `${t("triage.events")}: ${format.number(details.ignoreCount)}`,
		details.ignoreUserCount && `${t("triage.users")}: ${format.number(details.ignoreUserCount)}`,
	].filter(Boolean).join(" · ");
	function close() {
		if (update.isPending) return;
		setMode(null);
		setValidation("");
		update.reset();
	}
	function submit(form: FormData) {
		if (update.isPending) return;
		if (!snooze) {
			const target = String(form.get("target"));
			return update.mutate(mode === "commit" ? { status: "resolved", resolveInCommit: target } : { status: "resolved", resolveInRelease: target });
		}
		const date = form.get("until");
		const until = date ? new Date(String(date)) : undefined;
		const events = Number(form.get("events"));
		const users = Number(form.get("users"));
		if (!events && !users && !until) return setValidation("triage.required");
		if (until && !(until.getTime() > Date.now())) return setValidation("triage.future");
		update.mutate({ status: "ignored", ignoreUntil: until?.toISOString(), ignoreCount: events || undefined, ignoreUserCount: users || undefined });
	}
	return (
		<div className="min-w-0 space-y-1.5">
			<div className="flex flex-wrap items-center gap-1.5 sm:gap-2 max-sm:[&_button]:px-2" role="group" aria-label={t("triage.conditions")}>
				<span role="status"><IssueStatusBadge status={status} /></span>
				{status !== "unresolved" && <Button size="sm" variant="outline" disabled={update.isPending} onClick={() => update.mutate({ status: "unresolved" })}>{t("issues.inbox.reopen")}</Button>}
				<ButtonGroup aria-label={t("issues.inbox.resolve")}>
					<Button size="sm" variant="outline" disabled={update.isPending || (status === "resolved" && !conditional)} onClick={() => update.mutate({ status: "resolved" })}>{t("issues.triage.resolveNow")}</Button>
					<DropdownMenu>
						<DropdownMenuTrigger asChild>
							<Button size="icon-sm" variant="outline" disabled={update.isPending} aria-label={t("issues.triage.resolveOptions")}><AltArrowDownIcon /></Button>
						</DropdownMenuTrigger>
						<DropdownMenuContent className="w-72 max-w-[calc(100vw-1rem)]">
							<DropdownMenuItem disabled={details.resolveInNextRelease} className="flex-col items-start" onSelect={() => update.mutate({ status: "resolved", resolveInNextRelease: true })}>
								{t("issues.triage.nextRelease")}
								<span className="text-xs text-muted-foreground">{t("issues.triage.releaseHint")}</span>
							</DropdownMenuItem>
							<DropdownMenuSeparator />
							<DropdownMenuItem onSelect={() => { update.reset(); setMode("release"); }}>{t("triage.release")}</DropdownMenuItem>
							<DropdownMenuItem onSelect={() => { update.reset(); setMode("commit"); }}>{t("triage.commit")}</DropdownMenuItem>
						</DropdownMenuContent>
					</DropdownMenu>
				</ButtonGroup>
				<DropdownMenu>
					<DropdownMenuTrigger asChild>
						<Button size="sm" variant="outline" disabled={update.isPending}>{t("issues.inbox.ignore")} <AltArrowDownIcon /></Button>
					</DropdownMenuTrigger>
					<DropdownMenuContent className="w-64 max-w-[calc(100vw-1rem)]">
						<DropdownMenuItem disabled={status === "ignored" && !conditional} onSelect={() => update.mutate({ status: "ignored" })}>{t("issues.triage.indefinitely")}</DropdownMenuItem>
						<DropdownMenuSeparator />
						{[{ hours: 1, label: "hour" }, { hours: 24, label: "day" }, { hours: 168, label: "week" }].map(({ hours, label }) => (
							<DropdownMenuItem key={hours} onSelect={() => update.mutate({ status: "ignored", ignoreUntil: new Date(Date.now() + hours * 3_600_000).toISOString() })}>{t(`issues.triage.${label}`)}</DropdownMenuItem>
						))}
						<DropdownMenuItem onSelect={() => { update.reset(); setMode("snooze"); }}>{t("triage.snooze")}</DropdownMenuItem>
						<p className="p-1.5 text-xs text-muted-foreground">{t("issues.triage.ignoreHint")}</p>
					</DropdownMenuContent>
				</DropdownMenu>
			</div>
			{summary && <p role="status" className="max-w-prose text-xs wrap-anywhere text-muted-foreground">{summary}</p>}
			{!mode && <ErrorAlert error={update.error} />}
			<Dialog open={Boolean(mode)} onOpenChange={open => { if (!open) close(); }}>
				<DialogContent className="max-h-[90dvh] overflow-y-auto" showCloseButton={!update.isPending}>
					<DialogHeader>
						<DialogTitle>{t(snooze ? "triage.snooze" : "triage.target")}</DialogTitle>
						<DialogDescription>{t(snooze ? "triage.snoozeHint" : "triage.releaseHint")}</DialogDescription>
					</DialogHeader>
					<form className="min-w-0 space-y-4" onChange={() => setValidation("")} onSubmit={event => {
						event.preventDefault();
						submit(new FormData(event.currentTarget));
					}}>
						{snooze ? <fieldset disabled={update.isPending} className="grid min-w-0 gap-3 sm:grid-cols-2">
							<Field className="sm:col-span-2">
								<FieldLabel htmlFor="until">{t("triage.until")}</FieldLabel>
								<Input id="until" type="datetime-local" name="until" step={1} defaultValue={localDeadline} />
							</Field>
							<Field>
								<FieldLabel htmlFor="events-limit">{t("triage.events")}</FieldLabel>
								<Input id="events-limit" type="number" min={1} max={10000} name="events" defaultValue={details.ignoreCount} />
							</Field>
							<Field>
								<FieldLabel htmlFor="users-limit">{t("triage.users")}</FieldLabel>
								<Input id="users-limit" type="number" min={1} max={10000} name="users" defaultValue={details.ignoreUserCount} />
							</Field>
						</fieldset> : <Field>
							<FieldLabel htmlFor="target">{t(mode === "commit" ? "triage.ref" : "triage.version")}</FieldLabel>
							<Input id="target" name="target" list="release-choices" required maxLength={1024} disabled={update.isPending} />
							<datalist id="release-choices">{Array.from(choices).map(value => <option key={value} value={value} />)}</datalist>
							{releases.isPending && <span role="status">{t("common.loading")}</span>}
							{releases.isSuccess && !choices.size && <span className="text-xs text-muted-foreground">{t("triage.noRelease")}</span>}
							{releases.error && <><ErrorAlert error={releases.error} /><Button type="button" variant="outline" onClick={() => releases.refetch()}>{t("common.retry")}</Button></>}
						</Field>}
						{validation && <p role="alert" className="text-sm text-destructive">{t(validation)}</p>}
						<ErrorAlert error={update.error instanceof ApiError && update.error.code === "invalid_resolution" ? t("triage.invalid") : update.error} />
						<DialogFooter>
							<Button type="button" variant="outline" onClick={close} disabled={update.isPending}>{t("common.cancel")}</Button>
							<Button type="submit" disabled={update.isPending}>{t(update.isPending ? "common.loading" : "triage.apply")}</Button>
						</DialogFooter>
					</form>
				</DialogContent>
			</Dialog>
		</div>
	);
}
