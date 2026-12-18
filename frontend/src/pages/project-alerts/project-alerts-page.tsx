import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { toast } from "sonner";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { DataTable } from "@/components/data-table";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { RelativeTime } from "@/components/relative-time";
import { SearchField } from "@/components/search-field";
import { StatusBadge, type Tone } from "@/components/status-badge";
import {
	alertDeliveriesQuery, alertRuleApi, alertRulesQuery,
	type AlertDelivery, type AlertRule, type AlertRuleInput,
} from "@/entities/alert";
import { ApiError } from "@/shared/api/unwrap";
import { Button } from "@/shared/ui/button";
import { Field, FieldLabel } from "@/shared/ui/field";
import { Item, ItemActions, ItemContent, ItemGroup } from "@/shared/ui/item";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import { Skeleton } from "@/shared/ui/skeleton";
import { Switch } from "@/shared/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import { AlertRuleDialog } from "./alert-rule-dialog";
import { Incidents } from "./incidents";
import { channelTypes, incidentSettings } from "./rule-form";

const deliveryTone: Record<string, Tone> = { delivered: "success", sent: "success", failed: "danger", pending: "warning" };

function RuleSummary({ rule }: { rule: AlertRule }) {
	const { t } = useTranslation();
	const { kind, filters } = rule;
	const conditions = [t(`alerts.kinds.${kind}`, { defaultValue: kind })];
	if (kind === "uptime") conditions.push(t("alerts.allMonitors"));
	if (kind === "event_frequency") conditions.push(t(filters.scope === "project" ? "alerts.perProject" : "alerts.perIssue"));
	if (kind === "metric") {
		const metric = String(filters.metric ?? "error_rate");
		conditions.push(t(`alerts.metrics.${metric}`, { defaultValue: metric }));
	}
	if (kind === "event_frequency" || kind === "metric") {
		const { operator, comparison, escalation_minutes, recovery_threshold } = incidentSettings(filters.incident);
		const high = operator === "gte";
		const unit = comparison === "percent_change" || (comparison === "absolute" && kind === "metric" && (!filters.metric || filters.metric === "error_rate")) ? "%" : "";
		if (comparison !== "absolute") conditions.push(t(`alerts.incident.${comparison}`));
		conditions.push(t("alerts.incident.summary", {
			operator: high ? "≥" : "≤", threshold: rule.threshold, unit, minutes: rule.window_minutes,
		}));
		conditions.push(t("alerts.incident.resolve", {
			operator: recovery_threshold == null ? (high ? "<" : ">") : (high ? "≤" : "≥"),
			value: recovery_threshold ?? rule.threshold, unit,
		}));
		if (escalation_minutes) conditions.push(t("alerts.incident.after", { minutes: escalation_minutes }));
	}
	if (filters.level) conditions.push(String(filters.level));
	if (filters.environment) conditions.push(`${t("issues.environment")}: ${filters.environment}`);
	if (filters.tags && typeof filters.tags === "object") {
		for (const [key, value] of Object.entries(filters.tags)) conditions.push(`${key}=${value}`);
	}
	return <p>{conditions.join(" · ")}</p>;
}

function DeliveryContext({ payload }: { payload: AlertDelivery["payload"] }) {
	const { t } = useTranslation();
	if (payload.kind === "cron" && typeof payload.monitor_id === "number") {
		return <Link className="underline underline-offset-2" to={`../cron?monitor=${payload.monitor_id}`}>
			{String(payload.monitor_slug)} · {String(payload.environment)} · {t(payload.status === "recovered" ? "alerts.incident.recovered" : "alerts.incident.failed")}
			{typeof payload.check_in_status === "string" && ` (${t(`alerts.incident.check.${payload.check_in_status}`, { defaultValue: payload.check_in_status })})`}
		</Link>;
	}
	if (payload.kind === "uptime" && typeof payload.monitor_slug === "string") {
		return <Link className="underline underline-offset-2" to={`../uptime?monitor=${encodeURIComponent(payload.monitor_slug)}`}>
			{payload.monitor_slug} · {t(payload.status === "recovered" ? "alerts.recovered" : "alerts.down")}
		</Link>;
	}
	if (typeof payload.incident_id === "number" && typeof payload.transition === "string") {
		return <p>{t("alerts.incident.id", { id: payload.incident_id })} · {t(`alerts.incident.${payload.transition}`)}</p>;
	}
	return typeof payload.title === "string" && <p className="text-muted-foreground">{payload.title}</p>;
}

