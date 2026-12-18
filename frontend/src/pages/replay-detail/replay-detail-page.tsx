import { useInfiniteQuery } from "@tanstack/react-query";
import { lazy, Suspense, useMemo } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { replayKeys } from "@/entities/replay";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { CopyButton } from "@/components/copy-button";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { JsonView } from "@/components/json-view";
import { PageHeader } from "@/components/page-header";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/shared/ui/accordion";
import { Button } from "@/shared/ui/button";
import { Skeleton } from "@/shared/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import { recording } from "./recording";

const ReplayPlayer = lazy(() => import("./replay-player"));

export function ReplayDetailPage() {
	const { org = "", project = "", replayId = "" } = useParams();
	const { t } = useTranslation();
	const format = useFormatters();
	const { params, apply } = useUrlFilters();
	const base = `/o/${org}/p/${project}`;
	const query = useInfiniteQuery({
		queryKey: [...replayKeys.detail(org, project, replayId), "segments"],
		initialPageParam: null,
		queryFn: ({ pageParam, signal }: { pageParam: number | null; signal: AbortSignal }) => unwrap(apiClient.GET("/api/0/projects/{org}/{project}/replays/{replay_id}/", {
			params: { path: { org, project, replay_id: replayId }, query: { after_segment: pageParam ?? undefined } }, signal,
		})),
		getNextPageParam: page => page.next_segment,
	});
	const segments = useMemo(() => query.data?.pages.flatMap(page => page.segments) ?? [], [query.data]);
	const { events, snapshot, duration, traces, errors } = useMemo(() => recording(segments), [segments]);
	const metadata = segments.find(segment => segment.kind === "event")?.payload;
	const release = metadata?.release;
	const segmentCount = new Set(segments.map(segment => segment.segment_id)).size;
	return (
		<div className="min-w-0 space-y-5">
			<PageHeader
				eyebrow={<Link className="hover:underline" to={`${base}/replays`}>{t("replays.title")}</Link>}
				title={typeof metadata?.url === "string" ? metadata.url : t("replays.detail")}
				description={segments.length ? [metadata?.platform, metadata?.environment, format.dateTime(segments[0].timestamp)].filter(v => typeof v === "string").join(" · ") : undefined}
				meta={<><span className="font-mono break-all">{replayId}</span><CopyButton value={replayId} /></>}
				actions={typeof release === "string" && release && <Button asChild variant="outline"><Link to={`/o/${org}/releases/${encodeURIComponent(release)}?${new URLSearchParams({ project })}`}>{t("transactions.release")}</Link></Button>}
			/>
			<ErrorAlert error={query.error} />
			{query.error && !query.isFetchNextPageError && <Button variant="outline" onClick={() => void query.refetch()}>{t("common.retry")}</Button>}
			{query.isPending && <Skeleton className="h-64" />}
			{query.data && (
				<Tabs value={params.get("tab") === "segments" ? "segments" : "playback"} onValueChange={tab => apply({ tab: tab === "playback" ? null : tab })}>
					<div className="flex flex-wrap items-center justify-between gap-2">
						<TabsList>
							<TabsTrigger value="playback">{t("replays.playback")}</TabsTrigger>
							<TabsTrigger value="segments">{t("replays.columns.segments")} · {segmentCount}</TabsTrigger>
						</TabsList>
						{query.hasNextPage && <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
							{t("replays.partial")}
							<Button variant="outline" size="sm" disabled={query.isFetching} onClick={() => void query.fetchNextPage()}>
								{t(query.isFetchingNextPage ? "common.loading" : query.isFetchNextPageError ? "common.retry" : "replays.more")}
							</Button>
						</div>}
					</div>
					<TabsContent value="playback" className="min-w-0 space-y-3">
						{snapshot && duration > 0 ? <>
							<div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
								<strong className="text-foreground">{t("replays.duration", { duration: format.duration(duration) })}</strong>
								<span>{t("replays.recorded", { count: events.length })}</span>
								<span>{t("replays.masked")}</span>
							</div>
							<Suspense fallback={<Skeleton className="h-64" />}>
								<ReplayPlayer key={replayId} events={events} duration={duration} start={snapshot.timestamp - events[0].timestamp} />
							</Suspense>
						</> : <EmptyState title={t("replays.incomplete")} description={t("replays.incompleteDescription")} action={<Button variant="outline" onClick={() => apply({ tab: "segments" })}>{t("replays.columns.segments")}</Button>} />}
						{traces.length > 0 && <div className="space-y-2">
							<h2 className="text-sm font-medium">{t("replays.traces")}</h2>
							<div className="flex max-h-36 flex-wrap gap-2 overflow-auto font-mono text-xs">
								{traces.map(id => <Link className="break-all underline underline-offset-4" key={id} to={`${base}/traces/${id}`}>{id}</Link>)}
							</div>
						</div>}
						{errors.length > 0 && <div className="space-y-2">
							<h2 className="text-sm font-medium">{t("replays.errors")}</h2>
							<div className="flex max-h-36 flex-wrap gap-2 overflow-auto font-mono text-xs">
								{errors.map(id => <span className="flex items-center gap-1 break-all" key={id}>{id}<CopyButton value={id} /></span>)}
							</div>
						</div>}
					</TabsContent>
					<TabsContent value="segments" className="min-w-0">
						{!segments.length && <EmptyState title={t("replays.segments.empty")} />}
						<Accordion type="single" collapsible className="rounded-xl border bg-card px-3">
							{segments.map(segment => {
								const id = `${segment.kind}-${segment.segment_id}`;
								return <AccordionItem key={id} value={id}>
									<AccordionTrigger>{t(`replays.kinds.${segment.kind}`, { defaultValue: segment.kind })} #{segment.segment_id} · {format.dateTime(segment.timestamp)}</AccordionTrigger>
									<AccordionContent><JsonView value={segment.payload} /></AccordionContent>
								</AccordionItem>;
							})}
						</Accordion>
					</TabsContent>
				</Tabs>
			)}
		</div>
	);
}
