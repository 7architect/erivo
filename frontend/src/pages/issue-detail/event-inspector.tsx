import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { CodeSquareIcon } from "@solar-icons/react/linear/code-square";
import { asRecord, records } from "@/shared/lib/records";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/shared/ui/accordion";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import { HighlightedCode } from "@/components/highlighted-code";
import { CopyButton } from "@/components/copy-button";
import { EmptyState } from "@/components/empty-state";
import { JsonView } from "@/components/json-view";
import { DetailList } from "@/components/overtrue/detail-list";
import { codeLanguage } from "@/shared/lib/highlighter";
import { EventAttachments } from "./event-attachments";
import { EventBreadcrumbs } from "./event-breadcrumbs";

function readText(value: unknown) {
	return typeof value === "string" && value ? value : undefined;
}

function tagPairs(raw: unknown): [string, string][] {
	if (Array.isArray(raw)) {
		return raw.flatMap((item): [string, string][] => Array.isArray(item) && item.length === 2 ? [[String(item[0]), String(item[1])]] : []);
	}
	return Object.entries(asRecord(raw) ?? {}).map(([key, value]) => [key, String(value)]);
}

export function tagQuery(key: string, value: string) {
	return `${key}:"${value.replaceAll("\\", "\\\\").replaceAll('"', '\\"')}"`;
}

