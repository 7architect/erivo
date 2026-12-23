import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router";
import { monitorKeys, uptimeApi, uptimeMonitorsQuery, type UptimeMonitor, type UptimeMonitorInput } from "@/entities/monitor";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { RelativeTime } from "@/components/relative-time";
import { SearchField } from "@/components/search-field";
import { StatusBadge } from "@/components/status-badge";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { Button } from "@/shared/ui/button";
import { Dialog } from "@/shared/ui/dialog";
import { Empty, EmptyDescription, EmptyTitle } from "@/shared/ui/empty";
import { Item, ItemGroup } from "@/shared/ui/item";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/shared/ui/sheet";
import { Skeleton } from "@/shared/ui/skeleton";
import { UptimeEditor } from "./uptime-editor";
import { UptimeHistory } from "./uptime-history";

export function ProjectUptimePage() {
	const { org = "", project = "" } = useParams();
	const { t } = useTranslation();
	const queryClient = useQueryClient();
	const [editing, setEditing] = useState<UptimeMonitor | null>();
	const [search, setSearch] = useState("");
	const { params, apply } = useUrlFilters();
	const selected = params.get("monitor");
	const monitors = useQuery({ ...uptimeMonitorsQuery(org, project), refetchInterval: 30_000 });
	const current = monitors.data?.find((row) => row.slug === selected);
	const filtered = monitors.data?.filter((row) => [row.name, row.slug, row.url].some((value) =>
		value.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase())));
	const invalidate = () => queryClient.invalidateQueries({ queryKey: monitorKeys.uptime(org, project) });
	const save = useMutation({
		mutationFn: (values: UptimeMonitorInput) => editing ? uptimeApi.update(org, project, editing.id, values) : uptimeApi.create(org, project, values),
		onSuccess: async () => {
			await invalidate();
			setEditing(undefined);
			setSearch("");
		},
	});
	const remove = useMutation({
		mutationFn: (id: number) => uptimeApi.remove(org, project, id),
		onSuccess: invalidate,
	});
	function edit(monitor: UptimeMonitor | null) {
		save.reset();
		setEditing(monitor);
	}

	return (
		<div className="space-y-5">
			<PageHeader className="max-sm:flex-col" title={t("uptime.title")} description={t("pulse.intro")}
				actions={<Button onClick={() => edit(null)}>{t("uptime.create")}</Button>} />
			<Dialog open={editing !== undefined} onOpenChange={(open) => { if (!open && !save.isPending) setEditing(undefined); }}>
				{editing !== undefined && <UptimeEditor monitor={editing} pending={save.isPending} error={save.error}
					onSubmit={save.mutate} onCancel={() => setEditing(undefined)} />}
			</Dialog>
			<SearchField className="max-w-sm" label={t("pulse.search")} value={search} onChange={setSearch} />
			{monitors.isPending && <Skeleton className="h-28" />}
			{monitors.error && <>
				<ErrorAlert error={monitors.error} />
				<Button variant="outline" onClick={() => void monitors.refetch()}>{t("common.retry")}</Button>
			</>}
			{filtered?.length === 0 && <Empty className="border">
				<EmptyTitle>{t(monitors.data?.length ? "common.noResults" : "uptime.empty")}</EmptyTitle>
				{!monitors.data?.length && <EmptyDescription>{t("watch.empty")}</EmptyDescription>}
			</Empty>}
			<ItemGroup className="gap-0 divide-y empty:hidden border-y">
				{filtered?.map((row) => (
					<Item key={row.id} role="listitem" className="grid gap-3 rounded-none border-0 px-1 py-3 md:grid-cols-2 xl:grid-cols-[minmax(0,2fr)_1fr_1fr_auto]">
						<div className="min-w-0 space-y-1">
							<div className="flex flex-wrap items-center gap-2">
								<Button variant="link" className="h-auto max-w-full p-0 text-left whitespace-normal wrap-anywhere" onClick={() => apply({ monitor: row.slug })}>{row.name}</Button>
								<StatusBadge tone={!row.is_active ? "neutral" : row.last_status === "ok" ? "success" : row.last_status === "error" ? "danger" : "neutral"}>
									{t(!row.is_active ? "watch.paused" : !row.last_status ? "uptime.notChecked" : row.last_status === "unknown" ? "pulse.unknown" : `monitors.status.${row.last_status}`)}
								</StatusBadge>
							</div>
							<p className="truncate text-xs text-muted-foreground" title={row.url}>{row.url}</p>
						</div>
						<div className="min-w-0">
							<p>{t("pulse.interval", { seconds: row.interval_seconds })}</p>
							<p className="truncate text-xs text-muted-foreground">{t("pulse.http", { code: row.expected_statuses?.join(", ") ?? row.expected_status })}</p>
						</div>
						<div>
							<p className="text-xs text-muted-foreground">{t("uptime.columns.checked")}</p>
							<RelativeTime value={row.last_checked_at} />
						</div>
						<div className="flex flex-wrap gap-2">
							<Button variant="outline" size="sm" onClick={() => apply({ monitor: row.slug })}>{t("uptime.history")}</Button>
							<Button variant="ghost" size="sm" onClick={() => edit(row)}>{t("common.edit")}</Button>
							<ConfirmDialog trigger={<Button variant="ghost" className="text-destructive" size="sm">{t("common.delete")}</Button>}
								title={t("uptime.removeTitle", { name: row.name })} pending={remove.isPending} onConfirm={() => remove.mutateAsync(row.id)} />
						</div>
					</Item>
				))}
			</ItemGroup>
			<Sheet open={!!selected && !!monitors.data} onOpenChange={(open) => { if (!open) apply({ monitor: null }); }}>
				<SheetContent className="overflow-y-auto data-[side=right]:w-full data-[side=right]:sm:max-w-2xl">
					<SheetHeader className="pr-10 wrap-anywhere">
						<SheetTitle>{current?.name ?? t("uptime.history")}</SheetTitle>
						<SheetDescription>{current?.url ?? t("watch.missing")}</SheetDescription>
					</SheetHeader>
					{current && <UptimeHistory monitor={current} org={org} project={project} />}
				</SheetContent>
			</Sheet>
		</div>
	);
}
