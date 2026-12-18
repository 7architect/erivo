import { useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useTranslation } from "react-i18next";
import { Button } from "@/shared/ui/button";
import { Link, useParams } from "react-router";
import { replaysQuery, type ReplaySummary } from "@/entities/replay";
import { CursorPagination } from "@/components/cursor-pagination";
import { PeriodSelect } from "@/components/period-select";
import { statsPeriods } from "@/entities/dashboard";
import { DataTable } from "@/components/data-table";
import { SearchField } from "@/components/search-field";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { PageHeader } from "@/components/page-header";
import { RelativeTime } from "@/components/relative-time";
import { parseApiDate } from "@/shared/lib/format";
import { useFormatters } from "@/shared/hooks/use-formatters";

type Row = ReplaySummary & { id: string };

export function ProjectReplaysPage() {
	const { org = "", project = "" } = useParams();
	const { t } = useTranslation();
	const format = useFormatters();
	const { params, apply, cursorHref } = useUrlFilters();
	const search = params.get("query") ?? "";
	const period = statsPeriods.find(value => value === params.get("period")) ?? "all";
	const list = useQuery(replaysQuery(org, project, { query: search.trim() || undefined, period: period === "all" ? undefined : period, cursor: params.get("cursor") ?? undefined }));
	const data = list.data?.items ?? [];

	const columns: ColumnDef<Row, unknown>[] = [
		{ accessorKey: "replay_id", header: t("replays.columns.id"), cell: ({ row }) => <Link className="block w-fit max-w-36 truncate font-mono text-xs hover:underline sm:max-w-none" title={row.original.replay_id} to={`/o/${org}/p/${project}/replays/${row.original.replay_id}`}>{row.original.replay_id}</Link> },
		{ accessorKey: "segment_count", header: t("replays.columns.segments"), cell: ({ row }) => format.number(row.original.segment_count) },
		{ accessorKey: "first_seen", header: t("replays.columns.first"), cell: ({ row }) => <RelativeTime value={row.original.first_seen} /> },
		{ id: "duration", header: t("replays.interval"), cell: ({ row }) => row.original.segment_count > 1 ? format.duration(Math.max(0, parseApiDate(row.original.last_seen) - parseApiDate(row.original.first_seen))) : "—" },
		{ accessorKey: "last_seen", header: t("replays.columns.last"), cell: ({ row }) => <RelativeTime value={row.original.last_seen} /> },
	];

	return (
		<div className="min-w-0 space-y-4">
			<PageHeader title={t("replays.title")} description={t("replays.description")} />
			<div className="flex flex-wrap items-center gap-2">
				<SearchField className="min-w-40 flex-1" maxLength={200} label={t("replays.search")} value={search} onChange={(query) => apply({ query: query || null }, true)} />
				<PeriodSelect value={period} options={[...statsPeriods, "all"] as const} onValueChange={(period) => apply({ period })} />
			</div>
			<DataTable
				columns={columns}
				mobileHiddenColumns={["segment_count", "last_seen", "duration"]}
				emptyAction={(search || period !== "all") ? <Button variant="outline" onClick={() => apply({ query: null, period: null })}>{t("common.resetFilters")}</Button> : undefined}
				data={data.map((item) => ({ ...item, id: item.replay_id }))}
				isLoading={list.isPending}
				error={list.error}
				onRetry={() => void list.refetch()}
				emptyMessage={t("replays.empty")}
			/>
			<CursorPagination previous={list.data?.previous} next={list.data?.next} count={list.data?.items.length} href={cursorHref} />
		</div>
	);
}