export function EventInspector({ event, org, project, eventId }: { project: string; event: Record<string, unknown>; org: string; eventId: string }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const [showSystem, setShowSystem] = useState(false);
	const exceptions = records(asRecord(event.exception)?.values);
	const standalone = asRecord(event.stacktrace);
	if (!exceptions.length && standalone) exceptions.push({ stacktrace: standalone });
	const breadcrumbs = records(asRecord(event.breadcrumbs)?.values ?? event.breadcrumbs);
	const tags = tagPairs(event.tags);
	const contexts = asRecord(event.contexts);
	const traceId = readText(asRecord(contexts?.trace)?.trace_id);
	const replayId = readText(asRecord(contexts?.replay)?.replay_id) ?? tags.find(([key]) => key === "replayId")?.[1];
	const request = asRecord(event.request);
	const user = asRecord(event.user);
	const base = `/o/${org}/p/${project}`;
	const release = readText(event.release);
	const created = readText(event.dateCreated);
	const environment = readText(event.environment);
	const platform = readText(event.platform);

	return (
		<Tabs defaultValue="event" className="gap-3">
			<TabsList className="h-auto max-w-full flex-wrap">
				<TabsTrigger value="event">{t("issues.detail.eventOverview")}</TabsTrigger>
				<TabsTrigger value="breadcrumbs">{t("issues.detail.breadcrumbs")} · {breadcrumbs.length}</TabsTrigger>
				{request && <TabsTrigger value="request">{t("guide.request")}</TabsTrigger>}
				{user && <TabsTrigger value="user">{t("guide.user")}</TabsTrigger>}
				<TabsTrigger value="raw">{t("issues.detail.raw")}</TabsTrigger>
			</TabsList>
			{request && <TabsContent value="request"><JsonView value={request} /></TabsContent>}
			{user && <TabsContent value="user"><JsonView value={user} /></TabsContent>}
			<TabsContent value="event" className="space-y-4">
				{(traceId || replayId) && (
					<nav className="flex flex-wrap gap-2" aria-label={t("guide.inspect")}>
						{traceId && <>
							<Button variant="outline" size="sm" asChild><Link to={`${base}/traces/${encodeURIComponent(traceId)}`}>{t("guide.trace")}</Link></Button>
							<Button variant="outline" size="sm" asChild><Link to={`/o/${org}/logs?${new URLSearchParams({ project, trace: traceId })}`}>{t("guide.logs")}</Link></Button>
						</>}
						{replayId && <Button variant="outline" size="sm" asChild><Link to={`${base}/replays/${encodeURIComponent(replayId)}`}>{t("guide.replay")}</Link></Button>}
					</nav>
				)}
				<EventAttachments org={org} project={project} eventId={eventId} />
				<div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_17rem]">
					<Card>
						<CardHeader>
							<div className="flex flex-wrap items-center justify-between gap-2">
								<CardTitle className="flex items-center gap-2"><CodeSquareIcon className="size-4 text-primary" />{t("issues.detail.stackTrace")}</CardTitle>
								{exceptions.length > 0 && <Button size="xs" variant="outline" aria-pressed={showSystem} onClick={() => setShowSystem(!showSystem)}>{t(showSystem ? "issues.detail.hideSystem" : "issues.detail.showSystem")}</Button>}
							</div>
						</CardHeader>
						<CardContent className="space-y-3">
							{exceptions.length === 0 && <EmptyState title={t("issues.detail.noStack")} />}
							{exceptions.map((exception, index) => {
								const frames = records(asRecord(exception.stacktrace)?.frames).reverse().map((frame, position) => ({ frame, id: String(position) }));
								const projectFrames = frames.filter(({ frame }) => frame.in_app !== false);
								const shown = showSystem || !projectFrames.length ? frames : projectFrames;
								const firstSource = shown.find(({ frame }) => typeof frame.context_line === "string" || asRecord(frame.vars));
								return <section key={index} className="space-y-2">
									<h3 className="break-words font-semibold">{readText(exception.type) ?? t("issues.detail.stackTrace")}</h3>
									{readText(exception.value) && <p className="break-words text-sm text-muted-foreground">{readText(exception.value)}</p>}
									<Accordion type="single" collapsible defaultValue={firstSource?.id} className="rounded-lg border bg-background px-3">
										{shown.map(({ frame, id }) => {
											const file = readText(frame.filename) ?? readText(frame.abs_path);
											const line = typeof frame.lineno === "number" && frame.lineno > 0 ? frame.lineno : undefined;
											const before = Array.isArray(frame.pre_context) ? frame.pre_context.filter((line): line is string => typeof line === "string") : [];
											const after = Array.isArray(frame.post_context) ? frame.post_context.filter((line): line is string => typeof line === "string") : [];
											const active = typeof frame.context_line === "string" ? frame.context_line : undefined;
											const context = [...before, ...(active !== undefined ? [active] : []), ...after];
											const vars = asRecord(frame.vars);
											const firstLine = line === undefined || (active === undefined && before.length && after.length) ? undefined : before.length || active !== undefined ? line - before.length : line + 1;
											return <AccordionItem key={id} value={id}>
												<AccordionTrigger className="min-w-0 gap-2 py-2 text-left">
													<span className="min-w-0 flex-1">
														<span className="block break-words font-mono text-xs">{readText(frame.function) ?? file ?? "—"}</span>
														{file && <span className="block break-words text-xs text-muted-foreground">{file}{line ? `:${line}` : ""}</span>}
													</span>
													{frame.in_app === true && <Badge variant="secondary">{t("issues.detail.inApp")}</Badge>}
												</AccordionTrigger>
												<AccordionContent>
													<div className="min-w-0 space-y-3">
														{context.length > 0 ? <HighlightedCode
															code={context.join("\n")}
															language={codeLanguage(file, readText(frame.platform) ?? platform)}
															file={file}
															firstLine={firstLine}
															activeLine={active !== undefined ? line : undefined}
														/> : <p className="text-xs text-muted-foreground">{t("issues.detail.noSource")}</p>}
														{vars && Object.keys(vars).length > 0 && <JsonView value={vars} title={t("issues.detail.frameVariables")} />}
													</div>
												</AccordionContent>
											</AccordionItem>;
										})}
									</Accordion>
								</section>;
							})}
						</CardContent>
					</Card>
					<div className="min-w-0 space-y-3">
						<Card>
							<CardHeader><CardTitle>{t("issues.detail.eventContext")}</CardTitle></CardHeader>
							<CardContent>
								<DetailList items={[
									{ id: "event", label: "Event ID", value: <CopyButton value={eventId} /> },
									{ id: "time", label: t("issues.events.time"), value: created ? format.dateTime(created) : "—" },
									{ id: "environment", label: t("issues.events.environment"), value: environment ?? "—" },
									{ id: "platform", label: t("issues.events.platform"), value: platform ?? "—" },
									{ id: "release", label: t("issues.events.release"), value: release ? <Link className="break-all text-primary hover:underline" to={`/o/${org}/releases/${encodeURIComponent(release)}`}>{release}</Link> : "—" },
								]} />
							</CardContent>
						</Card>
						{tags.length > 0 && <Card>
							<CardHeader><CardTitle>{t("issues.tabs.tags")}</CardTitle></CardHeader>
							<CardContent className="flex flex-wrap gap-1.5">
								{tags.map(([key, value], index) => <Button key={index} asChild size="xs" variant="secondary"><Link className="h-auto whitespace-normal break-all text-left" to={`/o/${org}/issues?${new URLSearchParams({ query: tagQuery(key, value) })}`}>{key} · {value}</Link></Button>)}
							</CardContent>
						</Card>}
					</div>
				</div>
				{contexts && Object.keys(contexts).length > 0 && <Accordion type="single" collapsible className="rounded-xl border bg-card px-3">
					<AccordionItem value="contexts"><AccordionTrigger>{t("issues.detail.contexts")}</AccordionTrigger><AccordionContent><JsonView value={contexts} /></AccordionContent></AccordionItem>
				</Accordion>}
			</TabsContent>
			<TabsContent value="breadcrumbs">
				<EventBreadcrumbs breadcrumbs={breadcrumbs} />
			</TabsContent>
			<TabsContent value="raw">
				<Tabs defaultValue="tree" className="gap-3">
					<TabsList className="h-auto max-w-full flex-wrap">
						<TabsTrigger value="tree">{t("json.tree")}</TabsTrigger>
						<TabsTrigger value="code">JSON</TabsTrigger>
					</TabsList>
					<TabsContent value="tree"><JsonView value={event} /></TabsContent>
					<TabsContent value="code"><EventJsonCode event={event} /></TabsContent>
				</Tabs>
			</TabsContent>
		</Tabs>
	);
}

function EventJsonCode({ event }: { event: Record<string, unknown> }) {
	const { t } = useTranslation();
	const code = JSON.stringify(event, null, 2);
	return code.length <= 50_000 ? <HighlightedCode code={code} language="json" firstLine={1} />
		: <EmptyState title={t("code.previewLimit")} />;
}
