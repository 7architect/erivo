import { useEffect, useRef, type ReactNode } from "react";
import type { IssueEvent } from "@/entities/issue";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { EventStack } from "./event-stack";
import { EventDiff } from "./event-diff";
import { useIssueFilters } from "./use-issue-filters";
import { asRecord, records } from "@/shared/lib/records";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/shared/ui/accordion";
import { Button } from "@/shared/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import { HighlightedCode } from "@/components/highlighted-code";
import { CopyButton } from "@/components/copy-button";
import { EmptyState } from "@/components/empty-state";
import { JsonView } from "@/components/json-view";
import { DetailList } from "@/components/overtrue/detail-list";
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

export function EventInspector({ event, org, project, issueId, events, summary }: {
	summary: ReactNode;
	event: Record<string, unknown>;
	org: string;
	project: string;
	issueId: string;
	events: IssueEvent[];
}) {
	const { t } = useTranslation();
	const format = useFormatters();
	const { params, apply } = useIssueFilters();
	const eventId = String(event.id);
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

	const canCompare = events.some(item => item.id !== eventId);
	const requested = params.get("panel") ?? (params.has("compare") ? "compare" : "event");
	const activeSection = useRef<HTMLDivElement>(null);
	useEffect(() => {
		activeSection.current?.scrollIntoView({ block: "nearest" });
	}, [requested]);

	const sections = [
		{ id: "breadcrumbs", title: `${t("issues.detail.breadcrumbs")} · ${breadcrumbs.length}`, content: <EventBreadcrumbs breadcrumbs={breadcrumbs} /> },
		{ id: "context", title: t("issues.detail.eventContext"), content: <JsonView title={t("issues.detail.contexts")} value={contexts ?? {}} /> },
		{ id: "request", title: t("guide.request"), content: request && <JsonView value={request} /> },
		{ id: "user", title: t("guide.user"), content: user && <JsonView value={user} /> },
		{ id: "compare", title: t("guide.compare"), content: canCompare && <EventDiff org={org} issueId={issueId} selected={event} events={events} /> },
		{
			id: "raw", title: t("issues.detail.raw"), content: (
				<Tabs defaultValue="tree" className="gap-3">
					<TabsList className="h-auto max-w-full flex-wrap">
						<TabsTrigger value="tree">{t("json.tree")}</TabsTrigger>
						<TabsTrigger value="code">JSON</TabsTrigger>
					</TabsList>
					<TabsContent value="tree"><JsonView value={event} /></TabsContent>
					<TabsContent value="code"><EventJsonCode event={event} /></TabsContent>
				</Tabs>
			),
		},
	];

	return (
		<div className="grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(0,1fr)_19rem] xl:grid-cols-[minmax(0,1fr)_22rem] lg:gap-6">
			<div className="min-w-0">
				{traceId && <Button variant="outline" size="xs" className="mb-2 lg:hidden" asChild>
					<Link to={`${base}/traces/${encodeURIComponent(traceId)}`}>{t("guide.trace")} · {traceId.slice(0, 8)}</Link>
				</Button>}
				<EventStack event={event} />
				<Accordion type="single" collapsible value={requested} onValueChange={panel => apply({ panel: panel || "event" })}>
					{sections.map(({ id, title, content }) => content && (
						<AccordionItem key={id} value={id} ref={requested === id ? activeSection : null}
							className="min-w-0 scroll-mt-[calc(var(--header-height)+5rem)]">
							<AccordionTrigger>{title}</AccordionTrigger>
							<AccordionContent className="h-auto min-w-0">{content}</AccordionContent>
						</AccordionItem>
					))}
				</Accordion>
			</div>
			<aside className="min-w-0 space-y-4 lg:border-l lg:pl-5 lg:pt-3">
				{summary}
				<section className="space-y-3 border-t pt-3 wrap-anywhere">
					<div className="flex items-center justify-between gap-2">
						<div className="min-w-0">
							<p className="text-xs text-muted-foreground">{t("issues.detail.eventId")}</p>
							<code className="text-xs break-all">{eventId}</code>
						</div>
						<CopyButton value={eventId} />
					</div>
					<DetailList className="gap-2 text-[13px]" items={[
						{ id: "time", label: t("issues.events.time"), value: created ? format.dateTime(created) : "—" },
						{ id: "environment", label: t("issues.events.environment"), value: environment ?? "—" },
						{ id: "platform", label: t("issues.events.platform"), value: platform ?? "—" },
						{ id: "release", label: t("issues.events.release"), value: release ? <Link className="text-primary hover:underline" to={`/o/${org}/releases/${encodeURIComponent(release)}`}>{release}</Link> : "—" },
					]} />
					{traceId && <div className="flex items-center justify-between gap-2 border-t pt-2">
						<div className="min-w-0">
							<p className="text-xs text-muted-foreground">{t("guide.trace")}</p>
							<Link className="font-mono text-xs break-all text-primary hover:underline" to={`${base}/traces/${encodeURIComponent(traceId)}`}>{traceId}</Link>
						</div>
						<CopyButton value={traceId} />
					</div>}
					{(traceId || replayId) && <nav className="flex flex-wrap gap-2" aria-label={t("guide.inspect")}>
						{traceId && <Button variant="outline" size="xs" asChild><Link to={`/o/${org}/logs?${new URLSearchParams({ project, trace: traceId })}`}>{t("guide.logs")}</Link></Button>}
						{replayId && <Button variant="outline" size="xs" asChild><Link to={`${base}/replays/${encodeURIComponent(replayId)}`}>{t("guide.replay")}</Link></Button>}
					</nav>}
				</section>
				{tags.length > 0 && <section className="space-y-2 border-t pt-3">
					<h2 className="text-sm font-medium">{t("issues.tabs.tags")} · {tags.length}</h2>
					<div className="flex flex-wrap gap-1.5">
						{tags.map(([key, value], index) => <Button key={index} asChild size="xs" variant="secondary" className="h-auto max-w-full py-1 text-left whitespace-normal">
							<Link to={`/o/${org}/issues?${new URLSearchParams({ query: tagQuery(key, value) })}`}><span className="min-w-0 wrap-anywhere"><span className="text-muted-foreground">{key} · </span>{value}</span></Link>
						</Button>)}
					</div>
				</section>}
				<EventAttachments org={org} project={project} eventId={eventId} />
			</aside>
		</div>
	);
}

function EventJsonCode({ event }: { event: Record<string, unknown> }) {
	const { t } = useTranslation();
	const code = JSON.stringify(event, null, 2);
	return code.length <= 50_000 ? <HighlightedCode code={code} language="json" firstLine={1} />
		: <EmptyState title={t("code.previewLimit")} />;
}
