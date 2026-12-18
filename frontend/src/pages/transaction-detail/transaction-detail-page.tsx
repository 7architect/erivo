import { useQuery } from "@tanstack/react-query";
import { useRef } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { transactionQuery } from "@/entities/transaction";
import { ErrorAlert } from "@/components/error-alert";
import { TraceViewer } from "@/components/trace-viewer";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import { JsonView } from "@/components/json-view";
import { PageHeader } from "@/components/page-header";
import { RelativeTime } from "@/components/relative-time";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Skeleton } from "@/shared/ui/skeleton";
import { useFormatters } from "@/shared/hooks/use-formatters";

import { SqlInsights } from "./sql-insights";

export function TransactionDetailPage() {
	const { org = "", project = "", transactionId = "" } = useParams();
	const { t } = useTranslation();
	const format = useFormatters();
	const { params, apply } = useUrlFilters();
	const waterfall = useRef<HTMLDivElement>(null);
	const selected = params.get("span");
	const selectSpan = (span: string | null) => apply({ span }, true);
	const { data, isPending, error } = useQuery(transactionQuery(org, project, transactionId));

	const timeline = new URLSearchParams({ view: "timeline", transaction: transactionId });
	if (selected) timeline.set("span", selected);

	return (
		<div className="space-y-6">
			{isPending && <Skeleton className="h-20 w-full" />}
			<ErrorAlert error={error} />
			{data && (
				<>
					<PageHeader
						title={data.name}
						description={`${data.op ?? "—"} · ${data.status ?? "—"} · ${format.duration(data.durationMs)}`}
						actions={
							data.trace_id && (
								<Button asChild variant="outline">
									<Link to={`/o/${org}/p/${project}/traces/${data.trace_id}`}>{t("transactions.viewTrace")}</Link>
								</Button>
							)
						}
					/>
					<div className="grid gap-4 md:grid-cols-3">
						<Card size="sm">
							<CardHeader><CardTitle className="text-sm text-muted-foreground">{t("transactions.columns.started")}</CardTitle></CardHeader>
							<CardContent><RelativeTime value={data.startedAt} /></CardContent>
						</Card>
						<Card size="sm">
							<CardHeader><CardTitle className="text-sm text-muted-foreground">{t("traces.title")}</CardTitle></CardHeader>
							<CardContent className="space-y-2">
								<div className="font-mono text-xs break-all">{data.trace_id ?? "—"}</div>
								{data.trace_id && (
									<Link className="text-sm font-medium underline underline-offset-4"
										to={`/o/${org}/p/${project}/traces/${data.trace_id}?${timeline}`}>
										{t("traceTimeline.related")}
									</Link>
								)}
							</CardContent>
						</Card>
						<Card size="sm">
							<CardHeader><CardTitle className="text-sm text-muted-foreground">{t("transactions.release")}</CardTitle></CardHeader>
							<CardContent className="wrap-anywhere">{data.release ? <Link className="hover:underline" to={`/o/${org}/releases/${encodeURIComponent(data.release)}?${new URLSearchParams({ project })}`}>{data.release}</Link> : "—"}</CardContent>
						</Card>
					</div>
					<Tabs defaultValue="spans">
						<TabsList>
							<TabsTrigger value="spans">{t("transactions.spans")}</TabsTrigger>
							<TabsTrigger value="tags">{t("transactions.tags")}</TabsTrigger>
							<TabsTrigger value="raw">{t("transactions.payload")}</TabsTrigger>
						</TabsList>
						<TabsContent value="spans" className="min-w-0 space-y-4">
							{!!data.insights?.length && (
								<SqlInsights insights={data.insights} selected={selected} onInspect={(span) => {
									selectSpan(span);
									waterfall.current?.scrollIntoView({ block: "start" });
								}} />
							)}
							<div ref={waterfall} className="scroll-mt-16">
								<TraceViewer transactions={[data]} service={project} selected={selected} onSelect={selectSpan} />
							</div>
						</TabsContent>
						<TabsContent value="tags"><JsonView value={data.tags} /></TabsContent>
						<TabsContent value="raw"><JsonView value={data.payload} /></TabsContent>
					</Tabs>
				</>
			)}
		</div>
	);
}
