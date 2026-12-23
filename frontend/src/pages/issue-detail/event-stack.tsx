import { useState } from "react";
import { useTranslation } from "react-i18next";
import { CodeSquareIcon } from "@solar-icons/react/linear/code-square";
import { useCopy } from "@siberiacancode/reactuse";
import { HighlightedCode } from "@/components/highlighted-code";
import { JsonView } from "@/components/json-view";
import { codeLanguage } from "@/shared/lib/highlighter";
import { asRecord, records } from "@/shared/lib/records";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/shared/ui/accordion";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";

function text(value: unknown) {
	return typeof value === "string" && value ? value : undefined;
}

function lines(value: unknown): string[] {
	return Array.isArray(value) ? value.filter((line): line is string => typeof line === "string") : [];
}

function stackFrame(frame: Record<string, unknown>, index: number) {
	const file = text(frame.filename) ?? text(frame.abs_path);
	const line = typeof frame.lineno === "number" && frame.lineno > 0 ? frame.lineno : undefined;
	const column = typeof frame.colno === "number" && frame.colno >= 0 ? frame.colno : undefined;
	const location = [file ?? text(frame.module), line, column].filter(value => value !== undefined).join(":");
	const before = lines(frame.pre_context);
	const after = lines(frame.post_context);
	const active = typeof frame.context_line === "string" ? frame.context_line : undefined;
	const source = [...before, ...(active !== undefined ? [active] : []), ...after];
	// Don't assign a continuous range across a missing faulting line.
	let firstLine: number | undefined;
	if (line && !(active === undefined && before.length && after.length)) {
		firstLine = active === undefined && !before.length ? line + 1 : line - before.length;
	}
	return {
		id: String(index), file, location, source, firstLine,
		activeLine: active !== undefined ? line : undefined,
		name: text(frame.function) ?? text(frame.symbol),
		platform: text(frame.platform),
		inApp: frame.in_app,
		vars: asRecord(frame.vars),
	};
}

function stackSection(exception: Record<string, unknown>) {
	const frames = records(asRecord(exception.stacktrace)?.frames).reverse().map(stackFrame);
	const app = frames.filter(frame => frame.inApp === true);
	const unknown = frames.filter(frame => frame.inApp !== false);
	const focus = app.length ? app : unknown.length ? unknown : frames;
	const first = focus.find(frame => frame.activeLine !== undefined)
		?? focus.find(frame => frame.source.length)
		?? focus[0];
	const title = [text(exception.type), text(exception.value)].filter(Boolean).join(": ");
	return { title, frames, focus, first };
}

export function EventStack({ event }: { event: Record<string, unknown> }) {
	const { t } = useTranslation();
	const { copied, copy } = useCopy();
	const [showAll, setShowAll] = useState(false);
	const exceptions = records(asRecord(event.exception)?.values ?? event.exception);
	if (asRecord(event.stacktrace) && !exceptions.some(item => asRecord(item.stacktrace))) {
		exceptions.push({ stacktrace: event.stacktrace });
	}
	const sections = exceptions.reverse().map(stackSection);
	const hidden = sections.reduce((count, section) => count + section.frames.length - section.focus.length, 0);
	const hasFrames = sections.some(section => section.frames.length);
	if (!hasFrames) {
		const log = asRecord(event.logentry);
		const message = text(event.message) ?? text(log?.formatted) ?? text(log?.message) ?? sections.find(section => section.title)?.title;
		return (
			<section className="space-y-2 border-b py-3">
				{message && <p className="font-medium whitespace-pre-wrap wrap-anywhere">{message}</p>}
				<p className="text-sm text-muted-foreground">{t("issues.detail.noStack")}</p>
			</section>
		);
	}
	function copyStack() {
		copy(sections.map(({ title, frames }) => [title, ...frames.map(frame =>
			[frame.name, frame.location].filter(Boolean).join(" · "),
		)].join("\n")).join("\n\n"));
	}

	return (
		<section className="min-w-0 space-y-3 border-b py-3">
			<header className="flex flex-wrap items-center justify-between gap-2">
				<h2 className="flex items-center gap-2 text-base font-semibold tracking-tight"><CodeSquareIcon className="size-4 text-primary" />{t("issues.detail.stackTrace")}</h2>
				<div className="flex flex-wrap gap-2">
					{hidden > 0 && <Button size="xs" variant="outline" aria-pressed={showAll} onClick={() => setShowAll(!showAll)}>
						{t(showAll ? "issues.detail.hideOtherFrames" : "issues.detail.showOtherFrames")} · {hidden}
					</Button>}
					<Button size="xs" variant="outline" onClick={copyStack}>{t(copied ? "common.copied" : "issues.detail.stackCopy")}</Button>
				</div>
			</header>
			<div className="min-w-0 space-y-4">
				{sections.map(({ title, frames, focus, first }, index) => (
					<section key={index} className="min-w-0 space-y-2">
						{title && <h3 className="border-l-2 border-destructive bg-destructive/5 px-3 py-2 font-mono text-[13px] font-medium wrap-anywhere">{title}</h3>}
						{frames.length > 0 && <Accordion type="multiple" defaultValue={[first.id]} className="rounded-lg border bg-background">
							{(showAll ? frames : focus).map(frame => (
								<AccordionItem key={frame.id} value={frame.id} className="min-w-0 px-2 data-open:bg-primary/5 sm:px-3">
									<AccordionTrigger className="min-w-0 items-center gap-2 py-2 hover:no-underline">
										<span className="text-xs tabular-nums text-muted-foreground">#{Number(frame.id) + 1}</span>
										<span className="min-w-0 flex-1 font-mono text-xs wrap-anywhere">
											<span className="block font-semibold">{frame.name ?? (frame.location || "—")}</span>
											{frame.name && frame.location && <span className="text-muted-foreground">{frame.location}</span>}
										</span>
										{frame.inApp === true && <Badge variant="secondary" className="text-primary">{t("issues.detail.inApp")}</Badge>}
										{frame.inApp === false && <Badge variant="outline">{t("issues.detail.systemFrame")}</Badge>}
									</AccordionTrigger>
									<AccordionContent className="h-auto min-w-0 space-y-2">
										{frame.source.length ? <HighlightedCode
											code={frame.source.join("\n")}
											language={codeLanguage(frame.file, frame.platform ?? text(event.platform))}
											file={frame.file}
											firstLine={frame.firstLine}
											activeLine={frame.activeLine}
										/> : <p className="text-xs text-muted-foreground">{t("issues.detail.noSource")}</p>}
										{frame.vars && Object.keys(frame.vars).length > 0 && <JsonView value={frame.vars} title={t("issues.detail.frameVariables")} />}
									</AccordionContent>
								</AccordionItem>
							))}
						</Accordion>}
					</section>
				))}
			</div>
		</section>
	);
}
