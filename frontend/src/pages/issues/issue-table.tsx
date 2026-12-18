import { useMutation } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useLocation, useNavigate } from "react-router";
import { toast } from "sonner";
import { useInvalidateIssues } from "@/blocks/issue-actions";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { DataTable } from "@/components/data-table";
import { ErrorAlert } from "@/components/error-alert";
import { OptionPicker } from "@/components/option-picker";
import { Sparkline } from "@/components/overtrue/sparkline";
import { RelativeTime } from "@/components/relative-time";
import { StatusBadge, type Tone } from "@/components/status-badge";
import { issueApi, hourlyActivity, type Issue, type IssueStatus } from "@/entities/issue";
import type { Member } from "@/entities/organization";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Button } from "@/shared/ui/button";

const levelTone: Record<string, Tone> = { fatal: "danger", error: "danger", warning: "warning", info: "info", debug: "neutral" };
const statusTone: Record<string, Tone> = { unresolved: "danger", resolved: "success", ignored: "neutral" };

type IssueTableProps = {
	org: string;
	rows: Issue[];
	members: Member[];
	isLoading: boolean;
	error: unknown;
	onRetry: () => void;
	onClear: () => void;
};

export function IssueTable({ org, rows, members, isLoading, error, onRetry, onClear }: IssueTableProps) {
	const { t } = useTranslation();
	const navigate = useNavigate();
	const location = useLocation();
	const invalidate = useInvalidateIssues(org);
	const selectionKey = location.search;
	const [selection, setSelection] = useState({ key: "", ids: [] as string[] });
	const [mergeTarget, setMergeTarget] = useState("");
	const selected = selection.key === selectionKey
		? selection.ids.filter((id) => rows.some((item) => item.id === id))
		: [];
	const setSelected = (ids: string[]) => setSelection({ key: selectionKey, ids });
	const selectedRows = rows.filter((item) => selected.includes(item.id));
	const canMerge = selectedRows.length > 1 && selectedRows.every((item) => item.project.id === selectedRows[0].project.id);
	const target = selected.includes(mergeTarget) ? mergeTarget : selected[0];
	const backTo = location.pathname + location.search;

	function finishBulkAction() {
		setSelected([]);
		void invalidate();
	}

	const bulk = useMutation({
		mutationFn: (status: IssueStatus) =>
			issueApi.bulkUpdate(org, selected.map(Number), { status }),
		onSuccess: () => {
			finishBulkAction();
			toast.success(t("common.updated"));
		},
	});
	const bulkRemove = useMutation({
		mutationFn: () => issueApi.bulkRemove(org, selected.map(Number)),
		onSuccess: finishBulkAction,
	});
	const merge = useMutation({
		mutationFn: () => issueApi.merge(org, {
			target: Number(target),
			sources: selected.filter((id) => id !== target).map(Number),
		}),
		onSuccess: finishBulkAction,
	});

	const columns = useIssueColumns(org, members, backTo);
	return (
		<>
			{selected.length > 0 && (
				<div className="flex flex-wrap items-center gap-2 rounded-lg border bg-muted/40 p-3">
					<span className="text-sm">{t("issues.selected", { count: selected.length })}</span>
					<Button size="sm" variant="outline" onClick={() => bulk.mutate("resolved")}>{t("issues.status.resolved")}</Button>
					<Button size="sm" variant="outline" onClick={() => bulk.mutate("ignored")}>{t("issues.status.ignored")}</Button>
					<Button size="sm" variant="outline" onClick={() => bulk.mutate("unresolved")}>{t("issues.status.unresolved")}</Button>
					{canMerge && (
						<>
							<OptionPicker
								label={t("issues.mergeTarget")}
								placeholder={t("issues.mergeTarget")}
								items={selectedRows.map((item) => ({ value: item.id, label: item.shortId }))}
								values={target ? [target] : []}
								onChange={([id]) => setMergeTarget(id ?? "")}
								allowClear={false}
							/>
							<ConfirmDialog
								trigger={<Button size="sm" variant="outline">{t("issues.merge")}</Button>}
								title={t("issues.mergeTitle")}
								description={t("issues.mergeDescription")}
								confirmLabel={t("issues.merge")}
								pending={merge.isPending}
								onConfirm={() => merge.mutateAsync()}
							/>
						</>
					)}
					<ConfirmDialog
						trigger={<Button size="sm" variant="destructive">{t("common.delete")}</Button>}
						title={t("issues.deleteTitle", { count: selected.length })}
						description={t("issues.deleteDescription")}
						pending={bulkRemove.isPending}
						onConfirm={() => bulkRemove.mutateAsync()}
					/>
				</div>
			)}
			<ErrorAlert error={bulk.error} />

			<DataTable
				columns={columns}
				data={rows}
				isLoading={isLoading}
				error={error}
				onRetry={onRetry}
				mobileHiddenColumns={["level", "status", "activity", "count", "userCount", "lastSeen", "assignee"]}
				selectedIds={selected}
				onSelectedIdsChange={setSelected}
				onRowClick={(row) => navigate(`/o/${org}/issues/${row.id}`, { state: { from: backTo } })}
				emptyMessage={t("issues.empty")}
				emptyAction={<Button variant="outline" size="sm" onClick={onClear}>{t("issues.clearSearch")}</Button>}
			/>
		</>
	);
}

