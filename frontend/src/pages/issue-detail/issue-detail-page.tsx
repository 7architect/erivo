import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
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
import { EventDiff } from "./event-diff";
import { EventInspector, tagQuery } from "./event-inspector";
import { OptionPicker } from "@/components/option-picker";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import type { IssueStatus } from "@/entities/issue";
import { PageHeader } from "@/components/page-header";
import { RelativeTime } from "@/components/relative-time";
import { TimeSeriesChart } from "@/components/time-series-chart";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Field, FieldGroup, FieldLabel } from "@/shared/ui/field";
import { Skeleton } from "@/shared/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import { Textarea } from "@/shared/ui/textarea";


export function IssueDetailPage() {
	const { org = "", issueId = "" } = useParams();
	const { t } = useTranslation();
	const navigate = useNavigate();
	const format = useFormatters();
	const location = useLocation();
	const { params, apply } = useUrlFilters();
	const fallback = `/o/${org}/issues`;
	const from = (location.state as { from?: string } | null)?.from;
	const backTo = from === fallback || from?.startsWith(fallback + "?") ? from : fallback;
	const issue = useQuery(issueQuery(org, issueId));
	const stats = useQuery(issueStatsQuery(issueId));
	const events = useQuery(issueEventsQuery(org, issueId));
	const latestId = params.get("event") ?? events.data?.[0]?.id;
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

	return (
		<div className="space-y-6">
			{issue.isPending && <Skeleton className="h-20 w-full" />}
			<ErrorAlert error={issue.error} />
			{data && (
				<>
					<PageHeader
						title={data.title}
						description={`${data.shortId} · ${data.culprit} · ${data.level} · ${data.project.name}`}
						actions={
							<>
							<Button asChild variant="outline" size="sm"><Link to={backTo}>{t("issues.backToList")}</Link></Button>
							<ConfirmDialog
								trigger={<Button variant="destructive" size="sm">{t("issues.delete")}</Button>}
								title={t("issues.deleteOneTitle")}
								description={t("issues.deleteDescription")}
								pending={remove.isPending}
								onConfirm={() => remove.mutateAsync()}
							/>
							</>
						}
					/>
					<Card>
						<CardContent className="flex flex-wrap items-center justify-between gap-4">
							<IssueStatusButtons org={org} issueId={issueId} status={data.status as IssueStatus} />
							<IssueAssigneeSelect org={org} issueId={issueId} assignedTo={data.assignedTo?.id} />
						</CardContent>
					</Card>
					<div className="grid gap-4 md:grid-cols-4">
						<Card size="sm">
							<CardHeader><CardTitle className="text-sm text-muted-foreground">{t("issues.columns.events")}</CardTitle></CardHeader>
							<CardContent className="text-2xl tabular-nums">{format.number(Number(data.count))}</CardContent>
						</Card>
						<Card size="sm">
							<CardHeader><CardTitle className="text-sm text-muted-foreground">{t("issues.columns.users")}</CardTitle></CardHeader>
							<CardContent className="text-2xl tabular-nums">{format.number(data.userCount)}</CardContent>
						</Card>
						<Card size="sm">
							<CardHeader><CardTitle className="text-sm text-muted-foreground">{t("issues.detail.firstSeen")}</CardTitle></CardHeader>
							<CardContent><RelativeTime value={data.firstSeen} /></CardContent>
						</Card>
						<Card size="sm">
							<CardHeader><CardTitle className="text-sm text-muted-foreground">{t("issues.detail.lastSeen")}</CardTitle></CardHeader>
							<CardContent><RelativeTime value={data.lastSeen} /></CardContent>
						</Card>
					</div>
				</>
			)}
			<ErrorAlert error={remove.error} />

			{data && (
				<Tabs value={["events", "tags", "comments", "reports"].includes(params.get("tab") ?? "") ? params.get("tab")! : "details"} onValueChange={(tab) => apply({ tab: tab === "details" ? null : tab })}>
					<TabsList className="h-auto max-w-full flex-wrap">
						<TabsTrigger value="details">{t("issues.tabs.details")}</TabsTrigger>
						<TabsTrigger value="events">{t("issues.tabs.events")}</TabsTrigger>
						<TabsTrigger value="tags">{t("issues.tabs.tags")}</TabsTrigger>
						<TabsTrigger value="comments">{t("issues.tabs.comments")}</TabsTrigger>
						<TabsTrigger value="reports">{t("issues.tabs.reports")}</TabsTrigger>
					</TabsList>
					<TabsContent value="details" className="space-y-4">
						<Card size="sm">
							<CardHeader><CardTitle>{t("issues.detail.frequency")}</CardTitle></CardHeader>
							<CardContent>
								{stats.isPending ? <Skeleton className="h-36" />
									: stats.error ? <ErrorAlert error={stats.error} />
									: <TimeSeriesChart data={hourlyActivity(stats.data ?? [])} label={t("issues.columns.events")} className="h-40" variant="bars" explore />}
							</CardContent>
						</Card>
						<div className="flex flex-wrap items-center justify-between gap-2">
							<h2 className="text-sm font-semibold">{t("issues.detail.selectedEvent")}</h2>
							{Boolean(events.data?.length) && <div className="flex flex-wrap items-center gap-1">
								<Button type="button" size="icon-sm" variant="outline" aria-label={t("issues.detail.newerEvent")} title={t("issues.detail.newerEvent")} disabled={!newer} onClick={() => apply({ event: newer })}><AltArrowLeftIcon /></Button>
								<OptionPicker label={t("issues.detail.selectedEvent")} placeholder={t("issues.detail.latestEvent")} items={(events.data ?? []).map((event) => ({ value: event.id, label: format.dateTime(event.dateCreated) + " · " + event.id.slice(0, 8) }))} values={params.get("event") ? [params.get("event")!] : []} onChange={([event]) => apply({ event })} />
								<Button type="button" size="icon-sm" variant="outline" aria-label={t("issues.detail.olderEvent")} title={t("issues.detail.olderEvent")} disabled={!older} onClick={() => apply({ event: older })}><AltArrowRightIcon /></Button>
							</div>}
						</div>
						{events.isPending || (latestId && latest.isPending) ? <Skeleton className="h-40" /> : null}
						<ErrorAlert error={events.error ?? latest.error} />
						{latest.data && latestId && (
							<>
								<EventDiff org={org} issueId={issueId} selected={latest.data} events={events.data ?? []} />
								<EventInspector key={latestId} event={latest.data} project={data.project.slug} org={org} eventId={String(latest.data.id)} />
							</>
						)}
						{!latestId && !events.isPending && !events.error && <EmptyState title={t("issues.detail.noEvents")} description={t("issues.detail.noStoredEvents")} />}

					</TabsContent>
					<TabsContent value="events">
						<EventsTable events={events.data ?? []} loading={events.isPending} error={events.error} onSelect={(event) => apply({ event, tab: null })} />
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

function EventsTable({ events, loading, error, onSelect }: { events: IssueEvent[]; loading: boolean; error: unknown; onSelect: (event: string) => void }) {
	const { t } = useTranslation();
	const rows = events.map((event) => ({ ...event, id: event.id }));
	const columns: ColumnDef<(typeof rows)[number], unknown>[] = [
		{ accessorKey: "eventID", header: "Event ID", cell: ({ row }) => <Button variant="link" size="xs" className="font-mono" onClick={() => onSelect(row.original.eventID)}>{row.original.eventID.slice(0, 12)}</Button> },
		{ accessorKey: "title", header: t("issues.columns.issue") },
		{ accessorKey: "platform", header: t("issues.events.platform") },
		{ accessorKey: "release", header: t("issues.events.release"), cell: ({ row }) => row.original.release ?? "—" },
		{ accessorKey: "environment", header: t("issues.events.environment"), cell: ({ row }) => row.original.environment ?? "—" },
		{ accessorKey: "dateCreated", header: t("issues.events.time"), cell: ({ row }) => <RelativeTime value={row.original.dateCreated} /> },
	];
	return <DataTable columns={columns} data={rows} isLoading={loading} error={error} emptyMessage={t("issues.detail.noEvents")} />;
}

function TagsSection({ org, issueId }: { org: string; issueId: string }) {
	const { t } = useTranslation();
	const tags = useQuery(issueTagsQuery(org, issueId));
	const [openKey, setOpenKey] = useState<string | null>(null);

	return (
		<Card>
			<CardContent className="space-y-3 pt-6">
				<ErrorAlert error={tags.error} />
				{tags.isPending && <Skeleton className="h-24" />}
				{tags.data?.length === 0 && <p className="text-sm text-muted-foreground">{t("issues.tags.empty")}</p>}
				{tags.data?.map((tag: TagSummary) => (
					<div key={tag.key} className="rounded-lg border p-3">
						<button
							type="button"
							className="flex w-full items-center justify-between text-left text-sm"
							onClick={() => setOpenKey(openKey === tag.key ? null : tag.key)}
						>
							<span className="font-medium">{tag.key}</span>
							<span className="text-muted-foreground">{t("issues.tags.unique", { count: tag.uniqueValues })}</span>
						</button>
						{openKey === tag.key && <TagValues org={org} issueId={issueId} tagKey={tag.key} />}
					</div>
				))}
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
		<ul className="mt-3 space-y-1 text-sm">
			{values.error && <li><ErrorAlert error={values.error} /></li>}
			{values.data?.map((value) => (
				<li key={value.value} className="flex justify-between gap-4">
					<Link className="truncate font-mono text-xs text-primary hover:underline" to={`/o/${org}/issues?${new URLSearchParams({ query: tagQuery(tagKey, value.value) })}`}>{value.value}</Link>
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
						<Textarea id="comment-body" rows={3} {...form.register("body", { required: true })} />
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
						<div className="mb-2 flex items-center justify-between text-xs text-muted-foreground">
							<span className="flex min-w-0 items-center gap-2">
								<UserAvatar email={comment.author} size="sm" />
								<span className="truncate">{comment.author ?? "—"}</span>
							</span>
							<span className="flex items-center gap-3">
								<RelativeTime value={comment.created_at} />
								<ConfirmDialog
									trigger={<button type="button" className="underline">{t("common.delete")}</button>}
									title={t("issues.comments.removeTitle")}
									pending={remove.isPending}
									onConfirm={() => remove.mutateAsync(comment.id)}
								/>
							</span>
						</div>
						<p className="whitespace-pre-wrap text-sm">{comment.body}</p>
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
