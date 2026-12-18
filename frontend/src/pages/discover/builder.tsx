import { useTranslation } from "react-i18next";
import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import { Label } from "@/shared/ui/label";
import { Tabs, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import type { Measure, Query, Window } from "./api";
import { Choice, FieldChoice, Remove } from "./controls";
import { Filters } from "./filters";
import { fields, initial, numeric } from "./query";

function customWindow(): Window {
	const end = Math.floor(Date.now() / 60000) * 60000;
	return { start: new Date(end - 86400000).toISOString(), end: new Date(end).toISOString() };
}

function Dates({ range, onChange }: { range: Window; onChange: (range: Window) => void }) {
	const { t } = useTranslation();
	return <div className="grid min-w-0 gap-2 sm:grid-cols-2 md:grid-cols-1 xl:grid-cols-2">
		{(["start", "end"] as const).map((field) => <Label key={field} className="grid min-w-0 gap-1 text-xs text-muted-foreground">
			{t(`discover.${field}`)}
			<Input type="datetime-local" step={1} value={range[field] ? new Date(range[field]).toISOString().slice(0, 19) : ""}
				onChange={({ target }) => onChange({ ...range, [field]: target.value ? `${target.value}Z` : "" })} />
		</Label>)}
	</div>;
}

export function Builder({ query, onChange }: { query: Query; onChange: (query: Query) => void }) {
	const { t } = useTranslation();
	const { dataset, time = { period: "24h" }, compare, aggregates = [] } = query;
	const summary = aggregates.length > 0;
	const columns = (summary ? query.group_by : query.fields) ?? [];
	const patch = (change: Partial<Query>) => onChange({ ...query, ...change, offset: 0 });
	const setColumns = (next: string[]) => patch(summary ? { group_by: next } : { fields: next });
	const numbers = [...fields[dataset], "id"].filter((field) => numeric(dataset, field));
	const functions: Measure["function"][] = ["count", "count_unique"];
	if (numbers.length) functions.push("sum", "avg", "min", "max");
	const suggestions = [...fields[dataset], "time.hour", "time.day", "timestamp", "received_at", "id"];
	return <div className="space-y-5">
		<div className="grid items-start gap-3 md:grid-cols-[1fr_1.5fr_1.5fr]">
			<div className="grid min-w-0 gap-2">
				<Label>{t("discover.dataset")}</Label>
				<Choice label={t("discover.dataset")} options={["events", "transactions", "logs", "metrics"] as const} value={dataset} onChange={(source) => onChange({ ...initial(source), time, compare, limit: query.limit, ...(!summary && { group_by: [], aggregates: [] }) })} />
			</div>
			<div className="grid min-w-0 gap-2">
				<Label>{t("discover.period")}</Label>
				<Choice label={t("discover.period")} options={["1h", "6h", "24h", "7d", "14d", "30d", "custom"] as const} value={"period" in time ? time.period : "custom"} onChange={(period) => patch({ time: period === "custom" ? customWindow() : { period } })} />
				{"start" in time && <Dates range={time} onChange={(next) => patch({ time: next })} />}
			</div>
			<div className="grid min-w-0 gap-2">
				<Label>{t("discover.compare")}</Label>
				<Choice label={t("discover.compare")} options={["none", "previous", "custom"] as const} value={!compare ? "none" : compare === "previous" ? compare : "custom"} onChange={(mode) => patch({ compare: mode === "none" ? null : mode === "previous" ? mode : customWindow() })} />
				{compare && compare !== "previous" && <Dates range={compare} onChange={(next) => patch({ compare: next })} />}
			</div>
		</div>
		<Tabs value={summary ? "summary" : "raw"} onValueChange={(mode) => patch({ aggregates: mode === "summary" ? [{ function: "count" }] : [], group_by: [], fields: [] })}>
			<TabsList><TabsTrigger value="summary">{t("discover.summary")}</TabsTrigger><TabsTrigger value="raw">{t("discover.raw")}</TabsTrigger></TabsList>
		</Tabs>
		<div className={summary ? "grid gap-5 lg:grid-cols-[1.4fr_1fr]" : ""}>
			{summary && <div className="min-w-0 space-y-2">
				<Label>{t("discover.measure")}</Label>
				{aggregates.map((item, index) => {
					const update = (next: Measure) => patch({ aggregates: aggregates.with(index, next) });
					return <div key={index} className="flex items-start gap-1">
						<div className="grid min-w-0 flex-1 gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)]">
							<Choice label={t("discover.function")} options={functions} literal value={item.function} onChange={(fn) => update({ function: fn, field: fn === "count" ? null : fn === "count_unique" ? fields[dataset][0] : numbers[0] })} />
							<FieldChoice dataset={dataset} value={item.field ?? ""} optional={item.function === "count"} numbersOnly={!item.function.startsWith("count")} onChange={(field) => update({ ...item, field: field || null })} />
						</div>
						{aggregates.length > 1 && <Remove onClick={() => patch({ aggregates: aggregates.filter((_, i) => i !== index) })} />}
					</div>;
				})}
				<Button variant="outline" size="sm" disabled={aggregates.length >= 6} onClick={() => patch({ aggregates: [...aggregates, { function: "count_unique", field: fields[dataset][0] }] })}>{t("discover.addMetric")}</Button>
			</div>}
			<div className="min-w-0 space-y-2">
				<Label>{t(summary ? "discover.group" : "discover.fields")}</Label>
				{!columns.length && <p className="text-sm text-muted-foreground">{t(summary ? "discover.all" : "discover.defaults")}</p>}
				<div className={summary ? "space-y-2" : "grid gap-2 md:grid-cols-2"}>
					{columns.map((field, index) => <div key={index} className="flex items-start gap-1">
						<FieldChoice dataset={dataset} value={field} onChange={(next) => setColumns(columns.with(index, next))} />
						<Remove onClick={() => setColumns(columns.filter((_, i) => i !== index))} />
					</div>)}
				</div>
				<Button variant="outline" size="sm" disabled={columns.length >= (summary ? 4 : 8)} onClick={() => setColumns([...columns, suggestions.find((field) => !columns.includes(field)) ?? "id"])}>{t(summary ? "discover.addDimension" : "discover.addField")}</Button>
			</div>
		</div>
		<div className="space-y-2 border-t pt-4">
			<Label>{t("discover.filter")}</Label>
			<Filters dataset={dataset} filter={query.filter} onChange={(filter) => patch({ filter })} />
		</div>
	</div>;
}
