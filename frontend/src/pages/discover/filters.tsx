import { useTranslation } from "react-i18next";
import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import type { Dataset, Filter } from "./api";
import { Choice, FieldChoice, Remove } from "./controls";
import { dateField, fields, numeric } from "./query";

type Predicate = Extract<Filter, { field: string }>;

function Condition({ dataset, rule, onChange }: {
	dataset: Dataset;
	rule: Predicate;
	onChange: (rule: Predicate) => void;
}) {
	const { t } = useTranslation();
	const { field, op, value } = rule;
	const number = numeric(dataset, field);
	const date = dateField(field);
	const uuid = !number && (field === "trace_id" || field === "id");
	const operators: Predicate["op"][] = ["eq", "ne"];
	if (date || number) operators.push("gt", "gte", "lt", "lte");
	else if (!uuid) operators.push("contains");
	operators.push("exists", "not_exists");
	return <div className="grid min-w-0 flex-1 gap-2 md:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_minmax(0,1.5fr)]">
		<FieldChoice dataset={dataset} value={field} onChange={(next) => onChange({ field: next, op: "eq" })} />
		<Choice label={t("discover.operator")} value={op} options={operators} onChange={(next) => onChange({ field, op: next, value: next === "exists" || next === "not_exists" ? null : value })} />
		{op !== "exists" && op !== "not_exists" && <Input
			type={number ? "number" : date ? "datetime-local" : "text"}
			aria-label={date ? t("discover.utc") : t("discover.value")}
			placeholder={uuid ? t("discover.uuid") : t("discover.value")} maxLength={512} step={field === "value" ? "any" : 1}
			value={date && value ? new Date(String(value)).toISOString().slice(0, 19) : String(value ?? "")}
			onChange={({ target }) => onChange({ field, op, value: !target.value ? null : number ? target.valueAsNumber : date ? `${target.value}Z` : target.value })}
		/>}
	</div>;
}

export function Filters({ dataset, filter, onChange, depth = 1 }: {
	dataset: Dataset;
	filter?: Filter | null;
	onChange: (filter: Filter | null) => void;
	depth?: number;
}) {
	const { t } = useTranslation();
	const group = filter && "children" in filter ? filter : null;
	const rules = group?.children ?? (filter ? [filter] : []);
	const op = group?.op ?? "and";
	const blank: Predicate = { field: fields[dataset][0], op: "eq" };
	function change(children: Filter[]) {
		onChange(children.length > 1 ? { op, children } : children[0] ?? null);
	}
	return <div className="min-w-0 flex-1 space-y-2">
		<div className="flex flex-wrap items-center gap-1">
			{group && <div><Choice label={t("discover.filter")} value={op} options={["and", "or"] as const} onChange={(next) => onChange({ ...group, op: next })} /></div>}
			<Button size="sm" variant="outline" disabled={rules.length >= 8} onClick={() => change([...rules, blank])}>{t("discover.addFilter")}</Button>
			{depth < 3 && rules.length > 0 && <Button size="sm" variant="ghost" disabled={rules.length >= 8} onClick={() => change([...rules, { op: "or", children: [blank, blank] }])}>{t("discover.addGroup")}</Button>}
		</div>
		{rules.map((rule, index) => {
			const update = (next: Filter | null) => change(next ? rules.with(index, next) : rules.filter((_, i) => i !== index));
			return <div key={index} className="flex min-w-0 items-start gap-1 border-l-2 pl-2">
				{"children" in rule ? <Filters dataset={dataset} filter={rule} onChange={update} depth={depth + 1} /> : <Condition dataset={dataset} rule={rule} onChange={update} />}
				<Remove onClick={() => update(null)} />
			</div>;
		})}
	</div>;
}
