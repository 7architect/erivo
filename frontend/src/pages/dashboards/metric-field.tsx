import { useQuery } from "@tanstack/react-query";
import { Controller, type Control } from "react-hook-form";
import { useTranslation } from "react-i18next";
import type { DashboardInput, DashboardWidget, StatsPeriod } from "@/entities/dashboard";
import { metricId, metricSummaryQuery } from "@/entities/metric";
import { ErrorAlert } from "@/components/error-alert";
import { Button } from "@/shared/ui/button";
import { OptionPicker } from "@/components/option-picker";
import { Field, FieldError, FieldLabel } from "@/shared/ui/field";
import { matchingMetrics } from "./widget-config";

export function MetricField({ org, widget, period, index, control, onIdentity }: {
	org: string;
	widget: DashboardWidget;
	period: StatsPeriod;
	index: number;
	control: Control<DashboardInput>;
	onIdentity: (type: string | null, unit: string | null) => void;
}) {
	const { t } = useTranslation();
	const project = widget.project_slug ?? "";
	const query = useQuery({ ...metricSummaryQuery(org, project, period), enabled: Boolean(project) });
	const items = query.data ?? [];
	const matches = matchingMetrics(widget, items);
	const selected = matches.length === 1 ? metricId(matches[0]) : undefined;
	return <Field>
		<FieldLabel htmlFor={`widget-metric-${index}`}>{t("dashboards.widget.metric")}</FieldLabel>
		<Controller name={`widgets.${index}.metric_name`} control={control} render={({ field, fieldState }) => <>
			<OptionPicker
				id={`widget-metric-${index}`}
				label={t("metrics.select")}
				placeholder={field.value || t("metrics.select")}
				items={items.map((item) => ({ value: metricId(item), label: [item.name, item.type, item.unit].filter(Boolean).join(" · ") }))}
				values={selected ? [selected] : []}
				onChange={([value]) => {
					const item = items.find((item) => metricId(item) === value);
					field.onChange(item?.name ?? null);
					onIdentity(item?.type ?? null, item?.unit ?? null);
				}}
				allowClear={false}
				disabled={!project || query.isPending}
			/>
			<FieldError errors={[fieldState.error]} />
			{!project ? <p className="text-xs text-muted-foreground">{t("dashboards.ui.selectProject")}</p>
				: query.error ? <>
					<ErrorAlert error={query.error} />
					<Button type="button" variant="outline" onClick={() => void query.refetch()}>{t("common.retry")}</Button>
				</> : query.isPending || !items.length ? <p role="status" className="text-xs text-muted-foreground">
					{t(query.isPending ? "common.loading" : "dashboards.ui.noMetrics")}
				</p> : null}
		</>} />
	</Field>;
}
