import { useMutation, useQueries } from "@tanstack/react-query";
import type { CellContext, ColumnDef } from "@tanstack/react-table";
import { CheckCircleIcon } from "@solar-icons/react/linear/check-circle";
import { CloseCircleIcon } from "@solar-icons/react/linear/close-circle";
import { MenuDotsIcon } from "@solar-icons/react/linear/menu-dots";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useLocation, useNavigate } from "react-router";
import { toast } from "sonner";
import { useInvalidateIssues } from "@/blocks/issue-actions";
import { useIsMobile } from "@/shared/hooks/use-mobile";
import { Popover, PopoverContent, PopoverTrigger } from "@/shared/ui/popover";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { DataTable } from "@/components/data-table";
import { IssueActivity, IssueAssignee, IssuePriority, IssueSource, IssueStatusBadge } from "@/components/issue-cells";
import { ErrorAlert } from "@/components/error-alert";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { IssueConditions } from "./issue-conditions";
import { OptionPicker, type PickerItem } from "@/components/option-picker";
import { RelativeTime } from "@/components/relative-time";
import { StatusBadge, type Tone } from "@/components/status-badge";
import { issueApi, type Issue, type IssueUpdate } from "@/entities/issue";
import type { Member } from "@/entities/organization";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Checkbox } from "@/shared/ui/checkbox";
import { Button } from "@/shared/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuSub, DropdownMenuSubContent, DropdownMenuSubTrigger, DropdownMenuTrigger } from "@/shared/ui/dropdown-menu";

const levelTone: Record<string, Tone> = { fatal: "danger", error: "danger", warning: "warning", info: "info", debug: "neutral" };
const priorities = ["high", "medium", "low"] as const;
const actions = [
	{ status: "resolved", label: "issues.inbox.resolve" },
	{ status: "ignored", label: "issues.inbox.ignore" },
	{ status: "unresolved", label: "issues.inbox.reopen" },
] as const;

type IssueTableProps = {
	org: string;
	rows: Issue[];
	members: Member[];
	teams: PickerItem[];
	userId?: number;
	isLoading: boolean;
	error: unknown;
	onRetry: () => void;
};

