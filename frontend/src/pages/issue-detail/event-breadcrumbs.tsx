import { useState } from "react";
import { useTranslation } from "react-i18next";
import { EmptyState } from "@/components/empty-state";
import { JsonView } from "@/components/json-view";
import { OptionPicker } from "@/components/option-picker";
import { SearchField } from "@/components/search-field";
import { StatusBadge, type Tone } from "@/components/status-badge";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/shared/ui/accordion";
import { Badge } from "@/shared/ui/badge";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { asRecord } from "@/shared/lib/records";

const tones: Record<string, Tone> = { fatal: "danger", error: "danger", warning: "warning", info: "info", debug: "neutral" };

function string(value: unknown) {
	return typeof value === "string" ? value : "";
}

function timestamp(value: unknown) {
	const numeric = typeof value === "number" || (typeof value === "string" && /^\d+(?:\.\d+)?$/.test(value));
	const time = numeric ? Number(value) : typeof value === "string" ? Date.parse(value) : NaN;
	return new Date(numeric && time < 1e12 ? time * 1000 : time).valueOf();
}

export function EventBreadcrumbs({ breadcrumbs }: { breadcrumbs: Record<string, unknown>[] }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const [query, setQuery] = useState("");
	const [categories, setCategories] = useState<string[]>([]);
	const rows = breadcrumbs.map((crumb, index) => {
		const details = asRecord(crumb.data) ?? {};
		const category = string(crumb.category) || string(crumb.type) || t("issues.detail.breadcrumbs");
		return {
			index,
			category,
			level: string(crumb.level),
			message: string(crumb.message) || [string(details.method), string(details.url), details.status_code]
				.filter(part => (typeof part === "string" && part) || typeof part === "number").join(" ") || string(details.to),
			details,
			time: timestamp(crumb.timestamp),
		};
	});
	const options = Array.from(new Set(rows.map(({ category }) => category))).sort()
		.map((value) => ({ value, label: value }));
	const needle = query.trim().toLocaleLowerCase();
	const visible = rows.filter(({ category, level, message, details }) =>
		(!categories.length || categories.includes(category)) &&
		(!needle || `${category} ${level} ${message} ${JSON.stringify(details)}`.toLocaleLowerCase().includes(needle)),
	);

	if (!rows.length) return <EmptyState title={t("issues.detail.noBreadcrumbs")} />;

	return (
		<div className="min-w-0 overflow-hidden rounded-xl border bg-card">
			<div className="flex flex-wrap items-center gap-2 border-b p-3">
				<SearchField className="min-w-0 flex-1 basis-44" label={t("issues.detail.findBreadcrumbs")} value={query} onChange={setQuery} />
				<OptionPicker label={t("issues.detail.categories")} placeholder={t("issues.detail.categories")} items={options} values={categories} onChange={setCategories} multiple />
				<span className="ml-auto text-xs tabular-nums text-muted-foreground" aria-live="polite">{format.number(visible.length)} / {format.number(rows.length)}</span>
			</div>
			{visible.length ? <Accordion type="multiple" className="px-3">
				{visible.map(({ index, category, level, message, details, time }) => (
					<AccordionItem value={String(index)} key={index} className="relative pl-4 before:absolute before:inset-y-0 before:left-0 before:w-px before:bg-border">
						<AccordionTrigger className="relative min-w-0 items-center gap-3 py-3 text-left hover:no-underline before:absolute before:top-1/2 before:-left-5 before:size-2 before:-translate-y-1/2 before:rounded-full before:border before:border-chart-2 before:bg-card">
							<span className="grid min-w-0 flex-1 items-baseline gap-1 sm:grid-cols-[minmax(8rem,22%)_minmax(0,1fr)_auto] sm:gap-3">
								<span className="flex min-w-0 flex-wrap items-center gap-1.5">
									<Badge variant="outline" className="max-w-full truncate">{category}</Badge>
									{level && <StatusBadge tone={Object.hasOwn(tones, level) ? tones[level] : "neutral"}>{level}</StatusBadge>}
								</span>
								<span className="min-w-0 wrap-anywhere">{message || "—"}</span>
								{Number.isFinite(time) && <time className="text-xs tabular-nums text-muted-foreground">{format.dateTime(new Date(time).toISOString())}</time>}
							</span>
						</AccordionTrigger>
						<AccordionContent className="h-auto">
							{Object.keys(details).length ? <JsonView title={t("issues.detail.breadcrumbData")} value={details} /> : <p className="text-xs text-muted-foreground">{t("common.empty")}</p>}
						</AccordionContent>
					</AccordionItem>
				))}
			</Accordion> : <EmptyState title={t("common.noResults")} />}
		</div>
	);
}
