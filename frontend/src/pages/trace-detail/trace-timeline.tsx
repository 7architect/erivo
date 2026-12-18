import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { ErrorAlert } from "@/components/error-alert";
import { ProjectAvatar } from "@/components/project-avatar";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { ApiError, unwrap } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { parseApiDate } from "@/shared/lib/format";
import { Alert, AlertDescription } from "@/shared/ui/alert";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { Input } from "@/shared/ui/input";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import { Skeleton } from "@/shared/ui/skeleton";

type Timeline = components["schemas"]["TimelineOut"];
type Item = Timeline["items"][number];
type TraceProps = { org: string; project: string; traceId: string; scope: Timeline["scope"] };

function detailHref(org: string, trace: string, item: Item) {
	const project = item.project_slug;
	const base = `/o/${org}/p/${project}`;
	switch (item.kind) {
		case "error": return item.issue_id ? `/o/${org}/issues/${item.issue_id}?event=${item.id}` : null;
		case "log": return `/o/${org}/logs?${new URLSearchParams({ project, trace, period: "30d" })}`;
		case "profile": return `${base}/profiles/${item.id}`;
		case "replay": return `${base}/replays/${item.id}`;
		case "transaction": return `${base}/transactions/${item.id}`;
		case "span": return item.transaction_id ? `${base}/transactions/${item.transaction_id}?span=${item.id}` : null;
	}
}

export function TraceTimeline({ org, project, traceId, scope }: TraceProps) {
	const { t } = useTranslation();
	const { data, error, refetch, isFetching } = useQuery({
		queryKey: ["traces", org, project, traceId, scope, "timeline"],
		queryFn: ({ signal }) => unwrap(apiClient.GET("/api/0/projects/{org}/{project}/traces/{trace_id}/timeline/", {
			params: { path: { org, project, trace_id: traceId }, query: { scope } }, signal,
		})),
	});
	if (error) return (
		<div className="space-y-3">
			{error instanceof ApiError && error.status === 404
				? <p className="text-sm text-muted-foreground">{t("traceTimeline.empty")}</p>
				: <ErrorAlert title={t("traceTimeline.failed")} error={error} />}
			<Button variant="outline" disabled={isFetching} onClick={() => refetch()}>{t("traceTimeline.retry")}</Button>
		</div>
	);
	if (!data) return <Skeleton className="h-72 w-full" />;
	if (!data.items.length) return <p className="text-sm text-muted-foreground">{t("traceTimeline.empty")}</p>;
	return <TimelineExplorer org={org} data={data} />;
}

function ServiceMap({ map, selected, onSelect }: {
	map: Timeline["service_map"];
	selected: number | null;
	onSelect: (id: number | null) => void;
}) {
	const { t } = useTranslation();
	const format = useFormatters();
	const projects = new Map(map.nodes.map((node) => [node.project_id, node.project_slug]));
	const connected = new Set(map.edges.flatMap((edge) => [edge.source_project_id, edge.target_project_id]));
	function node(id: number) {
		const slug = projects.get(id);
		if (!slug) return null;
		return (
			<Button key={id} size="sm" variant={selected === id ? "default" : "outline"} className="min-w-0 shrink"
				aria-pressed={selected === id} title={t("traces.onlyProject", { project: slug })}
				onClick={() => onSelect(selected === id ? null : id)}>
				<ProjectAvatar slug={slug} name={slug} size="xs" />
				<span className="truncate">{slug}</span>
			</Button>
		);
	}
	return (
		<Card size="sm">
			<CardHeader>
				<CardTitle>{t("traceTimeline.map")}</CardTitle>
				<CardDescription>{t(map.edges.length ? "traceTimeline.mapHint" : "traceTimeline.noCalls")}</CardDescription>
			</CardHeader>
			<CardContent className="flex max-h-52 flex-wrap items-center gap-3 overflow-y-auto py-1">
				{map.edges.map(({ source_project_id: source, target_project_id: target, count }) => (
					<div key={`${source}:${target}`} className="flex min-w-0 max-w-full items-center gap-2 rounded-lg bg-muted/50 p-1.5">
						{node(source)}
						<span className="flex shrink-0 items-center gap-1 text-xs tabular-nums" title={t("traceTimeline.calls", { count })}>
							{format.number(count)} →
						</span>
						{node(target)}
					</div>
				))}
				{map.nodes.filter((item) => !connected.has(item.project_id)).map((item) => node(item.project_id))}
			</CardContent>
		</Card>
	);
}

