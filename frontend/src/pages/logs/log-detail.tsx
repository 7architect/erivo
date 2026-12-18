import { useCopy } from "@siberiacancode/reactuse";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { CloseSquareIcon } from "@solar-icons/react/linear/close-square";
import { CopyIcon } from "@solar-icons/react/linear/copy";
import { CheckReadIcon } from "@solar-icons/react/linear/check-read";
import { MapPointWaveIcon } from "@solar-icons/react/linear/map-point-wave";
import { FilterIcon } from "@solar-icons/react/linear/filter";
import type { LogRecord } from "@/entities/log";
import { AttributeTable } from "@/components/attribute-table";
import { HighlightedCode } from "@/components/highlighted-code";
import { AnsiText, LevelLabel, stripAnsi } from "@/components/log-table";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { parseApiDate } from "@/shared/lib/format";
import { Button } from "@/shared/ui/button";
import { logAttributes } from "./log-attributes";

function asJson(body: string) {
	if (!/^\s*[{[]/.test(body) || body.length > 50_000) return undefined;
	try {
		return JSON.stringify(JSON.parse(body), null, 2);
	} catch {
		return undefined;
	}
}

export function LogDetail({ record, org, project, onTrace, onLevel, onClose }: {
	record: LogRecord;
	org: string;
	project?: { name: string; slug: string };
	onTrace: (trace: string) => void;
	onLevel: (level: string) => void;
	onClose: () => void;
}) {
	const { t, i18n } = useTranslation();
	const format = useFormatters();
	const { copied, copy } = useCopy();
	const json = useMemo(() => asJson(record.body), [record.body]);
	const time = parseApiDate(record.timestamp);
	const precise = Number.isFinite(time)
		? new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "medium", hourCycle: "h23" }).format(time) + `.${String(new Date(time).getMilliseconds()).padStart(3, "0")}`
		: record.timestamp;
	const attributes = useMemo(() => logAttributes(record.attributes), [record.attributes]);
	const traceId = record.traceId;
	const traceHref = project && traceId && `/o/${org}/p/${project.slug}/traces/${encodeURIComponent(traceId)}`;
	const identifiers = [
		{ key: "log.id", value: record.id },
		...(traceId ? [{ key: "trace_id", value: traceId }] : []),
		...(record.spanId ? [{ key: "span_id", value: record.spanId }] : []),
	];

	return (
		<aside className="flex h-full min-h-0 min-w-0 flex-col bg-card wrap-anywhere" aria-label={t("logs.detail")}>
			<div className="flex items-start gap-3 border-b px-4 py-3">
				<div className="min-w-0 flex-1 space-y-1">
					<div className="flex flex-wrap items-center gap-x-3 gap-y-1">
						<Button variant="outline" size="xs" onClick={() => onLevel(record.level)}
							aria-label={t("logs.filterLevel", { level: record.level })} title={t("logs.filterLevel", { level: record.level })}>
							<LevelLabel level={record.level} /><FilterIcon />
						</Button>
						<span className="font-mono text-xs text-foreground tabular-nums">{precise}</span>
					</div>
					<p className="text-xs text-muted-foreground">
						{[project?.name, format.relative(record.timestamp)].filter(Boolean).join(" · ")}
					</p>
				</div>
				<Button variant="ghost" size="icon-sm" onClick={onClose} aria-label={t("common.close")}><CloseSquareIcon /></Button>
			</div>
			<div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 py-4 [&_dt]:whitespace-normal [@media(hover:none)]:[&_dd>span]:opacity-100">
				<section className="space-y-2">
					<div className="flex items-center justify-between gap-2">
						<h2 className="text-xs font-medium text-muted-foreground">{t("logs.message")}</h2>
						<Button variant="ghost" size="xs" className="text-muted-foreground" onClick={() => copy(json ?? stripAnsi(record.body))}>
							{copied ? <CheckReadIcon className="text-success" /> : <CopyIcon />}{t(copied ? "common.copied" : "common.copy")}
						</Button>
					</div>
					{json
						? <HighlightedCode code={json} language="json" />
						: <pre tabIndex={0} aria-label={t("logs.message")} className="max-h-80 overflow-auto rounded-md border bg-background px-3 py-2.5 font-mono text-xs leading-5 break-words whitespace-pre-wrap"><AnsiText value={record.body} /></pre>}
				</section>
				{traceId && (
					<div className="flex flex-wrap gap-2 [&_button]:h-auto [&_button]:min-h-8 [&_button]:whitespace-normal">
						{traceHref && (
							<Button variant="outline" size="sm" asChild>
								<Link to={record.spanId ? `${traceHref}?span=${encodeURIComponent(record.spanId)}` : traceHref}>
									<MapPointWaveIcon />{t(record.spanId ? "logs.openSpan" : "transactions.viewTrace")}
								</Link>
							</Button>
						)}
						<Button variant="outline" size="sm" onClick={() => onTrace(traceId)}><FilterIcon />{t("logs.onlyTrace")}</Button>
					</div>
				)}
				<section className="space-y-2">
					<h2 className="text-xs font-medium text-muted-foreground">{t("logs.attributes")} <span className="tabular-nums">· {attributes.length}</span></h2>
					{attributes.length ? <AttributeTable rows={attributes} /> : <p className="text-xs text-muted-foreground">{t("logs.noAttributes")}</p>}
				</section>
				<section className="space-y-2">
					<h2 className="text-xs font-medium text-muted-foreground">{t("logs.identifiers")}</h2>
					<AttributeTable rows={identifiers} searchable={false} />
				</section>
			</div>
		</aside>
	);
}
