import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { RelativeTime } from "@/components/relative-time";
import { StatusBadge } from "@/components/status-badge";
import type { AlertRule } from "@/entities/alert";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { unwrap } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/shared/ui/accordion";
import { Button } from "@/shared/ui/button";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import { Skeleton } from "@/shared/ui/skeleton";

type Project = { org: string; project: string };
type Incident = components["schemas"]["IncidentOut"];

function Evaluation({ data }: { data: Incident["evaluation"] }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const values = [
		["value", data.value], ["previous", data.previous_value], ["compared", data.compared_value], ["users", data.users],
	] as const;
	return <span className="flex flex-wrap gap-x-4 gap-y-1 text-xs font-normal text-muted-foreground tabular-nums">
		{data.no_data && <span>{t("alerts.incident.missing")}</span>}
		{values.map(([key, value]) => value != null && <span key={key}>
			{t(`alerts.incident.${key}`)}: <span className="text-foreground">{format.number(value)}</span>
		</span>)}
	</span>;
}

function Timeline({ org, project, incident }: Project & { incident: Incident }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const detail = useQuery({
		queryKey: ["alerts", org, project, "incidents", incident.id, incident.status],
		queryFn: () => unwrap(apiClient.GET("/api/0/projects/{org}/{project}/incidents/{incident_id}/", {
			params: { path: { org, project, incident_id: incident.id } },
		})),
		refetchInterval: incident.status === "open" ? 15_000 : false,
	});
	return <div className="space-y-3 rounded-lg bg-muted/40 p-3">
		{incident.issue_id != null && <Link to={`../issues/${incident.issue_id}`}>{t("alerts.incident.issue", { id: incident.issue_id })}</Link>}
		{detail.isPending && <Skeleton className="h-16" />}
		{detail.isError && <><ErrorAlert error={detail.error} /><Button variant="outline" onClick={() => void detail.refetch()}>{t("common.retry")}</Button></>}
		<ol className="space-y-4 border-l pl-4">
			{detail.data?.transitions.map((event) => <li key={`${event.at}-${event.type}`} className="relative space-y-1">
				<span className="absolute top-1.5 -left-[1.3rem] size-2 rounded-full bg-muted-foreground" />
				<div className="flex flex-wrap items-baseline gap-x-3">
					<strong>{t(`alerts.incident.${event.type}`)}</strong>
					<time className="text-xs text-muted-foreground" dateTime={event.at}>{format.dateTime(event.at)}</time>
				</div>
				<div>{t(`alerts.incident.reason.${event.reason}`, { defaultValue: event.reason })}</div>
				<Evaluation data={event.evaluation} />
			</li>)}
		</ol>
	</div>;
}

const limit = 25;

export function Incidents({ org, project, rules }: Project & { rules: AlertRule[] }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const [status, setStatus] = useState<Incident["status"]>();
	const [ruleId, setRuleId] = useState<number>();
	const list = useInfiniteQuery({
		queryKey: ["alerts", org, project, "incidents", { status, ruleId }],
		initialPageParam: undefined,
		queryFn: ({ pageParam }: { pageParam: number | undefined }) => unwrap(apiClient.GET("/api/0/projects/{org}/{project}/incidents/", {
			params: { path: { org, project }, query: { status, rule_id: ruleId, before: pageParam, limit } },
		})),
		getNextPageParam: (page) => page.length === limit ? page.at(-1)?.id : undefined,
		refetchInterval: (query) => query.state.data?.pages.length === 1 ? 15_000 : false,
	});
	const rows = list.data?.pages.flat();
	return <div className="space-y-3">
		<p className="text-sm text-muted-foreground">{t("alerts.incident.about")}</p>
		<div className="flex flex-wrap items-center gap-2">
			<NativeSelect aria-label={t("alerts.columns.status")} value={status ?? ""} onChange={({ target: { value } }) => {
				setStatus(value === "open" || value === "recovered" ? value : undefined);
			}}>
				<NativeSelectOption value="">{t("alerts.incident.all")}</NativeSelectOption>
				<NativeSelectOption value="open">{t("alerts.incident.open")}</NativeSelectOption>
				<NativeSelectOption value="recovered">{t("alerts.incident.recovered")}</NativeSelectOption>
			</NativeSelect>
			<NativeSelect className="max-w-full sm:max-w-xs" aria-label={t("alerts.rules")} value={ruleId ?? ""}
				onChange={(event) => setRuleId(Number(event.target.value) || undefined)}>
				<NativeSelectOption value="">{t("alerts.incident.rules")}</NativeSelectOption>
				{rules.filter(({ kind }) => kind === "metric" || kind === "event_frequency").map(({ id, name }) => (
					<NativeSelectOption key={id} value={id}>{name}</NativeSelectOption>
				))}
			</NativeSelect>
			<Button size="sm" variant="outline" className="sm:ml-auto" disabled={list.isFetching} onClick={() => void list.refetch()}>{t("common.refresh")}</Button>
		</div>
		{list.isPending && <Skeleton className="h-24" />}
		{list.isError && <ErrorAlert error={list.error} />}
		{rows?.length === 0 && <EmptyState title={t("alerts.incident.empty")} />}
		{Boolean(rows?.length) && <Accordion type="single" collapsible className="rounded-xl border bg-card px-3">
			{rows?.map((row) => <AccordionItem key={row.id} value={String(row.id)}>
				<AccordionTrigger className="min-w-0 items-center py-4 [overflow-wrap:anywhere]">
					<span className="min-w-0 grow space-y-2">
						<span className="flex flex-wrap items-center gap-2">
							<StatusBadge tone={row.status === "open" ? "danger" : "success"}>{t(`alerts.incident.${row.status}`)}</StatusBadge>
							<span>{row.rule_name}</span>
							<span className="text-xs font-normal text-muted-foreground">{t("alerts.incident.id", { id: row.id })}</span>
						</span>
						<Evaluation data={row.evaluation} />
						<span className="flex flex-wrap gap-x-3 text-xs font-normal text-muted-foreground">
							<span>{t("alerts.incident.open")}: <RelativeTime value={row.opened_at} /></span>
							{row.recovered_at && <span>{t("alerts.incident.recovered")}: <RelativeTime value={row.recovered_at} /></span>}
							{row.status === "open" && row.escalation_due_at && <span>{t("alerts.incident.due", { time: format.dateTime(row.escalation_due_at) })}</span>}
						</span>
					</span>
				</AccordionTrigger>
				<AccordionContent><Timeline org={org} project={project} incident={row} /></AccordionContent>
			</AccordionItem>)}
		</Accordion>}
		{list.hasNextPage && <Button variant="outline" disabled={list.isFetching} onClick={() => void list.fetchNextPage()}>
			{t(list.isFetchingNextPage ? "common.loading" : "alerts.incident.more")}
		</Button>}
	</div>;
}
