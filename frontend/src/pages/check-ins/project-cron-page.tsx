import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { RelativeTime } from "@/components/relative-time";
import { SearchField } from "@/components/search-field";
import { StatusBadge } from "@/components/status-badge";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { unwrap } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { Button } from "@/shared/ui/button";
import { Dialog } from "@/shared/ui/dialog";
import { Empty, EmptyDescription, EmptyTitle } from "@/shared/ui/empty";
import { Item, ItemGroup } from "@/shared/ui/item";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/shared/ui/sheet";
import { Skeleton } from "@/shared/ui/skeleton";
import { CronEditor } from "./cron-editor";

type Monitor = components["schemas"]["CronMonitorOut"];
const collection = "/api/0/projects/{org}/{project}/cron-monitors/";
const detail = "/api/0/projects/{org}/{project}/cron-monitors/{monitor_id}/";

export function ProjectCronPage() {
	const { org = "", project = "" } = useParams();
	const { t } = useTranslation();
	const { params, apply } = useUrlFilters();
	const selected = params.get("monitor");
	const [search, setSearch] = useState("");
	const [editing, setEditing] = useState<Monitor | null>();
	const client = useQueryClient();
	const queryKey = ["cron-monitors", org, project];
	const path = { org, project };
	const monitors = useQuery({
		queryKey,
		queryFn: () => unwrap(apiClient.GET(collection, { params: { path } })),
		refetchInterval: 30_000,
	});
	const current = monitors.data?.find((row) => String(row.id) === selected);
	const filtered = monitors.data?.filter((row) => [row.name, row.slug, row.environment].some((value) =>
		value.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase())));
	const save = useMutation({
		mutationFn: (body: components["schemas"]["CronMonitorIn"]) => editing
			? unwrap(apiClient.PUT(detail, { params: { path: { ...path, monitor_id: editing.id } }, body }))
			: unwrap(apiClient.POST(collection, { params: { path }, body })),
		onSuccess: async () => {
			await client.invalidateQueries({ queryKey });
			setEditing(undefined);
			setSearch("");
		},
	});
	const remove = useMutation({
		mutationFn: (monitor_id: number) => unwrap(apiClient.DELETE(detail, { params: { path: { ...path, monitor_id } } })),
		onSuccess: () => client.invalidateQueries({ queryKey }),
	});
	function edit(monitor: Monitor | null) {
		save.reset();
		setEditing(monitor);
	}

	return (
		<div className="space-y-5">
			<PageHeader className="max-sm:flex-col" title={t("watch.title")} description={t("watch.intro")}
				actions={<Button onClick={() => edit(null)}>{t("uptime.create")}</Button>} />
			<Dialog open={editing !== undefined} onOpenChange={(open) => { if (!open && !save.isPending) setEditing(undefined); }}>
				{editing !== undefined && <CronEditor monitor={editing} pending={save.isPending} error={save.error}
					onSubmit={save.mutate} onCancel={() => setEditing(undefined)} />}
			</Dialog>
			<SearchField className="max-w-sm" label={t("watch.search")} value={search} onChange={setSearch} />
			{monitors.isPending && <Skeleton className="h-28" />}
			{monitors.error && <>
				<ErrorAlert error={monitors.error} />
				<Button variant="outline" onClick={() => void monitors.refetch()}>{t("common.retry")}</Button>
			</>}
			{filtered?.length === 0 && <Empty className="border">
				<EmptyTitle>{t(monitors.data?.length ? "common.noResults" : "watch.empty")}</EmptyTitle>
				{!monitors.data?.length && <EmptyDescription>{t("watch.setup")}</EmptyDescription>}
			</Empty>}
			<ItemGroup className="gap-0 divide-y empty:hidden border-y">
				{filtered?.map((row) => {
					const schedule = row.config?.schedule;
					return (
						<Item key={row.id} role="listitem" className="grid gap-3 rounded-none border-0 px-1 py-3 md:grid-cols-2 xl:grid-cols-[1.4fr_1fr_1fr_auto]">
							<div className="min-w-0 space-y-1">
								<div className="flex flex-wrap items-center gap-2">
									<Button variant="link" className="h-auto max-w-full p-0 text-left whitespace-normal wrap-anywhere" onClick={() => apply({ monitor: String(row.id) })}>{row.name}</Button>
									<StatusBadge tone={!row.is_active ? "neutral" : row.status === "ok" ? "success" : row.status === "error" ? "danger" : "neutral"}>
										{t(!row.is_active ? "watch.paused" : row.status === "unknown" ? "watch.wait" : `monitors.status.${row.status}`)}
									</StatusBadge>
								</div>
								<p className="text-xs wrap-anywhere text-muted-foreground">{row.slug} · {row.environment}</p>
							</div>
							<div className="min-w-0 wrap-anywhere">
								<p className="text-xs text-muted-foreground">{t("watch.schedule")}</p>
								{schedule ? <><code>{schedule.value}</code> {schedule.type === "interval" && t(`watch.${schedule.unit}`)} · {row.config?.timezone}</> : t("watch.none")}
							</div>
							<div className="space-y-1 text-xs">
								<p><span className="text-muted-foreground">{t("watch.last")} </span><RelativeTime value={row.last_check_in_at} /></p>
								<p><span className="text-muted-foreground">{t("watch.next")} </span><RelativeTime value={row.next_check_in_at} /></p>
							</div>
							<div className="flex flex-wrap gap-2">
								<Button size="sm" variant="outline" onClick={() => apply({ monitor: String(row.id) })}>{t("monitors.history")}</Button>
								<Button size="sm" variant="ghost" onClick={() => edit(row)}>{t("common.edit")}</Button>
								<ConfirmDialog trigger={<Button size="sm" variant="ghost" className="text-destructive">{t("common.delete")}</Button>}
									title={t("uptime.removeTitle", { name: row.name })} description={t("watch.remove")} pending={remove.isPending} onConfirm={() => remove.mutateAsync(row.id)} />
							</div>
						</Item>
					);
				})}
			</ItemGroup>
			<Sheet open={!!selected && !!monitors.data} onOpenChange={(open) => { if (!open) apply({ monitor: null }); }}>
				<SheetContent className="overflow-y-auto data-[side=right]:w-full data-[side=right]:sm:max-w-2xl">
					<SheetHeader className="pr-10 wrap-anywhere">
						<SheetTitle>{current?.name ?? t("monitors.history")}</SheetTitle>
						<SheetDescription>{current ? `${current.slug} · ${current.environment}` : t("watch.missing")}</SheetDescription>
					</SheetHeader>
					{current && <RunHistory monitor={current} org={org} project={project} />}
				</SheetContent>
			</Sheet>
		</div>
	);
}

