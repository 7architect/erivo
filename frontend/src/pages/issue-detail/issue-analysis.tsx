import { LayersIcon } from "@solar-icons/react/linear/layers";
import { UsersGroupRoundedIcon } from "@solar-icons/react/linear/users-group-rounded";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { StatCard } from "@/components/stat-card";
import { TimeSeriesChart } from "@/components/time-series-chart";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { unwrap } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { parseApiDate } from "@/shared/lib/format";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/shared/ui/accordion";
import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import { Progress } from "@/shared/ui/progress";
import { AnalysisAutoFix } from "./analysis-autofix";
import { AnalysisInvestigations } from "./analysis-investigations";
import { AnalysisPanel } from "./analysis-panel";
import { AnalysisSuspects } from "./analysis-suspects";

const periods = ["24h", "7d", "14d", "30d"] as const;

export function IssueAnalysis({ issueId }: { issueId: number }) {
	return (
		<div key={issueId} className="@container">
			<div className="grid items-start gap-3 @4xl:grid-cols-2">
				<div className="min-w-0 space-y-3">
					<Impact issueId={issueId} />
				</div>
				<div className="min-w-0 space-y-3">
					<AnalysisInvestigations issueId={issueId} />
					<AnalysisAutoFix issueId={issueId} />
					<AnalysisSuspects issueId={issueId} />
				</div>
			</div>
		</div>
	);
}

function Impact({ issueId }: { issueId: number }) {
	const { t } = useTranslation();
	const { org } = useParams();
	const [period, setPeriod] = useState<typeof periods[number]>("7d");
	const [environment, setEnvironment] = useState("");
	const [draft, setDraft] = useState("");
	const impact = useQuery({
		queryKey: ["issues", issueId, "impact", period, environment],
		queryFn: ({ signal }) => unwrap(apiClient.GET("/api/0/issues/{issue_id}/impact/", {
			params: { path: { issue_id: issueId }, query: { period, environment: environment || undefined } }, signal,
		})),
	});
	const similar = impact.data?.similarIssues;
	return <>
		<AnalysisPanel title={t("analysis.impact")} icon={<UsersGroupRoundedIcon />} query={impact} action={
			<NativeSelect size="sm" aria-label={t("analysis.period")} value={period} onChange={event => {
				const selected = periods.find(value => value === event.target.value);
				if (selected) setPeriod(selected);
			}}>
				{periods.map(value => <NativeSelectOption key={value} value={value}>{t(`analysis.${value}`)}</NativeSelectOption>)}
			</NativeSelect>
		}>
			<form className="flex flex-wrap gap-2" onSubmit={event => {
				event.preventDefault();
				setEnvironment(draft);
			}}>
				<Input type="search" className="min-w-28 flex-1" value={draft} maxLength={512}
					aria-label={t("analysis.environment")} placeholder={t("analysis.all")} onChange={event => setDraft(event.target.value)} />
				<Button variant="outline" disabled={draft === environment}>{t("analysis.apply")}</Button>
			</form>
			{environment && <p className="text-xs text-muted-foreground">{t("analysis.environment")}: {environment}</p>}
			{impact.data && <ImpactSummary data={impact.data} />}
		</AnalysisPanel>
		{similar && <AnalysisPanel title={t("analysis.similar")} icon={<LayersIcon />} query={impact}>
			<p className="text-muted-foreground">{t(similar.length ? "analysis.similarHint" : "analysis.noSimilar")}</p>
			<ul className="divide-y">
				{similar.map(issue => (
					<li key={issue.id}>
						<Link className="flex flex-wrap items-baseline justify-between gap-2 py-2 hover:underline" to={`/o/${org}/issues/${issue.id}`}>
							<code>{issue.shortId}</code>
							<span className="text-xs text-muted-foreground">{t(`analysis.${issue.reason}`)}</span>
						</Link>
					</li>
				))}
			</ul>
		</AnalysisPanel>}
	</>;
}

function ImpactSummary({ data }: { data: components["schemas"]["ImpactOut"] }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const { current, previous, eventDelta, userDelta } = data;
	const { quality } = current;
	const dimensions = (["releases", "environments", "browsers", "operatingSystems", "topTags"] as const)
		.filter(key => current[key].length);
	function comparison(value: number, delta: number) {
		return `${t("analysis.previous", { n: format.number(value) })} (${delta > 0 ? "+" : ""}${format.number(delta)})`;
	}
	return <>
		<div className="text-xs text-muted-foreground">{format.dateTime(current.start)} – {format.dateTime(current.end)}</div>
		<div className="grid gap-2 @2xl:grid-cols-2">
			<StatCard label={t("analysis.users")} value={current.users == null ? "—" : format.number(current.users)}
				hint={userDelta != null && previous.users != null ? comparison(previous.users, userDelta) : undefined} />
			<StatCard label={t("analysis.events")} value={format.number(current.events)} hint={comparison(previous.events, eventDelta)} />
		</div>
		{current.events > 0 ? <TimeSeriesChart className="h-36" variant="bars" label={t("analysis.events")}
			data={current.series.map(point => ({ at: parseApiDate(point.start), value: point.events }))} />
			: <p className="text-muted-foreground">{t("analysis.noImpact")}</p>}
		<div className="space-y-1 text-xs leading-relaxed text-muted-foreground">
			{quality.payloadCoverage != null && <p>{t("analysis.coverage", {
				saved: format.number(quality.storedEvents), total: format.number(current.events),
				percent: format.percent(quality.payloadCoverage),
				identified: quality.identifiedEvents == null ? "—" : format.number(quality.identifiedEvents),
			})}</p>}
			{current.events > 0 && (current.users == null || quality.usersPartial) && (
				<p>{t(current.users == null ? "analysis.unknownUsers" : "analysis.partialUsers")}</p>
			)}
			<p>{t("analysis.scope")}</p>
		</div>
		{dimensions.length > 0 && <div className="border-t pt-3">
			<h4 className="font-medium">{t("analysis.breakdown")}</h4>
			<Accordion type="single" collapsible>
				{dimensions.map(key => (
					<AccordionItem value={key} key={key}>
						<AccordionTrigger>{t(`analysis.${key}`)}</AccordionTrigger>
						<AccordionContent>
							<ul className="space-y-2">
								{current[key].map(item => {
									const label = "key" in item ? `${item.key}: ${item.value}` : item.value;
									return (
										<li key={label} className="space-y-1">
											<div className="flex justify-between gap-3 text-xs"><span>{label}</span><span className="tabular-nums">{format.number(item.events)}</span></div>
											<Progress aria-label={label} value={100 * item.events / current.events} />
										</li>
									);
								})}
							</ul>
						</AccordionContent>
					</AccordionItem>
				))}
			</Accordion>
		</div>}
	</>;
}
