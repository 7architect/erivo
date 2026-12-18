import { StarsIcon } from "@solar-icons/react/linear/stars";
import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { toast } from "sonner";
import { ErrorAlert } from "@/components/error-alert";
import { StatusBadge } from "@/components/status-badge";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { unwrap, unwrapPage } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/shared/ui/accordion";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Spinner } from "@/shared/ui/spinner";
import { AnalysisPanel, EventLink } from "./analysis-panel";

const endpoint = "/api/0/issues/{issue_id}/investigations/";
type Run = components["schemas"]["InvestigationOut"];

export function AnalysisInvestigations({ issueId }: { issueId: number }) {
	const { t } = useTranslation();
	const client = useQueryClient();
	const queryKey = ["issues", issueId, "investigations"];
	const path = { issue_id: issueId };
	const history = useInfiniteQuery({
		queryKey,
		initialPageParam: "",
		queryFn: ({ pageParam, signal }) => unwrapPage(apiClient.GET(endpoint, {
			params: { path, query: { cursor: pageParam || undefined, limit: 5 } }, signal,
		})),
		getNextPageParam: page => page.next,
		refetchInterval: query => query.state.data?.pages[0].items[0]?.status === "running" ? 4000 : false,
	});
	const [latest, ...older] = history.data?.pages.flatMap(page => page.items) ?? [];
	const start = useMutation({
		mutationFn: () => unwrap(apiClient.POST(endpoint, { params: { path } })),
		onSuccess: run => {
			if (run.id === latest?.id) toast.info(t("analysis.reused"));
			return client.invalidateQueries({ queryKey });
		},
	});
	const busy = start.isPending || latest?.status === "running";
	return (
		<AnalysisPanel title={t("analysis.ai")} icon={<StarsIcon />} query={history} action={
			<Button size="sm" disabled={busy || !history.data} onClick={() => start.mutate()}>
				{busy && <Spinner aria-hidden />}
				{t(busy ? "analysis.running" : "analysis.start")}
			</Button>
		}>
			<ErrorAlert error={start.error} />
			{history.data && !latest && <p className="text-muted-foreground">{t("analysis.intro")}</p>}
			{latest && <div className="space-y-3" aria-live="polite">
				<RunLabel run={latest} />
				<Report run={latest} />
			</div>}
			{older.length > 0 && <div className="border-t pt-3">
				<h4 className="font-medium">{t("analysis.history")}</h4>
				<Accordion type="single" collapsible>
					{older.map(run => (
						<AccordionItem key={run.id} value={String(run.id)}>
							<AccordionTrigger><RunLabel run={run} /></AccordionTrigger>
							<AccordionContent><Report run={run} /></AccordionContent>
						</AccordionItem>
					))}
				</Accordion>
				{history.hasNextPage && <Button variant="outline" size="sm" disabled={history.isFetching} onClick={() => history.fetchNextPage()}>
					{history.isFetchingNextPage && <Spinner aria-hidden />}{t("analysis.more")}
				</Button>}
			</div>}
		</AnalysisPanel>
	);
}

function RunLabel({ run }: { run: Run }) {
	const { t } = useTranslation();
	const format = useFormatters();
	return (
		<span className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
			<StatusBadge tone={run.status === "completed" ? "success" : run.status === "running" ? "info" : "warning"}>
				{t(`analysis.status.${run.status}`)}
			</StatusBadge>
			<time dateTime={run.created_at}>{format.dateTime(run.created_at)}</time>
			{t(`analysis.trigger.${run.trigger}`)}
		</span>
	);
}

function Report({ run }: { run: Run }) {
	const { t } = useTranslation();
	const { org } = useParams();
	const format = useFormatters();
	const report = run.report;
	if (!report) return <p className="text-muted-foreground">{t(run.status === "running" ? "analysis.running" : "analysis.interrupted")}</p>;
	const checks = new Set([...(report.provider_priorities ?? []), ...report.recommendations]);
	return (
		<div className="space-y-3">
			<div className="space-y-2 rounded-md bg-muted/50 p-3">
				<h4 className="font-medium">{t("analysis.checks")}</h4>
				<ol className="list-decimal space-y-1 pl-5">
					{Array.from(checks, check => <li key={check}>{t(`analysis.next.${check}`)}</li>)}
				</ol>
				<div className="text-xs text-muted-foreground">{t(`analysis.provider.${report.provider_status ?? "disabled"}`)}</div>
			</div>
			<div className="space-y-1">
				<h4 className="font-medium">{t("analysis.evidence")}</h4>
				<div>{t("analysis.times", { n: format.number(report.times_seen) })}</div>
				<div className="text-xs text-muted-foreground">{format.dateTime(report.first_seen)} – {format.dateTime(report.last_seen)}</div>
				{report.last_regression_at && <div>{t("analysis.regression", { date: format.dateTime(report.last_regression_at) })}</div>}
				{report.multiple_sampled_releases && <div>{t("analysis.multiple")}</div>}
			</div>
			{report.deployments.length > 0 && <div className="space-y-1">
				<h5 className="text-xs text-muted-foreground">{t("analysis.deployments")}</h5>
				{report.deployments.map(({ environment, release }, index) => (
					<div key={index} className="flex flex-wrap gap-2">
						{environment && <span>{environment}</span>}
						{release && <Link className="underline underline-offset-2" to={`/o/${org}/releases/${encodeURIComponent(release)}`}>{release}</Link>}
					</div>
				))}
			</div>}
			{!report.events.length && <div className="text-muted-foreground">{t("analysis.noEvents")}</div>}
			{report.events.map(event => (
				<div className="space-y-2 border-t pt-3 text-xs" key={event.event_id}>
					<div className="flex flex-wrap justify-between gap-1">
						<EventLink id={event.event_id} />
						<time className="text-muted-foreground" dateTime={event.timestamp}>{format.dateTime(event.timestamp)}</time>
					</div>
					{!event.frames.length && <div className="text-muted-foreground">{t("analysis.noFrames")}</div>}
					{event.frames.map((frame, index) => (
						<div key={index} className="flex flex-wrap items-baseline gap-1.5">
							{frame.in_app && <Badge variant="secondary">{t("analysis.appFrame")}</Badge>}
							<code>{frame.function}</code>
							<code className="text-muted-foreground">{frame.filename}{frame.line != null && `:${frame.line}`}</code>
						</div>
					))}
				</div>
			))}
		</div>
	);
}
