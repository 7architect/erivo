import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Bar, BarChart, CartesianGrid, XAxis, YAxis } from "recharts";
import { ChartContainer, ChartTooltip, ChartTooltipContent } from "@/shared/ui/chart";
import type { Results } from "./api";
import { Choice } from "./controls";

export function ResultChart({ results, groups }: { results: Results; groups: string[] }) {
	const { t } = useTranslation();
	const measures = results.columns.slice(groups.length);
	const [measure, setMeasure] = useState(measures[0]);
	const points = new Map<string, { label: string; current?: number; comparison?: number }>();
	const keyOf = (values: Results["current"]["rows"][number]["values"]) => groups.map((field) => values[field]);
	// Each period is ranked separately. Include the other period's value even if ranked below ten.
	for (const page of [results.current, results.comparison]) {
		for (const row of page?.rows.slice(0, 10) ?? []) {
			const key = keyOf(row.values);
			points.set(JSON.stringify(key), { label: groups.length ? key.map((part) => part ?? "—").join(" · ") : t("discover.all") });
		}
	}
	for (const series of ["current", "comparison"] as const) {
		for (const row of results[series]?.rows ?? []) {
			const point = points.get(JSON.stringify(keyOf(row.values)));
			const value = row.values[measure];
			if (point && typeof value === "number") point[series] = value;
		}
	}
	const config = {
		current: { label: t("discover.current"), color: "var(--chart-1)" },
		comparison: { label: t("discover.comparison"), color: "var(--chart-2)" },
	};
	return <div className="min-w-0 space-y-3">
		<div className="flex flex-wrap items-center gap-3 text-xs">
			<div className="max-w-full"><Choice literal label={t("discover.measure")} value={measure} options={measures} onChange={setMeasure} /></div>
			{(["current", "comparison"] as const).map((series) => results[series] && <span key={series} className="inline-flex items-center gap-1.5">
				<span className="size-2 rounded-full" style={{ backgroundColor: config[series].color }} />{config[series].label}
			</span>)}
		</div>
		<ChartContainer className="aspect-auto w-full" style={{ height: Math.max(130, points.size * (results.comparison ? 40 : 28) + 35) }} config={config}>
			<BarChart layout="vertical" data={Array.from(points.values())} margin={{ right: 12 }}>
				<CartesianGrid horizontal={false} />
				<XAxis type="number" axisLine={false} tickLine={false} minTickGap={20} />
				<YAxis type="category" dataKey="label" width={95} axisLine={false} tickLine={false} interval={0} tickFormatter={(label: string) => label.length > 12 ? `${label.slice(0, 11)}…` : label} />
				<ChartTooltip content={<ChartTooltipContent className="max-w-60 wrap-anywhere" />} />
				<Bar dataKey="current" fill="var(--color-current)" maxBarSize={24} radius={3} isAnimationActive={false} />
				{results.comparison && <Bar dataKey="comparison" fill="var(--color-comparison)" maxBarSize={24} radius={3} isAnimationActive={false} />}
			</BarChart>
		</ChartContainer>
		{groups.length > 0 && <p className="text-xs text-muted-foreground">{t("discover.ranking")}</p>}
	</div>;
}
