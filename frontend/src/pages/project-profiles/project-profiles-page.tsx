import { useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { Badge } from "@/shared/ui/badge";
import { profilesQuery, type ProfileSummary } from "@/entities/profile";
import { CursorPagination } from "@/components/cursor-pagination";
import { PeriodSelect } from "@/components/period-select";
import { statsPeriods } from "@/entities/dashboard";
import { DataTable } from "@/components/data-table";
import { SearchField } from "@/components/search-field";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/shared/ui/button";
import { RelativeTime } from "@/components/relative-time";

const metadataColumn = { className: "w-px text-muted-foreground" };

export function ProjectProfilesPage() {
	const { org = "", project = "" } = useParams();
	const { t } = useTranslation();
	const { params, apply, cursorHref } = useUrlFilters();
	const search = params.get("query") ?? "";
	const profilerId = params.get("profiler_id") ?? undefined;
	const period = statsPeriods.find(value => value === params.get("period")) ?? "all";
	const filters = {
		query: search.trim() || undefined,
		period: period === "all" ? undefined : period,
		cursor: params.get("cursor") ?? undefined,
		profiler_id: profilerId,
	};
	const list = useQuery(profilesQuery(org, project, filters));
	const data = list.data?.items ?? [];

	const columns: ColumnDef<ProfileSummary, unknown>[] = [
		{
			accessorKey: "id",
			header: t("profiles.columns.id"),
			cell: ({ row: { original } }) => (
				<div className="flex flex-col items-start gap-1">
					<Link className="block w-fit max-w-36 truncate font-mono text-xs hover:underline sm:max-w-none" title={original.id} to={`/o/${org}/p/${project}/profiles/${original.id}`}>
						{original.id}
					</Link>
					{original.profiler_id && <Badge variant="secondary" asChild>
						<Link to={`?${new URLSearchParams({ profiler_id: original.profiler_id })}`} title={t("profiles.chunks")}>{t("profiles.continuous")} · {original.profiler_id.slice(0, 8)}</Link>
					</Badge>}
				</div>
			),
		},
		{ accessorKey: "platform", meta: metadataColumn, header: t("projects.columns.platform"), cell: ({ row }) => row.original.platform ?? "—" },
		{ accessorKey: "release", meta: metadataColumn, header: t("issues.events.release"), cell: ({ row }) => row.original.release ?? "—" },
		{ accessorKey: "environment", meta: metadataColumn, header: t("issues.events.environment"), cell: ({ row }) => row.original.environment ?? "—" },
		{ accessorKey: "timestamp", meta: { className: "w-px text-right text-muted-foreground" }, header: t("profiles.columns.time"), cell: ({ row }) => <RelativeTime value={row.original.timestamp} /> },
	];

	return (
		<div className="min-w-0 space-y-4">
			<PageHeader title={t("profiles.title")} description={t("profiles.description")} />
			<div className="flex flex-wrap items-center gap-2">
				<SearchField className="min-w-40 flex-1" maxLength={200} label={t("profiles.search")} value={search} onChange={(query) => apply({ query: query || null }, true)} />
				<PeriodSelect value={period} options={[...statsPeriods, "all"] as const} onValueChange={(period) => apply({ period })} />
			</div>
			{profilerId && <div className="flex flex-wrap items-center gap-2 text-sm">
				<span className="text-muted-foreground">{t("profiles.session")}</span>
				<code className="text-xs break-all">{profilerId}</code>
				<Button size="sm" variant="outline" onClick={() => apply({ profiler_id: null })}>{t("common.clear")}</Button>
			</div>}
			<DataTable
				columns={columns}
				mobileHiddenColumns={["platform", "release", "environment"]}
				emptyAction={(search || period !== "all" || profilerId) ? <Button variant="outline" onClick={() => apply({ query: null, period: null, profiler_id: null })}>{t("common.resetFilters")}</Button> : undefined}
				data={data}
				isLoading={list.isPending}
				error={list.error}
				onRetry={() => void list.refetch()}
				emptyMessage={t("profiles.empty")}
			/>
			<CursorPagination previous={list.data?.previous} next={list.data?.next} count={list.data?.items.length} href={cursorHref} />
		</div>
	);
}
