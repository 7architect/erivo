import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useLocalStorage } from "@siberiacancode/reactuse";
import { useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { RefreshIcon } from "@solar-icons/react/linear/refresh";
import { TextFieldIcon } from "@solar-icons/react/linear/text-field";
import { Columns3Icon as ColumnsIcon } from "@solar-icons/react/linear/columns-3";
import { MapPointWaveIcon } from "@solar-icons/react/linear/map-point-wave";
import { DocumentTextIcon } from "@solar-icons/react/linear/document-text";
import { statsPeriods, type StatsPeriod } from "@/entities/dashboard";
import { logsInfiniteQuery, logLevels } from "@/entities/log";
import { projectsQuery } from "@/entities/project";
import { ProjectSelect } from "@/blocks/project-select";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { LogTable, severityBg, severityOf, severityText, type LogTableRow } from "@/components/log-table";
import { PeriodSelect } from "@/components/period-select";
import { SearchField } from "@/components/search-field";
import { useIsMobile } from "@/shared/hooks/use-mobile";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { cn } from "@/shared/lib/utils";
import { Button } from "@/shared/ui/button";
import {
	DropdownMenu,
	DropdownMenuCheckboxItem,
	DropdownMenuContent,
	DropdownMenuLabel,
	DropdownMenuSeparator,
	DropdownMenuTrigger,
} from "@/shared/ui/dropdown-menu";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/shared/ui/resizable";
import { Sheet, SheetContent, SheetTitle } from "@/shared/ui/sheet";
import { Skeleton } from "@/shared/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "@/shared/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/shared/ui/tooltip";
import { logAttributes } from "./log-attributes";
import { LogDetail } from "./log-detail";

const MAX_FIELDS = 4;

export function LogsPage() {
	const { org = "" } = useParams();
	const { t } = useTranslation();
	const isMobile = useIsMobile();
	const { params, apply } = useUrlFilters();
	const project = params.get("project") ?? undefined;
	const query = params.get("query") ?? "";
	const level = params.get("level") ?? "";
	const traceId = params.get("trace") ?? undefined;
	const requested = params.get("period") as StatsPeriod | null;
	const period = requested && statsPeriods.includes(requested) ? requested : "24h";
	const live = params.get("refresh") === "1";
	const fields = [...new Set((params.get("fields") ?? "").split(",").filter(Boolean))].slice(0, MAX_FIELDS);
	const wrapSetting = useLocalStorage<boolean>("erivo.logs.wrap", false);
	const wrap = Boolean(wrapSetting.value);
	const [selected, setSelected] = useState<string>();
	const { data: projects = [] } = useQuery(projectsQuery(org));
	const projectsById = useMemo(() => new Map(projects.map((item) => [item.id, item])), [projects]);

	const logs = useInfiniteQuery({
		...logsInfiniteQuery(org, project, { query: query || undefined, level: level || undefined, period, trace_id: traceId }),
		refetchInterval: live ? 5_000 : false,
	});
	const records = useMemo(() => logs.data?.pages.flatMap((page) => page.items) ?? [], [logs.data]);
	const active = records.find((row) => row.id === selected);
	const filtered = Boolean(level || query || traceId);
	const traceOnly = traceId && !level && !query;
	const levels = level && level !== "all" && !logLevels.some((item) => item === level) ? [...logLevels, level] : logLevels;
	const resetFilters = () => apply({ level: null, query: null, trace: null });

	const attributeKeys = useMemo(() => {
		if (isMobile) return [];
		const counts = new Map<string, number>();
		for (const record of records.slice(0, 400)) {
			for (const row of logAttributes(record.attributes)) counts.set(row.key, (counts.get(row.key) ?? 0) + 1);
		}
		return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([key]) => key);
	}, [records, isMobile]);

	const rows: LogTableRow[] = useMemo(() => records.map((log) => ({
		id: log.id,
		timestamp: log.timestamp,
		level: log.level,
		message: log.body,
		source: projectsById.get(log.project_id)?.name,
		fields: fields.length && !isMobile ? Object.fromEntries(logAttributes(log.attributes).map((row) => [row.key, row.value])) : undefined,
	})), [records, projectsById, fields.length, isMobile]);

	const loadMore = useCallback(() => {
		if (logs.hasNextPage && !logs.isFetchingNextPage) void logs.fetchNextPage();
	}, [logs]);

	function toggleField(key: string) {
		const next = fields.includes(key) ? fields.filter((item) => item !== key) : [...fields, key].slice(-MAX_FIELDS);
		apply({ fields: next.length ? next.join(",") : null }, true);
	}

	const detail = active && (
		<LogDetail
			key={active.id}
			record={active}
			org={org}
			project={projectsById.get(active.project_id)}
			onClose={() => setSelected(undefined)}
			onLevel={(level) => { setSelected(undefined); apply({ level }); }}
			onTrace={(trace) => { setSelected(undefined); apply({ trace, level: null, query: null }); }}
		/>
	);

	const table = (
		<LogTable
			rows={rows}
			className={cn(
				"[&_[data-row-id]]:cursor-pointer [&_[data-row-id]:focus-visible]:ring-2 [&_[data-row-id]:focus-visible]:ring-inset",
				"[&_[data-row-id]>:nth-child(3)]:overflow-hidden",
				isMobile && [
					"[&_[role=columnheader]:last-child]:sr-only [&_[data-row-id]]:h-auto [&_[data-row-id]]:py-1",
					"[&_[data-row-id]>:first-child]:row-span-2 [&_[data-row-id]>:last-child]:col-[2/-1]",
					"[&_[data-row-id]>:last-child]:min-h-6 [&_[data-row-id]>:last-child]:pl-3",
				],
			)}
			columns={isMobile ? [] : fields.map((key) => ({ key, label: key }))}
			showSource={!project}
			selectedId={selected}
			onSelect={setSelected}
			wrap={wrap}
			hasMore={Boolean(logs.hasNextPage)}
			loadingMore={logs.isFetchingNextPage}
			onEndReached={loadMore}
			empty={logs.isPending ? <LogsSkeleton /> : logs.isError ? null : (
				<div className="p-3 sm:p-6" role="status">
					<EmptyState
						icon={<DocumentTextIcon />}
						title={t(traceOnly ? "logs.traceEmpty" : filtered ? "logs.emptyFiltered" : "logs.empty")}
						description={t(traceOnly ? "logs.traceEmptyHint" : filtered ? "logs.emptyFilteredHint" : "logs.emptyHint")}
						action={
							<div className="flex flex-wrap justify-center gap-2">
								{period !== "30d" && <Button variant="outline" size="sm" onClick={() => apply({ period: "30d" })}>{t("logs.widenPeriod")}</Button>}
								{filtered && <Button variant="outline" size="sm" onClick={resetFilters}>{t("logs.resetFilters")}</Button>}
							</div>
						}
					/>
				</div>
			)}
		/>
	);

	return (
		<div className="flex min-h-0 min-w-0 flex-1 flex-col">
			<h1 className="sr-only">{t("logs.title")}</h1>
			<div className="flex max-h-[50dvh] shrink-0 flex-col gap-2 overflow-y-auto border-b px-(--gutter) py-3">
				<div className="flex flex-wrap items-center gap-2">
					<LogSearch key={`${traceId ?? ""}:${query}`} query={query} trace={traceId ?? ""}
						onApply={(query, trace) => apply({ query: query || null, trace: trace || null })} />
					<ProjectSelect org={org} value={project} onValueChange={(next) => apply({ project: next ?? null })} allowAll />
					<PeriodSelect value={period} options={statsPeriods} onValueChange={(next) => apply({ period: next })} />
				</div>
				<div className="flex flex-wrap items-center gap-x-3 gap-y-2">
					<ToggleGroup
						type="single"
						size="sm"
						variant="outline"
						spacing={0}
						value={level || "all"}
						onValueChange={(next) => { if (next) apply({ level: next === "all" ? null : next }); }}
						aria-label={t("logs.level")}
						className="max-w-full overflow-x-auto max-sm:flex-wrap"
					>
						<ToggleGroupItem value="all" className="px-2.5 text-xs">{t("logs.allLevels")}</ToggleGroupItem>
						{levels.map((value) => (
							<ToggleGroupItem key={value} value={value} className={cn("max-w-40 gap-1.5 px-2.5 font-mono text-[11px] uppercase", severityText[severityOf(value)])}>
								<span aria-hidden="true" className={cn("size-1.5 rounded-full", severityBg[severityOf(value)])} />
								<span className="truncate">{value}</span>
							</ToggleGroupItem>
						))}
					</ToggleGroup>
					{project && traceId && (
						<Button variant="outline" size="sm" asChild>
							<Link to={`/o/${org}/p/${encodeURIComponent(project)}/traces/${encodeURIComponent(traceId)}`}><MapPointWaveIcon />{t("transactions.viewTrace")}</Link>
						</Button>
					)}
					<div className="ml-auto flex items-center gap-1">
						<span className="mr-1 text-xs text-muted-foreground tabular-nums" aria-live="polite">
							{logs.isPending ? "" : t(logs.hasNextPage ? "logs.loadedMore" : "logs.loaded", { count: records.length })}
						</span>
						{!isMobile && <FieldsMenu keys={[...new Set([...fields, ...attributeKeys])]} selected={fields} onToggle={toggleField} />}
						<Tooltip>
							<TooltipTrigger asChild>
								<Button variant={wrap ? "secondary" : "ghost"} size="icon-sm" aria-pressed={wrap} aria-label={t("logs.wrap")} onClick={() => wrapSetting.set(!wrap)}><TextFieldIcon /></Button>
							</TooltipTrigger>
							<TooltipContent>{t("logs.wrap")}</TooltipContent>
						</Tooltip>
						<Tooltip>
							<TooltipTrigger asChild>
								<Button variant="ghost" size="icon-sm" aria-label={t("common.refresh")} onClick={() => void logs.refetch()} disabled={logs.isFetching}>
									<RefreshIcon className={cn(logs.isFetching && !logs.isFetchingNextPage && "animate-spin")} />
								</Button>
							</TooltipTrigger>
							<TooltipContent>{t("common.refresh")}</TooltipContent>
						</Tooltip>
						<Button size="sm" variant={live ? "secondary" : "outline"} className="h-7 gap-2" aria-pressed={live} onClick={() => apply({ refresh: live ? null : "1" }, true)}>
							<span aria-hidden="true" className={cn("size-1.5 rounded-full", live ? "animate-pulse bg-success" : "bg-muted-foreground/50")} />
							{t("logs.live")}
						</Button>
					</div>
				</div>
			</div>
			{logs.isError && <div className="px-(--gutter) pt-3"><ErrorAlert error={logs.error} /></div>}
			{isMobile ? (
				<>
					{table}
					<Sheet open={Boolean(active)} onOpenChange={(open) => { if (!open) setSelected(undefined); }}>
						<SheetContent className="gap-0 p-0 data-[side=right]:w-full" showCloseButton={false} aria-describedby={undefined}>
							<SheetTitle className="sr-only">{t("logs.detail")}</SheetTitle>
							{detail}
						</SheetContent>
					</Sheet>
				</>
			) : (
				<ResizablePanelGroup orientation="horizontal" className="min-h-0 flex-1">
					<ResizablePanel id="logs-table" minSize="35" className="flex min-w-0 flex-col">{table}</ResizablePanel>
					{active && (
						<>
							<ResizableHandle />
							<ResizablePanel id="logs-detail" defaultSize="38" minSize="24" maxSize="65" className="min-w-0">{detail}</ResizablePanel>
						</>
					)}
				</ResizablePanelGroup>
			)}
		</div>
	);
}