export function IssueTable({ org, rows, members, teams, userId, isLoading, error, onRetry }: IssueTableProps) {
	const { t } = useTranslation();
	const navigate = useNavigate();
	const mobile = useIsMobile();
	const [moreOpen, setMoreOpen] = useState(false);
	const location = useLocation();
	const invalidate = useInvalidateIssues(org);
	const anchor = useRef<string | null>(null);
	const [selection, setSelection] = useState<string[]>([]);
	const [mergeTarget, setMergeTarget] = useState("");
	const selected = selection.filter((id) => rows.some((item) => item.id === id));
	const selectedRows = rows.filter((item) => selected.includes(item.id));
	const [conditions, setConditions] = useState<Issue[]>([]);
	const projects = new Map(selectedRows.map(row => [row.project.slug, row.project.id]));
	const projectTeams = useQueries({ queries: Array.from(projects, ([project, id]) => ({
		queryKey: ["teams", org, "project", Number(id), project],
		queryFn: () => unwrap(apiClient.GET("/api/0/projects/{org}/{project}/teams/", { params: { path: { org, project } } })),
	})) });
	const commonTeams = (projectTeams[0]?.data?.teams ?? []).filter(team =>
		projectTeams.every(result => result.data?.teams.some(item => item.id === team.id)));
	const failedTeams = projectTeams.find(result => result.error);
	const canMerge = selectedRows.length > 1 && selectedRows.every((item) => item.project.id === selectedRows[0].project.id);
	const target = selectedRows.find((row) => row.id === mergeTarget) ?? selectedRows.find((row) => row.id === selected[0]);
	const backTo = location.pathname + location.search;

	function select(ids: string[], last: string | null = null) {
		anchor.current = last;
		setSelection(ids);
		setMoreOpen(false);
		if (!ids.includes(mergeTarget)) setMergeTarget("");
		if (update.isError) update.reset();
	}

	function finish() {
		setConditions([]);
		select([]);
		toast.success(t("common.updated"));
		return invalidate();
	}

	const update = useMutation({
		mutationFn: ({ ids, body }: { ids: string[]; body: IssueUpdate }) => issueApi.bulkUpdate(org, ids.map(Number), body),
		onSuccess: finish,
	});
	const remove = useMutation({
		mutationFn: () => issueApi.bulkRemove(org, selected.map(Number)),
		onSuccess: finish,
	});
	const merge = useMutation({
		mutationFn: (id: string) => issueApi.merge(org, {
			target: Number(id),
			sources: selected.filter((source) => source !== id).map(Number),
		}),
		onSuccess: finish,
	});
	const busy = update.isPending || remove.isPending || merge.isPending;
	const columns = useIssueColumns(members, teams, userId, busy || selected.length > 0,
		(id, body) => update.mutate({ ids: [id], body }), issue => { update.reset(); setConditions([issue]); });

	const selectionColumn: ColumnDef<Issue> = {
		id: "select",
		meta: { className: "w-12" },
		header: () => (
			<Checkbox
				aria-label={t("common.selectPage")}
				disabled={busy || !rows.length}
				checked={selected.length > 0 && (selected.length === rows.length || "indeterminate")}
				onCheckedChange={(checked) => select(checked ? rows.map((row) => row.id) : [])}
			/>
		),
		cell: ({ row }) => (
			<Checkbox
				aria-label={`${t("common.select")} ${row.original.shortId}`}
				disabled={busy}
				checked={row.getIsSelected()}
				onClick={(event) => {
					const start = event.shiftKey ? rows.findIndex((item) => item.id === anchor.current) : -1;
					const range = start < 0 ? [row.original] : rows.slice(Math.min(start, row.index), Math.max(start, row.index) + 1);
					const next = new Set(selected);
					for (const item of range) {
						if (row.getIsSelected()) next.delete(item.id);
						else next.add(item.id);
					}
					select([...next], row.original.id);
				}}
			/>
		),
	};

	const bulkFields = selected.length > 0 && <>
			<OptionPicker
				label={t("issues.columns.assignee")}
				placeholder={t("issues.inbox.assign")}
				items={[
					{ value: "none", label: t("issues.inbox.unassign") },
					...commonTeams.map(team => ({ value: `team:${team.id}`, label: t("triage.team", { name: team.slug }) })),
					...members.map((member) => ({ value: `user:${member.id}`, label: member.email })),
				]}
				values={[]}
				disabled={busy}
				allowClear={false}
				onChange={([value]) => update.mutate({ ids: selected, body: { assignedTo: value === "none" ? null : value } })}
			/>
			{failedTeams ? <Button variant="ghost" size="sm" onClick={() => failedTeams.refetch()}>{t("triage.teamsError")} · {t("common.retry")}</Button>
				: projectTeams.some(result => result.isPending) ? <span role="status" className="text-xs">{t("common.loading")}</span>
				: !commonTeams.length && teams.length > 0 && <span className="text-xs text-muted-foreground">{t("triage.noTeams")}</span>}
			<DropdownMenu>
				<DropdownMenuTrigger asChild><Button size="sm" variant="outline" disabled={busy}>{t("issues.fields.priority")}</Button></DropdownMenuTrigger>
				<DropdownMenuContent>
					{priorities.map(priority => <DropdownMenuItem key={priority} disabled={selectedRows.every(row => row.priority === priority)}
						onSelect={() => update.mutate({ ids: selected, body: { priority } })}><IssuePriority priority={priority} /></DropdownMenuItem>)}
				</DropdownMenuContent>
			</DropdownMenu>
	</>;
	return (
		<div className="@container">
			{selected.length > 0 && (
				<div className="[@media(min-height:36rem)]:sticky top-(--header-height) z-10 flex flex-wrap items-center gap-2 border-y bg-card py-2 [&_button]:max-w-full" role="group" aria-label={t("issues.inbox.selectedOnPage", { count: selected.length })}>
					<span role="status" className="text-xs font-medium tabular-nums sm:text-sm">{t("issues.inbox.selectedOnPage", { count: selected.length })}</span>
					<Button size="icon-sm" variant="ghost" disabled={busy} aria-label={t("issues.inbox.deselect")} title={t("issues.inbox.deselect")} onClick={() => select([])}><CloseCircleIcon /></Button>
					<Button size="sm" disabled={busy || selectedRows.every(row => row.status === "resolved" && !Object.keys(row.statusDetails).length)}
						onClick={() => update.mutate({ ids: selected, body: { status: "resolved" } })}>{t("issues.inbox.resolve")}</Button>
					{!mobile && bulkFields}
					<Popover open={moreOpen} onOpenChange={setMoreOpen}>
						<PopoverTrigger asChild>
							<Button size="icon-sm" variant="outline" aria-label={t("issues.inbox.more")} disabled={busy}><MenuDotsIcon /></Button>
						</PopoverTrigger>
						<PopoverContent align="end" className="grid max-h-(--radix-popover-content-available-height) w-64 max-w-[90vw] gap-2 overflow-auto p-2 [&_button]:max-w-full">
							{mobile && bulkFields}
							{actions.filter(({ status }) => status !== "resolved").map(({ status, label }) => (
								<Button key={status} size="sm" variant="outline" disabled={busy || selectedRows.every((row) => row.status === status && !Object.keys(row.statusDetails).length)}
									onClick={() => update.mutate({ ids: selected, body: { status } })}>{t(label)}</Button>
							))}
							<Button size="sm" variant="outline" disabled={busy} onClick={() => { setMoreOpen(false); update.reset(); setConditions(selectedRows); }}>{t("triage.conditions")}</Button>
							{canMerge && target && (
								<>
									<OptionPicker
										label={t("issues.mergeTarget")}
										placeholder={t("issues.mergeTarget")}
										items={selectedRows.map((item) => ({ value: item.id, label: item.shortId }))}
										values={[target.id]}
										onChange={([id]) => setMergeTarget(id)}
										disabled={busy}
										allowClear={false}
									/>
									<ConfirmDialog
										key={`${target.id}:${selected.join()}`}
										trigger={<Button size="sm" variant="outline" disabled={busy}>{t("issues.merge")}</Button>}
										title={t("issues.mergeTitle")}
										description={t("issues.inbox.mergeInto", { id: target.shortId })}
										confirmLabel={t("issues.merge")}
										pending={merge.isPending}
										onConfirm={() => merge.mutateAsync(target.id)}
									/>
								</>
							)}
							{selected.length > 1 && !canMerge && <span className="text-xs text-muted-foreground">{t("issues.inbox.sameProject")}</span>}
							<ConfirmDialog
								key={selected.join()}
								trigger={<Button size="sm" variant="destructive" disabled={busy}>{t("common.delete")}</Button>}
								title={t("issues.deleteTitle", { count: selected.length })}
								description={t("issues.deleteDescription")}
								pending={remove.isPending}
								onConfirm={() => remove.mutateAsync()}
							/>
						</PopoverContent>
					</Popover>
				</div>
			)}
			{conditions.length > 0 ? <IssueConditions org={org} issues={conditions} pending={update.isPending} error={update.error}
				close={() => { update.reset(); setConditions([]); }}
				save={body => update.mutate({ ids: conditions.map(issue => issue.id), body })} />
				: <ErrorAlert error={update.error ?? (rows.length ? error : null)} />}
			<div className="[&_table]:table-fixed [&_td]:py-3 [&_tr]:scroll-mt-52">
				<DataTable
					columns={[selectionColumn, ...columns]}
					data={rows}
					isLoading={isLoading}
					error={error}
					onRetry={onRetry}
					selectedIds={selected}
					onRowClick={(row) => {
						rememberIssue(row.id);
						navigate(`/o/${org}/issues/${row.id}`, { state: { from: backTo } });
					}}
				/>
			</div>
		</div>
	);
}

