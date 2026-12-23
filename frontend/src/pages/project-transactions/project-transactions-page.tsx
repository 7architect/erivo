import { useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { statsPeriods, type StatsPeriod } from "@/entities/dashboard";
import { transactionSummaryQuery, transactionsQuery, type Transaction } from "@/entities/transaction";
import { CursorPagination } from "@/components/cursor-pagination";
import { DataTable } from "@/components/data-table";
import { DistributionBars } from "@/components/distribution-bars";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { OptionPicker } from "@/components/option-picker";
import { PeriodSelect } from "@/components/period-select";
import { RelativeTime } from "@/components/relative-time";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { ToggleGroup, ToggleGroupItem } from "@/shared/ui/toggle-group";
import { Skeleton } from "@/shared/ui/skeleton";
import { PerformanceIssues } from "./performance-issues";

type Row = Transaction & { id: string };

export function ProjectTransactionsPage() {
	const { org = "", project = "" } = useParams();
	const { t } = useTranslation();
	const format = useFormatters();
	const { params, apply, cursorHref } = useUrlFilters();
	const requested = params.get("period") as StatsPeriod | null;
	const period = requested && statsPeriods.includes(requested) ? requested : "24h";
	const name = params.get("name") ?? undefined;
	const groupBy = params.get("rank") === "count" ? "count" : "p95";
	const summary = useQuery(transactionSummaryQuery(org, project, period));
	const list = useQuery(transactionsQuery(org, project, period, name, params.get("cursor") ?? undefined));

	const columns: ColumnDef<Row, unknown>[] = [
		{
			accessorKey: "name",
			header: t("transactions.columns.name"),
			cell: ({ row }) => <Link className="block max-w-96 truncate font-medium hover:text-primary hover:underline" to={`/o/${org}/p/${project}/transactions/${encodeURIComponent(row.original.id)}`}>{row.original.name}</Link>,
		},
		{ accessorKey: "op", header: t("transactions.columns.op"), cell: ({ row }) => row.original.op ?? "—" },
		{ accessorKey: "status", header: t("transactions.columns.status"), cell: ({ row }) => row.original.status ?? "—" },
		{ accessorKey: "durationMs", header: t("transactions.columns.duration"), cell: ({ row }) => format.duration(row.original.durationMs) },
		{ accessorKey: "startedAt", header: t("transactions.columns.started"), cell: ({ row }) => <RelativeTime value={row.original.startedAt} /> },
	];

	const s = summary.data;
	const operations = (s?.by_name ?? []).slice().sort((left, right) => groupBy === "p95"
		? (right.p95_ms ?? 0) - (left.p95_ms ?? 0)
		: right.count - left.count).slice(0, 6);

	return (
		<div className="space-y-6">
			<PageHeader
				title={t("transactions.title")}
				description={t("transactions.description")}
				actions={<PeriodSelect value={period} options={statsPeriods} onValueChange={(period) => apply({ period, name: null })} />}
			/>
			<ErrorAlert error={summary.error ?? list.error} />
			<dl className="grid grid-cols-2 gap-3 border-y py-3 sm:grid-cols-5">
				{[
					[t("transactions.summary.count"), s ? format.number(s.count) : "—"],
					["p50", format.duration(s?.p50_ms)],
					["p95", format.duration(s?.p95_ms)],
					["p99", format.duration(s?.p99_ms)],
					[t("transactions.summary.errorRate"), s ? format.percent(s.error_rate) : "—"],
				].map(([label, value]) => (
					<div key={label} className="max-sm:first:col-span-2">
						<dt className="text-xs text-muted-foreground">{label}</dt>
						<dd className="text-lg font-semibold tabular-nums">{value}</dd>
					</div>
				))}
			</dl>
			<PerformanceIssues key={`${org}/${project}`} org={org} project={project} />
			<Card>
				<CardHeader className="flex flex-wrap items-center justify-between gap-2">
					<CardTitle>{t("transactions.byName")}</CardTitle>
					<ToggleGroup type="single" size="sm" variant="outline" spacing={0} value={groupBy} aria-label={t("transactions.byName")} onValueChange={(value) => {
						if (value) apply({ rank: value === "count" ? value : null, cursor: params.get("cursor") });
					}}>
						<ToggleGroupItem value="p95">{t("transactions.latencyP95")}</ToggleGroupItem>
						<ToggleGroupItem value="count">{t("transactions.summary.count")}</ToggleGroupItem>
					</ToggleGroup>
				</CardHeader>
				<CardContent>
					{summary.isPending ? <Skeleton className="h-40" /> : operations.length ? <DistributionBars items={operations.map((item) => {
						const href = new URLSearchParams(params);
						href.delete("cursor");
						if (name === item.name) href.delete("name"); else href.set("name", item.name);
						return {
							key: item.name,
							label: item.name,
							value: groupBy === "p95" ? item.p95_ms ?? 0 : item.count,
							formatted: groupBy === "p95" ? format.duration(item.p95_ms) : format.number(item.count),
							to: `?${href}#transaction-results`,
							color: groupBy === "p95" ? "var(--chart-3)" : "var(--chart-1)",
							current: name === item.name,
						};
					})} /> : <p className="text-sm text-muted-foreground">{t("transactions.empty")}</p>}
				</CardContent>
			</Card>
			<div id="transaction-results" className="flex flex-wrap items-center justify-between gap-2">
				<h2 className="text-sm font-semibold">{t("transactions.recent")}</h2>
				<OptionPicker label={t("transactions.columns.name")} placeholder={t("transactions.allNames")} items={(s?.by_name ?? []).map(({ name }) => ({ value: name, label: name }))} values={name ? [name] : []} onChange={([name]) => apply({ name })} />
			</div>
			<DataTable
				columns={columns}
				data={(list.data?.items ?? []).map((item) => ({ ...item, id: item.id }))}
				isLoading={list.isPending}
				emptyMessage={t("transactions.empty")}
				error={list.error}
				onRetry={() => void list.refetch()}
			/>
			<CursorPagination previous={list.data?.previous} next={list.data?.next} count={list.data?.items.length} href={cursorHref} />
			<p className="text-xs text-muted-foreground">
				<Link to={`/o/${org}/p/${project}/metrics`} className="underline">{t("projects.tabs.metrics")}</Link>
			</p>
		</div>
	);
}
