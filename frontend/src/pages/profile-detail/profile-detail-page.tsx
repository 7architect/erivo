import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { profileQuery, type Profile } from "@/entities/profile";
import { FlameGraph, type FlameNode } from "@/components/overtrue/flame-graph";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { JsonView } from "@/components/json-view";
import { PageHeader } from "@/components/page-header";
import { CopyButton } from "@/components/copy-button";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/shared/ui/card";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import { Skeleton } from "@/shared/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/shared/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import { asRecord } from "@/shared/lib/records";
import { profileTree } from "./profile-tree";

function ProfileAnalysis({ payload }: { payload: Profile["payload"] }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const [thread, setThread] = useState("");
	const [path, setPath] = useState<FlameNode[]>([]);
	const [zoom, setZoom] = useState<string | null>(null);
	const [tab, setTab] = useState("graph");
	const name = t("profiles.functions.root");
	const tree = useMemo(() => profileTree(payload, name, thread), [payload, name, thread]);
	const selected = path.at(-1);
	const metadata = asRecord(asRecord(payload.profile)?.thread_metadata ?? payload.thread_metadata);
	return (
		<Tabs value={tab} onValueChange={setTab}>
			<div className="flex flex-wrap items-center justify-between gap-2">
				<TabsList><TabsTrigger value="graph">{t("profiles.graph")}</TabsTrigger><TabsTrigger value="raw">{t("profiles.raw")}</TabsTrigger></TabsList>
				{tab === "graph" && tree && tree.threads.length > 0 && (
					<NativeSelect className="max-w-full" aria-label={t("profiles.threads")} value={thread} onChange={event => {
						setThread(event.target.value);
						setZoom(null);
						setPath([]);
					}}>
						<NativeSelectOption value="">{t("profiles.threads")}</NativeSelectOption>
						{tree.threads.map(id => {
							const label = asRecord(metadata?.[id])?.name;
							return <NativeSelectOption key={id} value={id}>{typeof label === "string" ? `${label} · ${id}` : t("profiles.thread", { id })}</NativeSelectOption>;
						})}
					</NativeSelect>
				)}
			</div>
			<TabsContent value="graph" className="min-w-0 space-y-4">
				{tree && tree.skipped > 0 && <p className="text-sm text-muted-foreground">{t("profiles.ignored", { count: tree.skipped })}</p>}
				{tree?.root.value ? <>
					<div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
						<strong className="text-foreground">{t("profiles.functions.samples")}: {format.number(tree.root.value)}</strong>
						{tree.duration !== null && <span>{t("profiles.window", { duration: format.duration(tree.duration) })}</span>}
						<span>{t("profiles.zoom")}</span>
					</div>
					<FlameGraph key={thread} data={tree.root} orientation="flame" height={420} colorBy="self" searchPlaceholder={t("profiles.find")}
						zoomedId={zoom} onZoomChange={setZoom} onSelect={(_, info) => setPath(info.path)}
						valueFormatter={value => `${t("profiles.functions.samples")}: ${format.number(value)}`} />
					{selected?.meta && <div className="space-y-2">
						<p className="font-mono text-xs wrap-anywhere text-muted-foreground">{path.map(node => node.name).join(" → ")}</p>
						<JsonView value={selected.meta} title={selected.name} />
					</div>}
					<Card>
						<CardHeader><CardTitle>{t("profiles.hotspots")}</CardTitle><CardDescription>{t("profiles.explain")}</CardDescription></CardHeader>
						<CardContent>
							<Table className="table-fixed">
								<TableHeader><TableRow>
									<TableHead>{t("profiles.functions.name")}</TableHead>
									<TableHead className="w-20 text-right">{t("profiles.self")}</TableHead>
									<TableHead className="w-20 text-right">{t("profiles.inclusive")}</TableHead>
								</TableRow></TableHeader>
								<TableBody>{tree.hotspots.map(fn => {
									const leaf = fn.path.at(-1)!.node;
									const file = leaf.meta?.filename ?? leaf.meta?.module;
									return <TableRow key={fn.id} data-state={leaf === selected ? "selected" : undefined}>
										<TableCell>
											<Button variant="link" className="h-auto max-w-full p-0 font-mono text-xs" title={leaf.name} onClick={() => {
												setPath(fn.path.map(call => call.node));
												setZoom(leaf.id ?? null);
											}}><span className="truncate">{leaf.name}</span></Button>
											{typeof file === "string" && <p className="truncate text-xs text-muted-foreground" title={file}>{file}</p>}
										</TableCell>
										{[fn.self, fn.total].map((count, i) => <TableCell key={i} className="text-right tabular-nums">
											{format.percent(count / tree.root.value)}<p className="text-xs text-muted-foreground">{format.number(count)}</p>
										</TableCell>)}
									</TableRow>;
								})}</TableBody>
							</Table>
						</CardContent>
					</Card>
				</> : <EmptyState title={t("profiles.unsupported")} action={<Button variant="outline" onClick={() => setTab("raw")}>{t("profiles.raw")}</Button>} />}
			</TabsContent>
			<TabsContent value="raw"><JsonView value={payload} /></TabsContent>
		</Tabs>
	);
}

export function ProfileDetailPage() {
	const { org = "", project = "", profileId = "" } = useParams();
	const { t } = useTranslation();
	const format = useFormatters();
	const { data, isPending, error, refetch } = useQuery(profileQuery(org, project, profileId));
	const transaction = asRecord(data?.payload.transaction);
	const trace = transaction?.trace_id ?? data?.payload.trace_id;
	const base = `/o/${org}/p/${project}`;
	return (
		<div className="min-w-0 space-y-5">
			<PageHeader
				eyebrow={<Link className="hover:underline" to={`${base}/profiles`}>{t("profiles.title")}</Link>}
				title={typeof transaction?.name === "string" ? transaction.name : t("profiles.detail")}
				description={data ? [data.platform, data.environment, format.dateTime(data.timestamp)].filter(Boolean).join(" · ") : undefined}
				meta={<><span className="font-mono break-all">{profileId}</span><CopyButton value={profileId} />
					{data?.chunk_id && <span className="break-all">{t("profiles.chunk")}: {data.chunk_id}</span>}
					{data?.release && <Link className="wrap-anywhere hover:underline" to={`/o/${org}/releases/${encodeURIComponent(data.release)}?${new URLSearchParams({ project })}`}>{data.release}</Link>}</>}
				actions={<>
					{data?.profiler_id && <Button asChild variant="outline"><Link to={`${base}/profiles?${new URLSearchParams({ profiler_id: data.profiler_id })}`}>{t("profiles.chunks")}</Link></Button>}
					{typeof trace === "string" && /^[a-f\d]{32}$/i.test(trace) && <Button asChild variant="outline"><Link to={`${base}/traces/${trace}`}>{t("transactions.viewTrace")}</Link></Button>}
					{data?.transaction_id && <Button asChild variant="outline"><Link to={`${base}/transactions/${data.transaction_id}`}>{t("profiles.transaction")}</Link></Button>}
				</>}
			/>
			<ErrorAlert error={error} />
			{error && <Button variant="outline" onClick={() => void refetch()}>{t("common.retry")}</Button>}
			{isPending && <Skeleton className="h-72" />}
			{data && <ProfileAnalysis key={`${org}/${project}/${profileId}`} payload={data.payload} />}
		</div>
	);
}