function useIssueColumns(org: string, members: Member[], backTo: string): ColumnDef<Issue>[] {
	const { t } = useTranslation();
	const format = useFormatters();
	const now = Date.now();
	const issueStatus = (status: string) => (
		<StatusBadge tone={statusTone[status] ?? "neutral"}>
			{t(`issues.status.${status}`, { defaultValue: status })}
		</StatusBadge>
	);

	return [
		{
			accessorKey: "title",
			header: t("issues.columns.issue"),
			cell: ({ row }) => (
				<div className="min-w-0 space-y-0.5">
					<Link
						to={`/o/${org}/issues/${row.original.id}`}
						state={{ from: backTo }}
						title={row.original.title}
						className="line-clamp-2 whitespace-normal break-words font-medium hover:underline"
						onClick={(event) => event.stopPropagation()}
					>
						{row.original.title}
					</Link>
					<p className="truncate text-xs text-muted-foreground" title={row.original.project.name}>
						{row.original.shortId}{row.original.culprit && ` · ${row.original.culprit}`}
					</p>
					<div className="pt-1 sm:hidden">{issueStatus(row.original.status)}</div>
				</div>
			),
		},
		{
			accessorKey: "level",
			header: t("issues.columns.level"),
			cell: ({ row }) => <StatusBadge tone={levelTone[row.original.level] ?? "neutral"}>{row.original.level}</StatusBadge>,
		},
		{
			accessorKey: "status",
			header: t("issues.columns.status"),
			cell: ({ row }) => issueStatus(row.original.status),
		},
		{
			id: "activity",
			header: t("issues.activity24h"),
			cell: ({ row }) => {
				const hours = hourlyActivity(row.original.stats["24h"], now).map(({ value }) => value);
				const total = hours.reduce((sum, count) => sum + count, 0);
				const label = t("issues.activityTotal", { total: format.number(total) });
				return <div className="flex items-center gap-2" title={label}>
					{total > 0
						? <Sparkline data={hours} label={label} color="var(--chart-2)" className="h-6 w-20" endpoint={false} animate={false} />
						: <span className="w-20 text-muted-foreground/60" aria-label={label}>—</span>}
					<span aria-hidden="true" className="text-xs tabular-nums text-muted-foreground">{format.number(total)}</span>
				</div>;
			},
		},
		{ accessorKey: "count", header: t("issues.columns.events"), cell: ({ row }) => format.number(Number(row.original.count)) },
		{ accessorKey: "userCount", header: t("issues.columns.users"), cell: ({ row }) => format.number(row.original.userCount) },
		{ accessorKey: "lastSeen", header: t("issues.columns.lastSeen"), cell: ({ row }) => <RelativeTime value={row.original.lastSeen} /> },
		{
			id: "assignee",
			header: t("issues.columns.assignee"),
			cell: ({ row }) => {
				const id = row.original.assignedTo?.id;
				if (!id) return t("issues.unassigned");
				return members.find((member) => String(member.id) === id)?.email ?? id;
			},
		},
	];
}
