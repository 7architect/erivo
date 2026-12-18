import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { issueEventQuery, type IssueEvent } from "@/entities/issue";
import { ErrorAlert } from "@/components/error-alert";
import { OptionPicker } from "@/components/option-picker";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { useIssueFilters } from "./use-issue-filters";
import { asRecord } from "@/shared/lib/records";
import { Skeleton } from "@/shared/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/shared/ui/table";

type EventData = Record<string, unknown>;

function comparableFields(event: EventData) {
	const entries = new Map<string, string>();
	for (const field of ["environment", "release", "platform", "level", "transaction", "server_name", "dist", "message"]) {
		if (event[field] != null) entries.set(field, String(event[field]));
	}
	const tags = Array.isArray(event.tags) ? event.tags : Object.entries(asRecord(event.tags) ?? {});
	for (const pair of tags) {
		if (Array.isArray(pair) && pair.length === 2) entries.set(`tags.${pair[0]}`, String(pair[1]));
	}
	for (const area of ["user", "request", "sdk"]) {
		for (const [field, value] of Object.entries(asRecord(event[area]) ?? {})) {
			if (typeof value === "string" || typeof value === "number") entries.set(`${area}.${field}`, String(value));
		}
	}
	return entries;
}

function Differences({ selected, other }: { selected: EventData; other: EventData }) {
	const { t } = useTranslation();
	const left = comparableFields(selected);
	const right = comparableFields(other);
	const fields = [...new Set([...left.keys(), ...right.keys()])].filter((key) => left.get(key) !== right.get(key));

	if (!fields.length) return <p className="py-2 text-sm text-muted-foreground">{t("guide.noChanges")}</p>;
	return (
		<Table className="table-fixed [&_th]:whitespace-normal">
			<TableHeader>
				<TableRow>
					<TableHead>{t("guide.field")}</TableHead>
					<TableHead>{t("guide.selected")}</TableHead>
					<TableHead>{t("guide.compareWith")}</TableHead>
				</TableRow>
			</TableHeader>
			<TableBody>
				{fields.map((field) => (
					<TableRow key={field} className="font-mono text-xs [&>td]:break-all [&>td]:whitespace-normal">
						<TableCell className="text-muted-foreground">{field}</TableCell>
						<TableCell>{left.get(field) ?? "—"}</TableCell>
						<TableCell>{right.get(field) ?? "—"}</TableCell>
					</TableRow>
				))}
			</TableBody>
		</Table>
	);
}

export function EventDiff({ org, issueId, selected, events }: {
	org: string;
	issueId: string;
	selected: EventData;
	events: IssueEvent[];
}) {
	const { t } = useTranslation();
	const format = useFormatters();
	const { params, apply } = useIssueFilters();
	const otherEvents = events.filter((event) => event.id !== selected.id);
	const compare = otherEvents.find((event) => event.id === params.get("compare"));
	const other = useQuery({ ...issueEventQuery(org, issueId, compare?.id ?? ""), enabled: Boolean(compare) });
	if (!otherEvents.length) return null;

	return (
		<div className="space-y-2 rounded-xl border bg-card p-3">
			<div className="flex flex-wrap items-center justify-between gap-2 [&>button]:max-w-full">
				<h3 className="text-sm font-medium">{t("guide.compare")}</h3>
				<OptionPicker label={t("guide.compareWith")} placeholder={t("guide.compareWith")}
					items={otherEvents.map((event) => ({ value: event.id, label: format.dateTime(event.dateCreated) + " · " + event.id.slice(0, 8) }))}
					values={compare ? [compare.id] : []} onChange={([compare]) => apply({ compare, event: String(selected.id) })} />
			</div>
			{compare && other.isPending && <Skeleton className="h-20" />}
			<ErrorAlert error={other.error} title={t("issues.detail.eventFailed")} />
			{compare && other.data && <Differences selected={selected} other={other.data} />}
		</div>
	);
}