function rememberIssue(id: string) {
	window.history.replaceState({ ...window.history.state, focusedIssue: id }, "");
}

function IssueTitle({ row: { original: issue } }: CellContext<Issue, unknown>) {
	const { t } = useTranslation();
	const format = useFormatters();
	const location = useLocation();
	return (
		<div className="space-y-1 whitespace-normal">
			<Link
				to={issue.id}
				state={{ from: location.pathname + location.search }}
				id={`issue-link-${issue.id}`}
				onClick={event => {
					if (!event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) rememberIssue(issue.id);
				}}
				title={issue.title}
				className="line-clamp-2 rounded-sm text-sm leading-5 font-semibold whitespace-normal wrap-anywhere hover:text-primary hover:underline focus-visible:ring-2 focus-visible:ring-ring"
			>
				{issue.title}
			</Link>
			<IssueSource issue={issue} />
			<div className="flex flex-wrap gap-x-3 text-xs text-muted-foreground tabular-nums @2xl:hidden">
				<span>{t("issues.columns.events")}: <b className="text-foreground">{format.number(Number(issue.count))}</b></span>
				<span>{t("issues.columns.users")}: {format.number(issue.userCount)}</span>
				<RelativeTime value={issue.lastSeen} />
			</div>
		</div>
	);
}

