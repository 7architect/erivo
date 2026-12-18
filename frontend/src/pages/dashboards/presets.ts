import type { TFunction } from "i18next";
import type { DashboardInput, DashboardWidget } from "@/entities/dashboard";
import { emptyWidget } from "./widget-config";

export const presetNames = ["overview", "performance", "ingestion"] as const;

export function dashboardPreset(name: string | null, t: TFunction): DashboardInput | undefined {
	function widget(type: DashboardWidget["type"], options: Partial<DashboardWidget> = {}): DashboardWidget {
		return { ...emptyWidget, type, title: t(`dashboards.widget.types.${type}`), ...options };
	}

	let widgets: DashboardWidget[];
	switch (name) {
		case "overview":
			widgets = [
				widget("issues"), widget("events"), widget("logs"), widget("transactions"),
				widget("outcomes"), widget("issue_status"),
			];
			break;
		case "performance":
			widgets = [
				widget("transactions"), widget("error_rate"), widget("p95"), widget("p99"),
				widget("latency", { width: "full" }),
			];
			break;
		case "ingestion":
			widgets = [
				widget("outcomes", { display: "number" }),
				widget("formula", { title: t("dashboards.ui.accepted"), formula: "accepted" }),
				widget("formula", { title: t("dashboards.ui.rejected"), formula: "not_accepted" }),
				widget("formula", { title: t("dashboards.ui.acceptance"), formula: "accepted / ingested", number_format: "percent" }),
				widget("outcomes", { display: "line" }), widget("outcomes", { display: "donut" }),
			];
			break;
		default: return undefined;
	}
	return { name: t(`dashboards.ui.${name}`), shared: false, widgets };
}
