import { ArrowDownIcon } from "@solar-icons/react/linear/arrow-down";
import { ArrowUpIcon } from "@solar-icons/react/linear/arrow-up";
import { CloseCircleIcon } from "@solar-icons/react/linear/close-circle";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/shared/ui/dialog";
import { Field, FieldDescription, FieldError, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import {
	actions, buildMatch, computedKey, fingerprintRule, partLimit, ruleLimit, ruleText, selectors, stackRule,
	type Conditions, type GroupingRules,
} from "./grouping-rules";

type RuleProps = {
	[K in keyof GroupingRules]: {
		kind: K;
		rules: GroupingRules[K];
		onChange: (rules: GroupingRules[K]) => void;
	};
}[keyof GroupingRules];

function reorder<T>(items: T[], from: number, to: number | null) {
	const next = items.slice();
	const removed = next.splice(from, 1);
	if (to !== null) next.splice(to, 0, ...removed);
	return next;
}

function MoveButtons({ index, count, up, down, onMove }: {
	index: number;
	count: number;
	up: string;
	down: string;
	onMove: (destination: number) => void;
}) {
	return (
		<>
			<Button type="button" variant="ghost" size="icon" aria-label={up} title={up} disabled={!index} onClick={() => onMove(index - 1)}>
				<ArrowUpIcon />
			</Button>
			<Button type="button" variant="ghost" size="icon" aria-label={down} title={down} disabled={index === count - 1} onClick={() => onMove(index + 1)}>
				<ArrowDownIcon />
			</Button>
		</>
	);
}

export function RuleList(props: RuleProps) {
	const { t } = useTranslation();
	const [editing, setEditing] = useState<number | null>(null);
	const { kind, rules, onChange } = props;
	function changeOrder(index: number, to: number | null) {
		if (kind === "stacktrace_rules") {
			onChange(reorder(rules, index, to));
		} else {
			onChange(reorder(rules, index, to));
		}
	}

	return (
		<section className="space-y-3 border-t pt-4">
			<div className="flex flex-wrap items-center justify-between gap-2">
				<h3 className="flex items-center gap-2 text-sm font-medium">
					{t(`projects.rules.${kind}`)}
					<Badge variant="secondary" className="tabular-nums">{rules.length} / {ruleLimit}</Badge>
				</h3>
				<Button type="button" variant="outline" disabled={rules.length >= ruleLimit} onClick={() => setEditing(rules.length)}>
					{t("projects.rules.add")}
				</Button>
			</div>
			<FieldDescription>{kind === "stacktrace_rules" ? t("projects.rules.stackHint") : t("projects.rules.fingerprintHint")}</FieldDescription>
			{!rules.length && <p className="rounded-lg border border-dashed p-3 text-sm text-muted-foreground">{t("projects.rules.empty")}</p>}
			<ol className="space-y-2">
				{rules.map((rule, index) => (
					<li key={index} className="flex flex-wrap items-center gap-3 rounded-lg border p-3 text-sm">
						<span className="self-start text-muted-foreground tabular-nums">{index + 1}.</span>
						<div className="min-w-0 flex-[1_1_12rem] space-y-2 [overflow-wrap:anywhere]">
							<div className="flex flex-wrap gap-1">
								{Object.entries(selectors(rule)).map(([key, value]) => (
									<span key={key} className="rounded bg-muted px-2 py-1 text-xs">
										{t(`projects.rules.${key}`)}: <code className="whitespace-pre-wrap">{value}</code>
									</span>
								))}
							</div>
							<p className="font-medium whitespace-pre-wrap">
								{"action" in rule ? t(`projects.rules.${rule.action}`) : rule.fingerprint.map((part) => part === computedKey ? t("projects.rules.base") : part).join(" · ")}
							</p>
						</div>
						<div className="ml-auto flex items-center gap-1">
							<MoveButtons index={index} count={rules.length} up={t("projects.rules.up")} down={t("projects.rules.down")}
								onMove={(to) => changeOrder(index, to)} />
							<Button type="button" variant="secondary" size="sm" onClick={() => setEditing(index)}>{t("common.edit")}</Button>
							<Button type="button" variant="ghost" className="text-destructive" size="icon" aria-label={t("common.delete")} onClick={() => changeOrder(index, null)}><CloseCircleIcon /></Button>
						</div>
					</li>
				))}
			</ol>
			{editing !== null && <RuleEditor {...props} index={editing} close={() => setEditing(null)} />}
		</section>
	);
}

const frameFields = ["platform", "path", "module", "function"] as const;
const eventFields = ["platform", "exception_type", "message", "path", "module", "function"] as const;

function RuleEditor(props: RuleProps & { index: number; close: () => void }) {
	const { t } = useTranslation();
	const { kind, rules, onChange, index, close } = props;
	const current = rules[index];
	const [fields, setFields] = useState<Conditions>(() => current ? selectors(current) : {});
	const [action, setAction] = useState<string>(current && "action" in current ? current.action : "exclude");
	const [parts, setParts] = useState(current && "fingerprint" in current ? current.fingerprint : [""]);
	const [submitted, setSubmitted] = useState(false);
	const fingerprint = kind === "fingerprint_rules";
	const match = buildMatch(fields, fingerprint);
	const validMatch = fingerprint ? fingerprintRule.shape.match.safeParse(match).success : stackRule.shape.match.safeParse(match).success;
	const validKey = !fingerprint || fingerprintRule.shape.fingerprint.safeParse(parts).success;

	function apply() {
		setSubmitted(true);
		if (!validMatch || !validKey) return;
		if (kind === "stacktrace_rules") {
			onChange(rules.toSpliced(index, 1, stackRule.parse({ match, action })));
		} else {
			onChange(rules.toSpliced(index, 1, fingerprintRule.parse({ match, fingerprint: parts })));
		}
		close();
	}

	return (
		<Dialog open onOpenChange={(open) => { if (!open) close(); }}>
			<DialogContent className="max-h-[90dvh] grid-cols-1 overflow-y-auto sm:max-w-xl">
				<DialogHeader className="pr-6">
					<DialogTitle>{t(`projects.rules.${kind}`)} · {index + 1}</DialogTitle>
					<DialogDescription>{t("projects.rules.pattern")}</DialogDescription>
				</DialogHeader>
				<form className="min-w-0 space-y-4" onSubmit={(event) => { event.preventDefault(); event.stopPropagation(); apply(); }}>
					<fieldset className="min-w-0 space-y-3">
						<legend className="text-sm font-semibold">{t("projects.rules.match")}</legend>
						<div className="grid gap-3 sm:grid-cols-2">
							{(fingerprint ? eventFields : frameFields).map((key) => (
								<Field key={key}>
									<FieldLabel htmlFor={`match-${key}`}>{t(`projects.rules.${key}`)}</FieldLabel>
									<Input id={`match-${key}`} className="font-mono" aria-invalid={submitted && !!fields[key] && !ruleText.safeParse(fields[key]).success}
										placeholder={t(`projects.rules.examples.${key}`)} value={fields[key] ?? ""}
										onChange={(event) => setFields({ ...fields, [key]: event.target.value })} />
								</Field>
							))}
						</div>
						{fingerprint && <FieldDescription>{t("projects.rules.frames")}</FieldDescription>}
						{submitted && !validMatch && <FieldError>{t("projects.rules.invalid")}</FieldError>}
					</fieldset>
					{fingerprint ? (
						<fieldset className="min-w-0 space-y-2">
							<legend className="text-sm font-semibold">{t("projects.rules.parts")}</legend>
							<FieldDescription>{t("projects.rules.partHint")}</FieldDescription>
							{parts.map((part, i) => (
								<div className="flex items-center gap-2" key={i}>
									<span className="text-muted-foreground">{i + 1}.</span>
									{part === computedKey ? <Badge variant="secondary" className="mr-auto h-auto shrink whitespace-normal">{t("projects.rules.base")}</Badge> : (
										<Input aria-label={t("projects.rules.part", { number: i + 1 })} value={part} aria-invalid={submitted && !ruleText.safeParse(part).success} placeholder={t("projects.rules.labelExample")}
											onChange={(event) => setParts(parts.with(i, event.target.value))} />
									)}
									{parts.length > 1 && <MoveButtons index={i} count={parts.length} up={t("projects.rules.partUp")} down={t("projects.rules.partDown")}
										onMove={(to) => setParts(reorder(parts, i, to))} />}
									<Button type="button" variant="ghost" size="icon" aria-label={t("common.delete")} onClick={() => setParts(parts.toSpliced(i, 1))}><CloseCircleIcon /></Button>
								</div>
							))}
							<div className="flex flex-wrap gap-2">
								<Button type="button" variant="outline" size="sm" disabled={parts.length >= partLimit} onClick={() => setParts([...parts, ""])}>{t("projects.rules.addLabel")}</Button>
								<Button type="button" variant="outline" size="sm" disabled={parts.length >= partLimit || parts.includes(computedKey)} onClick={() => setParts([...parts, computedKey])}>{t("projects.rules.addBase")}</Button>
							</div>
							{submitted && !validKey && <FieldError>{t("projects.rules.invalidKey")}</FieldError>}
						</fieldset>
					) : (
						<Field>
							<FieldLabel htmlFor="frame-action">{t("projects.rules.action")}</FieldLabel>
							<NativeSelect id="frame-action" value={action} onChange={(event) => setAction(event.target.value)}>
								{actions.map((value) => <NativeSelectOption value={value} key={value}>{t(`projects.rules.${value}`)}</NativeSelectOption>)}
							</NativeSelect>
						</Field>
					)}
					<DialogFooter>
						<Button type="button" variant="outline" onClick={close}>{t("common.cancel")}</Button>
						<Button type="submit">{t("projects.rules.apply")}</Button>
					</DialogFooter>
				</form>
			</DialogContent>
		</Dialog>
	);
}
