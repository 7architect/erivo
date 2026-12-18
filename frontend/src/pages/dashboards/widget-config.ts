import { z } from "zod";
import { statsPeriods, widgetTypes, type DashboardConfig, type DashboardWidget, type StatsPeriod } from "@/entities/dashboard";
import type { MetricSummary } from "@/entities/metric";
import { compileFormula } from "./formula";

const displayModes = ["auto", "number", "line", "bars", "distribution", "donut"] as const;
export const widgetWidths = ["auto", "half", "full"] as const;
export const numberFormats = ["decimal", "percent", "duration"] as const;

const widgetSchema = z.object({
	type: z.enum(widgetTypes),
	title: z.string().trim().min(1),
	project_slug: z.string().nullish(),
	metric_name: z.string().nullish(),
	metric_type: z.string().nullish(),
	metric_unit: z.string().nullish(),
	display: z.enum(displayModes),
	width: z.enum(widgetWidths),
	formula: z.string().trim().max(256).nullish(),
	number_format: z.enum(numberFormats),
});

export const dashboardSchema = z.object({
	name: z.string().trim().min(1).max(100),
	shared: z.boolean(),
	widgets: z.array(widgetSchema).min(1),
});

export const emptyWidget: DashboardWidget = {
	type: "issues", title: "", display: "auto", width: "auto", number_format: "decimal",
};

export function parseWidgets(dashboard?: DashboardConfig) {
	return (dashboard?.widgets ?? []).flatMap((widget) => {
		const parsed = widgetSchema.safeParse({
			...widget,
			display: widget.display ?? "auto",
			width: widget.width ?? "auto",
			number_format: widget.number_format ?? "decimal",
		});
		return parsed.success ? [parsed.data] : [];
	});
}

type Display = DashboardWidget["display"];

export function widgetDisplays(widget: DashboardWidget): Display[] {
	switch (widget.type) {
		case "metric": return ["auto", "number", "line", "bars"];
		case "outcomes": return ["auto", "number", "line", "bars", "distribution", "donut"];
		case "issue_status": return ["auto", "distribution", "donut"];
		case "latency": return ["auto", "distribution"];
		case "formula":
			return compileFormula(widget.formula ?? "")?.canPlot ? ["auto", "number", "line", "bars"] : ["auto", "number"];
		default: return ["auto", "number"];
	}
}

export function widgetDisplay(widget: DashboardWidget): Exclude<Display, "auto"> {
	if (widget.display !== "auto" && widgetDisplays(widget).includes(widget.display)) return widget.display;
	switch (widget.type) {
		case "metric": return "line";
		case "outcomes": return "bars";
		case "issue_status": return "donut";
		case "latency": return "distribution";
		default: return "number";
	}
}

export function widgetWidth(widget: DashboardWidget) {
	if (widget.width === "full") return "min-w-0 col-span-full";
	if (widget.width === "half" || widgetDisplay(widget) !== "number") return "min-w-0 @4xl/dashboard:col-span-2";
	return "min-w-0";
}

export function matchingMetrics(widget: DashboardWidget, metrics: MetricSummary[]) {
	return metrics.filter((metric) => metric.name === widget.metric_name
		&& (!widget.metric_type || metric.type === widget.metric_type && metric.unit === (widget.metric_unit ?? null)));
}

export function projectsWithIngestion(widgets: DashboardWidget[]) {
	return new Set(widgets
		.filter((widget) => (widget.type === "outcomes" || widget.type === "formula") && ["line", "bars"].includes(widgetDisplay(widget)))
		.map((widget) => widget.project_slug ?? ""));
}

export function dashboardPeriod(params: URLSearchParams): StatsPeriod {
	return statsPeriods.find((period) => period === params.get("period")) ?? "24h";
}