function LogSearch({ query, trace, onApply }: { query: string; trace: string; onApply: (query: string, trace: string) => void }) {
	const { t } = useTranslation();
	const [draft, setDraft] = useState(query);
	const [traceDraft, setTraceDraft] = useState(trace);
	const [showTrace, setShowTrace] = useState(Boolean(trace));
	return (
		<form className="flex min-w-0 flex-1 basis-full flex-wrap gap-2 lg:basis-96" data-page-search
			onSubmit={(event) => { event.preventDefault(); onApply(draft.trim(), traceDraft); }}>
			<SearchField className="h-8 flex-1 basis-full sm:basis-40" label={t("logs.searchMessage")} value={draft} onChange={setDraft}
				onClear={() => { setDraft(""); if (query) onApply("", trace); }} maxLength={200} enterKeyHint="search" />
			{showTrace ? (
				<SearchField className="h-8 flex-1 basis-64 font-mono" autoFocus={!trace} label={t("logs.traceId")}
					value={traceDraft} onChange={(value) => setTraceDraft(value.trim())}
					onClear={() => { setTraceDraft(""); setShowTrace(false); if (trace) onApply(query, ""); }}
					onKeyDown={event => { if (event.key === "Escape" && !traceDraft && !trace) setShowTrace(false); }}
					title={t("logs.traceIdHint")}
					pattern="[a-fA-F0-9]{32}|[a-fA-F0-9]{8}(-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}" enterKeyHint="search" />
			) : (
				<Button type="button" variant="outline" size="sm" className="h-8" onClick={() => setShowTrace(true)}>
					<MapPointWaveIcon />{t("logs.traceId")}
				</Button>
			)}
			<Button type="submit" size="sm" className="h-8">{t("common.search")}</Button>
		</form>
	);
}