function TimelineExplorer({ org, data }: { org: string; data: Timeline }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const { params, apply } = useUrlFilters();
	const [kind, setKind] = useState("");
	const [query, setQuery] = useState("");
	const [service, setService] = useState<number | null>(null);
	const { items, service_map: map } = data;
	const inspector = useRef<HTMLDivElement>(null);
	const activeRow = useRef<HTMLLIElement>(null);
	const origin = parseApiDate(items[0].timestamp);
	const kinds = useMemo(() => [...new Set(items.map((item) => item.kind))], [items]);
	const term = query.trim().toLowerCase();
	const filtered = items.filter((item) => (!kind || item.kind === kind)
		&& (service === null || item.project_id === service)
		&& (!term || [item.title, item.project_slug, item.id, item.span_id, item.transaction_id]
			.some((field) => field?.toLowerCase().includes(term))));

	const key = params.get("item");
	const span = params.get("span");
	const transaction = params.get("transaction");
	const selected = key ? items.find((item) => item.key === key)
		: span || transaction ? items.find((item) => (item.kind === "span" || item.kind === "transaction")
			&& (!transaction || item.transaction_id === transaction)
			&& (!span || (item.span_id || item.id) === span)) : undefined;
	const parent = selected?.parent_key ? items.find((item) => item.key === selected.parent_key) : undefined;
	const children = selected ? items.filter((item) => item.parent_key === selected.key) : [];
	const href = selected && detailHref(org, data.trace_id, selected);

	useEffect(() => {
		const row = activeRow.current;
		const list = row?.parentElement;
		if (!row || !list) return;
		if (row.offsetTop < list.scrollTop || row.offsetTop + row.offsetHeight > list.scrollTop + list.clientHeight) {
			list.scrollTop = row.offsetTop - (list.clientHeight - row.offsetHeight) / 2;
		}
	}, [selected, kind, query, service]);

	function reset() {
		setKind("");
		setQuery("");
		setService(null);
	}
	function select(item: Item) {
		if (!filtered.includes(item)) reset();
		inspector.current?.scrollIntoView({ block: "nearest" });
		const span = item.kind === "transaction" ? item.span_id || item.id : item.span_id;
		apply({ view: "timeline", item: item.key, transaction: null, span }, true);
	}
	function relation(item: Item) {
		return (
			<Button key={item.key} variant="outline" className="h-auto w-full justify-start py-2 text-left whitespace-normal" onClick={() => select(item)}>
				<span className="min-w-0">
					<span className="block truncate text-xs text-muted-foreground">{t(`traceTimeline.${item.kind}`)} · {item.project_slug}</span>
					<span className="line-clamp-2 wrap-anywhere">{item.title || item.id}</span>
				</span>
			</Button>
		);
	}
	return (
		<div className="space-y-4">
			{data.truncated && <Alert><AlertDescription>{t("traceTimeline.truncated")}</AlertDescription></Alert>}
			{data.scope === "organization" && <ServiceMap map={map} selected={service} onSelect={setService} />}
			<div className="flex flex-wrap items-center gap-2">
				<Input type="search" className="min-w-0 basis-full sm:flex-1" value={query} onChange={(event) => setQuery(event.target.value)}
					aria-label={t("traceTimeline.search")} placeholder={t("traceTimeline.search")} />
				<NativeSelect aria-label={t("traceTimeline.kind")} value={kind} onChange={(event) => setKind(event.target.value)}>
					<NativeSelectOption value="">{t("traceTimeline.all")}</NativeSelectOption>
					{kinds.map((value) => <NativeSelectOption key={value} value={value}>{t(`traceTimeline.${value}`)}</NativeSelectOption>)}
				</NativeSelect>
				<span className="text-xs text-muted-foreground tabular-nums">{filtered.length} / {items.length}</span>
				{(service !== null || kind || query) && <Button variant="ghost" size="sm" onClick={reset}>{t("traceTimeline.reset")}</Button>}
			</div>
			<div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1.8fr)_minmax(0,1fr)]">
				<Card size="sm" className="min-w-0 py-0">
					<ol className="relative max-h-[65vh] divide-y overflow-y-auto p-1">
						{filtered.map((item) => (
							<li key={item.key} ref={item === selected ? activeRow : null}>
								<Button variant="ghost" aria-pressed={item === selected} onClick={() => select(item)}
									className="grid h-auto w-full grid-cols-[auto_minmax(0,1fr)] gap-x-3 py-2.5 text-left whitespace-normal aria-pressed:bg-accent">
									<time className="min-w-16 text-right text-xs text-muted-foreground tabular-nums" dateTime={item.timestamp} title={format.dateTime(item.timestamp)}>
										+{format.duration(parseApiDate(item.timestamp) - origin)}
									</time>
									<span className="min-w-0 border-l-2 pl-3 group-aria-pressed/button:border-primary">
										<span className="flex items-center gap-2 text-xs text-muted-foreground">
											<Badge variant={item.kind === "error" ? "destructive" : "secondary"}>{t(`traceTimeline.${item.kind}`)}</Badge>
											<span className="truncate">{item.project_slug}</span>
										</span>
										<span className="mt-1 block truncate">{item.title || item.id}</span>
									</span>
								</Button>
							</li>
						))}
					</ol>
					{!filtered.length && <p className="px-4 pb-5 text-sm text-muted-foreground">{t("traceTimeline.noMatches")}</p>}
				</Card>
				<Card size="sm" ref={inspector} className="min-w-0 scroll-mt-20 max-lg:row-start-1" aria-live="polite">
					<CardHeader>
						<CardTitle>{t("traceTimeline.related")}</CardTitle>
						{!selected && <CardDescription>{t(key || span || transaction ? "traceTimeline.missing" : "traceTimeline.select")}</CardDescription>}
					</CardHeader>
					{selected && (
						<CardContent key={selected.key} className="max-h-[55vh] space-y-3 overflow-y-auto pb-1 wrap-anywhere">
							<div className="space-y-1">
								<p className="text-xs text-muted-foreground">{t(`traceTimeline.${selected.kind}`)} · {selected.project_slug} · {format.dateTime(selected.timestamp)}</p>
								<p className="font-medium">{selected.title}</p>
								<p className="font-mono text-xs text-muted-foreground">{selected.id}</p>
								{selected.level && <Badge variant="outline" className="max-w-full">{selected.level}</Badge>}
								{selected.duration_ms != null && <p>{t("traces.duration")}: {format.duration(selected.duration_ms)}</p>}
							</div>
							{href && <Button asChild size="sm"><Link to={href}>{t(selected.kind === "log" ? "logs.title" : "traceTimeline.open")}</Link></Button>}
							{parent && <div className="space-y-1"><p className="font-medium">{t("traceTimeline.parent")}</p>{relation(parent)}</div>}
							{!!children.length && <div className="space-y-1"><p className="font-medium">{t("traceTimeline.children")} · {children.length}</p>{children.map(relation)}</div>}
							{!parent && !children.length && <p className="text-muted-foreground">{t("traceTimeline.unlinked")}</p>}
						</CardContent>
					)}
				</Card>
			</div>
		</div>
	);
}
