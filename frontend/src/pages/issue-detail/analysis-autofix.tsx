import { CodeSquareIcon } from "@solar-icons/react/linear/code-square";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ErrorAlert } from "@/components/error-alert";
import { StatusBadge, type Tone } from "@/components/status-badge";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { unwrap } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import {
	Accordion,
	AccordionContent,
	AccordionItem,
	AccordionTrigger,
} from "@/shared/ui/accordion";
import { Button } from "@/shared/ui/button";
import { Spinner } from "@/shared/ui/spinner";
import { AnalysisPanel } from "./analysis-panel";
import { isActiveRun, pullRequestLink } from "./autofix-run";

const endpoint = "/api/0/issues/{issue_id}/autofix/";
type Run = components["schemas"]["AutoFixRunOut"];
const tones: Record<Run["status"], Tone> = {
	queued: "warning",
	running: "info",
	succeeded: "success",
	failed: "danger",
	cancelled: "neutral",
};

export function AnalysisAutoFix({ issueId }: { issueId: number }) {
	const { t } = useTranslation();
	const client = useQueryClient();
	const queryKey = ["issues", issueId, "autofix"];
	const params = { path: { issue_id: issueId } };
	const history = useQuery({
		queryKey,
		queryFn: ({ signal }) => unwrap(apiClient.GET(endpoint, { params, signal })),
		refetchInterval: query => (query.state.data?.items.some(isActiveRun) ? 5000 : false),
	});
	const start = useMutation({
		mutationFn: () => unwrap(apiClient.POST(endpoint, { params })),
		onSettled: () => client.invalidateQueries({ queryKey }),
	});
	const data = history.data;
	const [latest, ...older] = data?.items ?? [];
	const busy = start.isPending || data?.items.some(isActiveRun);
	return (
		<AnalysisPanel
			title={t("autofix.title")}
			icon={<CodeSquareIcon />}
			query={history}
			action={
				data?.can_start &&
				data.mode !== "disabled" && (
					<Button size="sm" disabled={busy || history.isError} onClick={() => start.mutate()}>
						{busy && <Spinner aria-hidden />}
						{t("autofix.start")}
					</Button>
				)
			}
		>
			<ErrorAlert error={start.isError && t("autofix.startError")} />
			{data && <p className="text-muted-foreground">{t(`autofix.info.${data.mode}`)}</p>}
			{latest && (
				<div className="space-y-2" aria-live="polite">
					<RunLabel run={latest} />
					<Result run={latest} />
				</div>
			)}
			{older.length > 0 && (
				<div className="border-t pt-3">
					<h4 className="font-medium">{t("autofix.history")}</h4>
					<Accordion type="single" collapsible>
						{older.map(run => (
							<AccordionItem key={run.id} value={String(run.id)}>
								<AccordionTrigger>
									<RunLabel run={run} />
								</AccordionTrigger>
								<AccordionContent>
									<Result run={run} />
								</AccordionContent>
							</AccordionItem>
						))}
					</Accordion>
				</div>
			)}
		</AnalysisPanel>
	);
}

function RunLabel({ run }: { run: Run }) {
	const { t } = useTranslation();
	const format = useFormatters();
	return (
		<span className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
			<StatusBadge tone={tones[run.status]} live={isActiveRun(run)}>
				{t(`autofix.status.${run.status}`)}
			</StatusBadge>
			<time dateTime={run.created_at}>{format.dateTime(run.created_at)}</time>
			{t(`autofix.trigger.${run.trigger}`, { defaultValue: run.trigger })}
		</span>
	);
}

function Result({ run }: { run: Run }) {
	const { t } = useTranslation();
	const pr = pullRequestLink(run.pr_url);
	return (
		<div className="space-y-2">
			{run.attempt > 0 && (
				<div className="text-xs text-muted-foreground">
					{t("autofix.attempt", { n: run.attempt })}
				</div>
			)}
			{run.summary && <p className="whitespace-pre-wrap">{run.summary}</p>}
			{run.reason && (
				<p className="text-muted-foreground">{t("autofix.reason", { reason: run.reason })}</p>
			)}
			{pr && (
				<Button asChild size="sm" variant="outline">
					<a href={pr.href} target="_blank" rel="noopener noreferrer">
						{t("autofix.pr", { number: pr.number })}
					</a>
				</Button>
			)}
		</div>
	);
}