function FieldsMenu({ keys, selected, onToggle }: { keys: string[]; selected: string[]; onToggle: (key: string) => void }) {
	const { t } = useTranslation();
	return (
		<DropdownMenu>
			<Tooltip>
				<TooltipTrigger asChild>
					<DropdownMenuTrigger asChild>
						<Button variant={selected.length ? "secondary" : "ghost"} size="icon-sm" aria-label={t("logs.fields")} disabled={keys.length === 0}><ColumnsIcon /></Button>
					</DropdownMenuTrigger>
				</TooltipTrigger>
				<TooltipContent>{t("logs.fields")}</TooltipContent>
			</Tooltip>
			<DropdownMenuContent align="end" className="max-h-80 w-64 overflow-y-auto">
				<DropdownMenuLabel className="text-xs font-normal text-muted-foreground">{t("logs.fieldsHint", { count: MAX_FIELDS })}</DropdownMenuLabel>
				<DropdownMenuSeparator />
				{keys.map((key) => (
					<DropdownMenuCheckboxItem key={key} checked={selected.includes(key)} onCheckedChange={() => onToggle(key)} onSelect={(event) => event.preventDefault()} className="font-mono text-xs">
						{key}
					</DropdownMenuCheckboxItem>
				))}
			</DropdownMenuContent>
		</DropdownMenu>
	);
}

function LogsSkeleton() {
	return (
		<div className="space-y-px" aria-hidden="true">
			{Array.from({ length: 14 }, (_, index) => (
				<div key={index} className="flex h-7 items-center gap-4 border-b border-border/50 px-3">
					<Skeleton className="h-3 w-20" />
					<Skeleton className="h-3 w-9" />
					<Skeleton className="h-3" style={{ width: `${30 + ((index * 37) % 50)}%` }} />
				</div>
			))}
		</div>
	);
}