function RunHistory({ monitor, org, project }: { monitor: Monitor; org: string; project: string }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const limit = 25;
	const history = useInfiniteQuery({
		queryKey: ["cron-monitors", org, project, monitor.id],
		initialPageParam: 0,
		queryFn: ({ pageParam }) => unwrap(apiClient.GET("/api/0/projects/{org}/{project}/cron-monitors/{monitor_id}/check-ins/", {
			params: { path: { org, project, monitor_id: monitor.id }, query: { limit, before: pageParam || undefined } },
		})),
		getNextPageParam: (rows) => rows.length === limit ? rows.at(-1)?.id : undefined,
		refetchInterval: (query) => query.state.data?.pages.length === 1 ? 30_000 : false,
	});
	const rows = history.data?.pages.flat();
	return (
		<div className="space-y-4 px-4 pb-6">
			<p className="text-muted-foreground">{t(monitor.config ? "watch.signals" : "watch.noMiss")}</p>
			<div className="flex flex-wrap items-center justify-between gap-2">
				<h2 className="font-medium">{t("monitors.history")}</h2>
				<Button variant="outline" size="sm" disabled={history.isFetching} onClick={() => void history.refetch()}>{t(history.error ? "common.retry" : "common.refresh")}</Button>
			</div>
			{history.isPending && <Skeleton className="h-36" />}
			<ErrorAlert error={history.error} />
			{rows?.length === 0 && <Empty><EmptyTitle>{t("monitors.empty")}</EmptyTitle><EmptyDescription>{t("watch.setup")}</EmptyDescription></Empty>}
			<ol className="divide-y">
				{rows?.map((run) => <li className="space-y-2 py-3" key={run.id}>
					<div className="flex items-center justify-between gap-2">
						<StatusBadge tone={run.status === "ok" ? "success" : run.status === "in_progress" ? "info" : "danger"}>{t(`monitors.status.${run.status}`)}</StatusBadge>
						{run.status !== "missed" && <span className="tabular-nums">{format.duration(run.duration_ms)}</span>}
					</div>
					<dl className="grid gap-1 text-xs sm:grid-cols-3">
						{run.expected_at && <div><dt className="text-muted-foreground">{t("watch.expected")}</dt><dd>{format.dateTime(run.expected_at)}</dd></div>}
						{run.status !== "missed" && <div><dt className="text-muted-foreground">{t("watch.started")}</dt><dd>{format.dateTime(run.started_at)}</dd></div>}
						{run.finished_at && run.status !== "missed" && <div><dt className="text-muted-foreground">{t("watch.finished")}</dt><dd>{format.dateTime(run.finished_at)}</dd></div>}
					</dl>
					{run.check_in_id && <code className="text-xs wrap-anywhere text-muted-foreground">{run.check_in_id}</code>}
				</li>)}
			</ol>
			{history.hasNextPage && <Button variant="outline" disabled={history.isFetching} onClick={() => void history.fetchNextPage()}>{t("watch.more")}</Button>}
		</div>
	);
}