export function ProjectAlertsPage() {
	const { org = "", project = "" } = useParams();
	return <ProjectAlerts key={`${org}/${project}`} org={org} project={project} />;
}

function ProjectAlerts({ org, project }: { org: string; project: string }) {
	const { t } = useTranslation();
	const queryClient = useQueryClient();
	const [editing, setEditing] = useState<AlertRule | null>();
	const [search, setSearch] = useState("");
	const [channel, setChannel] = useState("");
	const [errorsOnly, setErrorsOnly] = useState(false);
	const rules = useQuery(alertRulesQuery(org, project));
	const deliveries = useQuery(alertDeliveriesQuery(org, project));
	const invalidate = () => queryClient.invalidateQueries({ queryKey: ["alerts", org, project] });
	const save = useMutation({
		mutationFn: (body: AlertRuleInput) => editing
			? alertRuleApi.update(org, project, editing.id, body)
			: alertRuleApi.create(org, project, body),
		onSuccess: async () => {
			await invalidate();
			toast.success(t("common.updated"));
			setEditing(undefined);
		},
	});
	const remove = useMutation({
		mutationFn: (ruleId: number) => alertRuleApi.remove(org, project, ruleId),
		onSuccess: invalidate,
	});
	const test = useMutation({
		mutationFn: (ruleId: number) => alertRuleApi.test(org, project, ruleId),
		onSuccess: () => toast.success(t("alerts.testSent")),
	});
	const openDialog = (rule: AlertRule | null) => {
		save.reset();
		if (!test.isPending) test.reset();
		setEditing(rule);
	};
	const visible = rules.data?.filter((rule) => rule.name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
	const all = deliveries.data ?? [];
	const history = all.filter((item) => !channel || item.payload.channel_type === channel);
	const errors = history.filter((item) => item.error || item.status === "failed");
	const deliveryColumns: ColumnDef<AlertDelivery>[] = [
		{
			accessorKey: "rule_name", header: t("alerts.columns.name"), meta: { className: "whitespace-normal [overflow-wrap:anywhere]" },
			cell: ({ row: { original: item } }) => <>
				<p className="font-medium">{item.rule_name ?? "—"}</p>
				<DeliveryContext payload={item.payload} />
				{typeof item.payload.channel_type === "string" && <p className="text-xs text-muted-foreground">{t(`alerts.channel.types.${item.payload.channel_type}`)}</p>}
				<div className="sm:hidden"><RelativeTime value={item.created_at} /></div>
			</>,
		},
		{
			accessorKey: "status", header: t("alerts.columns.status"), meta: { className: "whitespace-normal [overflow-wrap:anywhere]" },
			cell: ({ row: { original: item } }) => <div className="space-y-1">
				<StatusBadge tone={deliveryTone[item.status] ?? "neutral"}>{t(`alerts.deliveryStatus.${item.status}`, { defaultValue: item.status })}</StatusBadge>
				<p className="text-xs text-muted-foreground">{t("alerts.deliveries.attempts")}: {item.attempts}</p>
				{item.error && <p className="text-destructive">{t("alerts.deliveries.error")}: {item.error}</p>}
			</div>,
		},
		{ accessorKey: "created_at", header: t("alerts.deliveries.time"), cell: ({ row }) => <RelativeTime value={row.original.created_at} /> },
	];

	return (
		<div className="space-y-6">
			<PageHeader title={t("alerts.title")} description={t("alerts.description")} actions={
				<Button onClick={() => openDialog(null)}>{t("alerts.create")}</Button>
			} />
			<Tabs defaultValue="rules">
				<TabsList className="max-w-full *:px-2 *:text-xs sm:*:text-sm">
					<TabsTrigger value="rules">{t("alerts.rules")}</TabsTrigger>
					<TabsTrigger value="incidents">{t("alerts.incident.title")}</TabsTrigger>
					<TabsTrigger value="deliveries">{t("alerts.incident.history")}</TabsTrigger>
				</TabsList>
				<TabsContent value="rules" className="space-y-3">
					<SearchField className="max-w-sm" label={t("alerts.searchRules")} value={search} onChange={setSearch} />
					{rules.isPending && <Skeleton className="h-24" />}
					{rules.isError && <><ErrorAlert error={rules.error} /><Button variant="outline" onClick={() => void rules.refetch()}>{t("common.retry")}</Button></>}
					{visible?.length === 0 && <EmptyState title={t(search.trim() ? "common.noResults" : "alerts.empty")} />}
					{Boolean(visible?.length) && <p className="text-sm text-muted-foreground">{t("alerts.testHint")}</p>}
					<ItemGroup>
						{visible?.map((rule) => (
							<Item role="listitem" key={rule.id} variant="outline" className="[overflow-wrap:anywhere]">
								<ItemContent className="min-w-0 basis-72">
									<div className="flex flex-wrap items-center gap-2">
										<h3 className="font-medium">{rule.name}</h3>
										<StatusBadge tone={rule.is_active ? "success" : "neutral"}>{rule.is_active ? t("projects.active") : t("projects.inactive")}</StatusBadge>
									</div>
									<RuleSummary rule={rule} />
									<p className="text-xs text-muted-foreground">{t("alerts.channels")}: {rule.actions.map(({ type }) => t(`alerts.channel.types.${type}`, { defaultValue: String(type) })).join(", ")}</p>
								</ItemContent>
								<ItemActions role="group" aria-label={rule.name} className="flex-wrap">
									{rule.actions.some(({ type }) => type === "jira" || type === "linear" || type === "pagerduty") ? <ConfirmDialog
										trigger={<Button variant="outline" size="sm" disabled={test.isPending}>{t("alerts.test")}</Button>}
										title={t("alerts.externalTest")} description={t("alerts.testHint")} confirmLabel={t("alerts.test")}
										pending={test.isPending} onConfirm={() => test.mutateAsync(rule.id)}
									/> : <Button variant="outline" size="sm" disabled={test.isPending} onClick={() => test.mutate(rule.id)}>
										{test.isPending && test.variables === rule.id ? t("common.loading") : t("alerts.test")}
									</Button>}
									<Button variant="outline" size="sm" onClick={() => openDialog(rule)}>{t("common.edit")}</Button>
									<ConfirmDialog
										trigger={<Button variant="destructive" size="sm">{t("common.delete")}</Button>}
										title={<span className="[overflow-wrap:anywhere]">{t("alerts.removeTitle", { name: rule.name })}</span>}
										description={t("alerts.removeHistory")}
										pending={remove.isPending}
										onConfirm={() => remove.mutateAsync(rule.id)}
									/>
								</ItemActions>
								{test.variables === rule.id && test.isError && <ErrorAlert
									title={test.error instanceof ApiError && test.error.code === "delivery_failed" ? t("alerts.testError") : t("alerts.test")}
									error={test.error}
								/>}
							</Item>
						))}
					</ItemGroup>
				</TabsContent>
				<TabsContent value="incidents">
					<Incidents org={org} project={project} rules={rules.data ?? []} />
				</TabsContent>
				<TabsContent value="deliveries" className="space-y-3">
					<p className="text-sm text-muted-foreground">{t("alerts.historyHint")}</p>
					<div className="flex flex-wrap items-center justify-between gap-2">
						{(channel || all.some((item) => item.payload.channel_type)) && <NativeSelect aria-label={t("alerts.channels")} value={channel} onChange={(event) => setChannel(event.target.value)}>
							<NativeSelectOption value="">{t("alerts.incident.channels")}</NativeSelectOption>
							{channelTypes.map((type) => <NativeSelectOption key={type} value={type}>{t(`alerts.channel.types.${type}`)}</NativeSelectOption>)}
						</NativeSelect>}
						<Field orientation="horizontal" className="w-auto">
							<Switch id="errors-only" checked={errorsOnly} onCheckedChange={setErrorsOnly} />
							<FieldLabel htmlFor="errors-only">{t("alerts.errorsOnly")} ({errors.length})</FieldLabel>
						</Field>
						<Button size="sm" variant="outline" disabled={deliveries.isFetching} onClick={() => void deliveries.refetch()}>{t("common.refresh")}</Button>
					</div>
					<DataTable columns={deliveryColumns} data={errorsOnly ? errors : history} mobileHiddenColumns={["created_at"]}
						isLoading={deliveries.isPending} error={deliveries.error} onRetry={() => void deliveries.refetch()}
						emptyMessage={t(errorsOnly || channel ? "common.noResults" : "alerts.deliveries.empty")} />
				</TabsContent>
			</Tabs>
			{editing !== undefined && <AlertRuleDialog rule={editing} pending={save.isPending} error={save.error}
				onClose={() => setEditing(undefined)} onSubmit={save.mutate} />}
		</div>
	);
}