function useIssueColumns(
	members: Member[], teams: PickerItem[], userId: number | undefined,
	disabled: boolean, update: (id: string, body: IssueUpdate) => void, conditions: (issue: Issue) => void,
): ColumnDef<Issue>[] {
	const { t } = useTranslation();
	const format = useFormatters();
	const now = Date.now();
	function conditionLabel(details: Issue["statusDetails"]) {
		return [
			details.resolveInNextRelease && t("issues.triage.nextRelease"),
			details.resolveInRelease,
			details.resolveInCommit,
			details.ignoreUntil && t("issues.triage.until", { date: format.dateTime(details.ignoreUntil) }),
			details.ignoreCount && `${t("triage.events")}: ${format.number(details.ignoreCount)}`,
			details.ignoreUserCount && `${t("triage.users")}: ${format.number(details.ignoreUserCount)}`,
		].filter(Boolean).join(" · ");
	}
	const assignee = (issue: Issue) => {
		const id = issue.assignedTo?.id;
		if (issue.assignedTo?.type === "team") return teams.find(team => team.value === `team:${id}`)?.label ?? t("triage.team", { name: id });
		return id ? members.find((member) => String(member.id) === id)?.email ?? id : t("issues.unassigned");
	};

	return [
		{
			accessorKey: "title",
			header: t("issues.columns.issue"),
			cell: IssueTitle,
		},
		{
			accessorKey: "priority", header: t("issues.fields.priority"),
			meta: { className: "hidden @3xl:table-cell w-24" },
			cell: ({ row }) => <IssuePriority priority={row.original.priority} />,
		},
		{
			accessorKey: "status", header: t("issues.columns.status"),
			meta: { className: "hidden @3xl:table-cell w-28 whitespace-normal" },
			cell: ({ row }) => <IssueStatusBadge status={row.original.status} />,
		},
		{
			id: "activity",
			header: t("issues.activity24h"),
			meta: { className: "hidden @5xl:table-cell w-32" },
			cell: ({ row }) => <IssueActivity issue={row.original} now={now} />,
		},
		{
			accessorKey: "count", header: t("issues.columns.events"),
			meta: { className: "hidden @2xl:table-cell w-20 text-right tabular-nums" },
			cell: ({ row }) => <p className="truncate font-semibold" title={row.original.count}>{format.number(Number(row.original.count))}</p>,
		},
		{
			accessorKey: "userCount", header: t("issues.columns.users"),
			meta: { className: "hidden @2xl:table-cell w-26 text-right tabular-nums" },
			cell: ({ row }) => format.number(row.original.userCount),
		},
		{
			accessorKey: "lastSeen", header: t("issues.columns.lastSeen"),
			meta: { className: "hidden @2xl:table-cell w-32 text-right text-xs text-muted-foreground [&_time]:whitespace-normal" },
			cell: ({ row }) => <RelativeTime value={row.original.lastSeen} />,
		},
		{
			id: "assignee", header: t("issues.columns.assignee"),
			meta: { className: "hidden @min-[70rem]:table-cell w-32" },
			cell: ({ row }) => <IssueAssignee assignedTo={row.original.assignedTo} label={assignee(row.original)} />,
		},
		{
			id: "actions",
			meta: { className: "w-14 @2xl:w-22" },
			cell: ({ row: { original: issue } }) => (
				<div className="flex justify-end" onClick={(event) => event.stopPropagation()}>
					{issue.status === "unresolved" && (
						<Button size="icon" variant="ghost" className="hidden text-muted-foreground hover:text-success @2xl:inline-flex"
							title={t("issues.inbox.resolve")} aria-label={`${t("issues.inbox.resolve")} ${issue.shortId}`} disabled={disabled}
							onClick={() => update(issue.id, { status: "resolved" })}><CheckCircleIcon /></Button>
					)}
					<DropdownMenu>
						<DropdownMenuTrigger asChild>
							<Button size="icon" variant="ghost" aria-label={t("issues.inbox.actions", { id: issue.shortId })} disabled={disabled}><MenuDotsIcon /></Button>
						</DropdownMenuTrigger>
						<DropdownMenuContent align="end">
							<div className="max-w-64 space-y-1 px-2 py-1 text-xs wrap-anywhere text-muted-foreground">
								<StatusBadge tone={levelTone[issue.level] ?? "neutral"}>{issue.level}</StatusBadge>
								<p className="@3xl:hidden">{t(`triage.${issue.priority}`)} · {t(`issues.inbox.status.${issue.status}`, { defaultValue: issue.status })}</p>
								<p>{assignee(issue)}</p>
								{Object.keys(issue.statusDetails).length > 0 && <p>{conditionLabel(issue.statusDetails)}</p>}
							</div>
							<DropdownMenuSeparator />
							{actions.filter(({ status }) => status !== issue.status).map(({ status, label }) => (
								<DropdownMenuItem key={status} onSelect={() => update(issue.id, { status })}>{t(label)}</DropdownMenuItem>
							))}
							<DropdownMenuItem onSelect={() => conditions(issue)}>{t("triage.conditions")}</DropdownMenuItem>
							<DropdownMenuSub>
								<DropdownMenuSubTrigger>{t("issues.fields.priority")}</DropdownMenuSubTrigger>
								<DropdownMenuSubContent>
									{priorities.map(priority => <DropdownMenuItem key={priority} disabled={issue.priority === priority}
										onSelect={() => update(issue.id, { priority })}><IssuePriority priority={priority} /></DropdownMenuItem>)}
								</DropdownMenuSubContent>
							</DropdownMenuSub>
							{(userId || issue.assignedTo) && <DropdownMenuSeparator />}
							{userId && (issue.assignedTo?.type === "team" || issue.assignedTo?.id !== String(userId)) && (
								<DropdownMenuItem onSelect={() => update(issue.id, { assignedTo: `user:${userId}` })}>{t("issues.inbox.assignMe")}</DropdownMenuItem>
							)}
							{issue.assignedTo && <DropdownMenuItem onSelect={() => update(issue.id, { assignedTo: null })}>{t("issues.inbox.unassign")}</DropdownMenuItem>}
						</DropdownMenuContent>
					</DropdownMenu>
				</div>
			),
		},
	];
}
