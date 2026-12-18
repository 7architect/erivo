import { useTranslation } from "react-i18next";
import { EmptyState } from "@/components/empty-state";
import type { DashboardWidget, StatsPeriod } from "@/entities/dashboard";
import { cn } from "@/shared/lib/utils";
import { Button } from "@/shared/ui/button";
import { WidgetValue } from "./dashboard-widget";
import { projectsWithIngestion, widgetWidth } from "./widget-config";

export function DashboardCanvas({ org, widgets, period, selection }: {
	org: string;
	widgets: DashboardWidget[];
	period: StatsPeriod;
	selection?: { index: number; select: (index: number) => void; ids: string[] };
}) {
	const { t } = useTranslation();
	const ingestion = projectsWithIngestion(widgets);
	if (!widgets.length) return <EmptyState title={t("dashboards.widget.noWidgets")} />;
	return (
		<div className="@container/dashboard">
			<div className="grid gap-4 @xl/dashboard:grid-cols-2 @4xl/dashboard:grid-cols-4">
				{widgets.map((widget, index) => (
					<div key={`${selection?.ids[index] ?? index}:${period}:${widget.project_slug ?? ""}`} className={cn(
						widgetWidth(widget),
						"flex flex-col wrap-anywhere [&>[data-slot=stat-card]]:h-full",
						selection?.index === index && "rounded-lg ring-2 ring-ring ring-offset-2 ring-offset-background",
					)}>
						{selection && <Button variant="ghost" size="sm"
							type="button"
							aria-pressed={selection.index === index}
							className="mb-1 w-full justify-start text-xs text-muted-foreground"
							onClick={() => selection.select(index)}
						><span className="truncate">{index + 1} · {t("dashboards.editor.selectWidget", { title: widget.title || t(`dashboards.widget.types.${widget.type}`) })}</span></Button>}
						<WidgetValue org={org} widget={widget} period={period} includeIngestion={ingestion.has(widget.project_slug ?? "")} preview={Boolean(selection)} />
					</div>
				))}
			</div>
		</div>
	);
}
