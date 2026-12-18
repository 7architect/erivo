import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { Controller, useFieldArray, useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { ErrorAlert } from "@/components/error-alert";
import type { AlertRule, AlertRuleInput } from "@/entities/alert";
import { Button } from "@/shared/ui/button";
import { Checkbox } from "@/shared/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/shared/ui/dialog";
import { Field, FieldDescription, FieldError, FieldLabel, FieldLegend, FieldSet } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/shared/ui/select";
import { Switch } from "@/shared/ui/switch";
import { IncidentFields } from "./incident-fields";
import { channelFields, channelTypes, ruleKinds, emptyAction, emptyRule, fromRule, levels, metrics, schema, toInput, type FormValues } from "./rule-form";

export function AlertRuleDialog({ rule, pending, error, onSubmit, onClose }: {
	rule: AlertRule | null;
	pending: boolean;
	error: unknown;
	onSubmit: (body: AlertRuleInput) => void;
	onClose: () => void;
}) {
	const { t } = useTranslation();
	const [channels, setChannels] = useState(false);
	const [opener] = useState(() => document.activeElement);
	const form = useForm<FormValues>({ resolver: zodResolver(schema), defaultValues: rule ? fromRule(rule) : emptyRule });
	const { control, register, watch, formState: { errors, dirtyFields } } = form;
	const actions = useFieldArray({ control, name: "actions" });
	const tags = useFieldArray({ control, name: "tags" });
	const kind = watch("kind");
	const periodic = kind === "event_frequency" || kind === "metric";
	const submit = form.handleSubmit((values) => onSubmit(toInput(values, rule, dirtyFields)));
	const next = async () => {
		if (await form.trigger(["name", "tags", "incident"], { shouldFocus: true })) setChannels(true);
	};

	return (
		<Dialog open onOpenChange={(open) => { if (!pending && !open) onClose(); }}>
			<DialogContent
				showCloseButton={false}
				className="max-h-[94dvh] grid-rows-[auto_minmax(0,1fr)_auto] gap-3 [overflow-wrap:anywhere] sm:max-w-2xl"
				onCloseAutoFocus={(event) => {
					event.preventDefault();
					if (opener instanceof HTMLElement) opener.focus();
				}}
			>
				<DialogHeader>
					<DialogTitle>{rule ? t("alerts.edit") : t("alerts.create")}</DialogTitle>
					<DialogDescription aria-live="polite">{t("alerts.step", {
						step: channels ? 2 : 1, name: t(channels ? "alerts.channels" : "alerts.conditions"),
					})}</DialogDescription>
				</DialogHeader>
				<form key={String(channels)} id="alert-rule" className="-mx-1 min-w-0 space-y-4 overflow-y-auto p-1" onSubmit={(event) => {
					event.preventDefault();
					if (pending) return;
					if (channels) void submit(event);
					else void next();
				}}>
					{!channels ? <>
						<div className="grid gap-3 sm:grid-cols-2">
							<Field>
								<FieldLabel htmlFor="alert-name">{t("alerts.columns.name")}</FieldLabel>
								<Input id="alert-name" required maxLength={100} aria-invalid={Boolean(errors.name)} aria-describedby={errors.name ? "alert-name-error" : undefined} {...register("name")} />
								{errors.name && <FieldError id="alert-name-error">{t("common.required")}</FieldError>}
							</Field>
							<Field>
								<FieldLabel htmlFor="alert-kind">{t("alerts.columns.kind")}</FieldLabel>
								<Controller control={control} name="kind" render={({ field }) => (
									<Select value={field.value} onValueChange={field.onChange}>
										<SelectTrigger id="alert-kind" className="w-full" aria-describedby="alert-example"><SelectValue /></SelectTrigger>
										<SelectContent>{ruleKinds.map((type) => <SelectItem key={type} value={type}>{t(`alerts.kinds.${type}`)}</SelectItem>)}</SelectContent>
									</Select>
								)} />
							</Field>
						</div>
						<div id="alert-example" role="status" className="rounded-lg bg-muted p-3 text-sm">
							{t(`alerts.examples.${kind}`)}
						</div>
						{(rule?.kind === "metric" || rule?.kind === "event_frequency") && <FieldDescription>{t("alerts.incident.editHint")}</FieldDescription>}
						{rule && rule.kind !== kind && Object.keys(rule.filters).length > 0 && <Field key={kind} orientation="horizontal">
							<Checkbox id="replace-conditions" required />
							<FieldLabel htmlFor="replace-conditions">{t("alerts.changeKind")}</FieldLabel>
						</Field>}
						{kind !== "uptime" && kind !== "cron" && <>
							<div className="grid gap-3 sm:grid-cols-2">
								{kind === "metric" ? <Field>
									<FieldLabel htmlFor="alert-metric">{t("alerts.metric")}</FieldLabel>
									<Controller name="metric" control={control} render={({ field }) => <Select value={field.value} onValueChange={field.onChange}>
										<SelectTrigger id="alert-metric" className="w-full"><SelectValue /></SelectTrigger>
										<SelectContent>{metrics.map((type) => <SelectItem key={type} value={type}>{t(`alerts.metrics.${type}`)}</SelectItem>)}</SelectContent>
									</Select>} />
								</Field> : <Field>
									<FieldLabel htmlFor="alert-level">{t("issues.columns.level")}</FieldLabel>
									<Controller name="level" control={control} render={({ field }) => <Select value={field.value || "all"} onValueChange={(value) => field.onChange(value === "all" ? "" : value)}>
										<SelectTrigger id="alert-level" className="w-full"><SelectValue /></SelectTrigger>
										<SelectContent>
											<SelectItem value="all">{t("logs.allLevels")}</SelectItem>
											{field.value && !levels.includes(field.value) && field.value !== "all" && <SelectItem value={field.value}>{field.value}</SelectItem>}
											{levels.map((level) => <SelectItem key={level} value={level}>{level}</SelectItem>)}
										</SelectContent>
									</Select>} />
								</Field>}
								<Field>
									<FieldLabel htmlFor="alert-environment">{t("issues.environment")}</FieldLabel>
									<Input id="alert-environment" placeholder={t("alerts.anyEnvironment")} {...register("environment")} />
								</Field>
							</div>
							{kind !== "metric" && <div className="space-y-2">
								<FieldDescription>{t("alerts.matchAll")}</FieldDescription>
								{tags.fields.map((tag, index) => {
									const error = errors.tags?.[index]?.key;
									return <div key={tag.id} className="grid gap-2 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
										<Field>
											<FieldLabel htmlFor={`tag-key-${index}`}>{t("alerts.tagKey")}</FieldLabel>
											<Input id={`tag-key-${index}`} aria-invalid={Boolean(error)} aria-describedby={error ? `tag-error-${index}` : undefined} {...register(`tags.${index}.key`)} />
											{error && <FieldError id={`tag-error-${index}`}>{t(error.message ?? "common.invalidValue")}</FieldError>}
										</Field>
										<Field>
											<FieldLabel htmlFor={`tag-value-${index}`}>{t("alerts.tagValue")}</FieldLabel>
											<Input id={`tag-value-${index}`} {...register(`tags.${index}.value`)} />
										</Field>
										<Button type="button" variant="ghost" onClick={() => tags.remove(index)}>{t("alerts.removeTag")}</Button>
									</div>;
								})}
								<Button type="button" variant="outline" size="sm" onClick={() => tags.append({ key: "", value: "" })}>{t("alerts.addTag")}</Button>
							</div>}
							{kind === "event_frequency" && <Field>
								<FieldLabel htmlFor="alert-scope">{t("alerts.scope")}</FieldLabel>
								<Controller control={control} name="scope" render={({ field }) => <Select value={field.value} onValueChange={field.onChange}>
									<SelectTrigger id="alert-scope" className="w-full"><SelectValue /></SelectTrigger>
									<SelectContent>
										<SelectItem value="issue">{t("alerts.perIssue")}</SelectItem>
										<SelectItem value="project">{t("alerts.perProject")}</SelectItem>
									</SelectContent>
								</Select>} />
							</Field>}
							{periodic ? <IncidentFields form={form} /> : <Field>
								<FieldLabel htmlFor="alert-cooldown">{t("alerts.cooldown")}</FieldLabel>
								<Input id="alert-cooldown" required type="number" min={1} max={86400} aria-describedby="pause-hint" {...register("cooldown", { valueAsNumber: true })} />
								<FieldDescription id="pause-hint">{t("alerts.pauseHint")}</FieldDescription>
							</Field>}
						</>}
						<Field orientation="horizontal">
							<Controller name="is_active" control={control} render={({ field }) => <Switch id="alert-active" checked={field.value} onCheckedChange={field.onChange} />} />
							<FieldLabel htmlFor="alert-active">{t("projects.active")}</FieldLabel>
						</Field>
					</> : <FieldSet className="min-w-0">
						<FieldLegend className="max-w-full truncate">{watch("name")}</FieldLegend>
						<FieldDescription>{t("alerts.formDescription")}</FieldDescription>
						{actions.fields.map((item, index) => {
							const action = watch(`actions.${index}`);
							const fields = channelFields[action.type];
							const integration = action.type === "jira" || action.type === "linear" || action.type === "pagerduty";
							return (
								<div key={item.id} className="grid gap-3 rounded-lg border p-3 sm:grid-cols-2">
									<Field>
										<FieldLabel htmlFor={`alert-channel-${index}`}>{t("alerts.channel.type")} {index + 1}</FieldLabel>
										<Controller control={control} name={`actions.${index}.type`} render={({ field }) => (
											<Select value={field.value} disabled={Boolean(action.channelId)} onValueChange={(type) => {
												form.setValue(`actions.${index}`, emptyAction);
												form.clearErrors(`actions.${index}`);
												field.onChange(type);
											}}>
												<SelectTrigger id={`alert-channel-${index}`} className="w-full"><SelectValue /></SelectTrigger>
												<SelectContent>{channelTypes.map((type) => <SelectItem key={type} value={type}>{t(`alerts.channel.types.${type}`)}</SelectItem>)}</SelectContent>
											</Select>
										)} />
									</Field>
									{fields.map((key) => {
										const id = `alert-${index}-${key}`;
										const saved = action.configured?.includes(key);
										const optional = key === "from" || key === "secret";
										const label = key === "token" && integration ? `${action.type}Token` : key === "chat_id" ? "chatId" : key;
										const error = errors.actions?.[index]?.[key];
										return <Field key={key}>
											<FieldLabel htmlFor={id}>
												{t(`alerts.channel.${label}`)} {optional && t("alerts.optional")}
											</FieldLabel>
											<Input id={id} type={key === "token" || key === "secret" ? "password" : key === "jira_email" ? "email" : "text"} autoComplete="off"
												placeholder={saved ? t("alerts.channel.configured") : undefined} aria-required={!optional && !saved}
												aria-invalid={Boolean(error)} aria-describedby={error ? `${id}-error` : saved ? `${id}-hint` : undefined}
												{...register(`actions.${index}.${key}`)} />
											{saved && <FieldDescription id={`${id}-hint`}>{t("alerts.channel.replaceHint")}</FieldDescription>}
											{error && <FieldError id={`${id}-error`}>{t(error.message ?? "common.invalidValue")}</FieldError>}
										</Field>;
									})}
									{(action.type === "jira" || action.type === "linear") && <FieldDescription className="sm:col-span-2">
										{t(`alerts.channel.${action.type}Hint`)}
									</FieldDescription>}
									{actions.fields.length > 1 && <Button type="button" className="self-end justify-self-end" variant="ghost" size="sm" onClick={() => actions.remove(index)}>
										{t("alerts.channel.remove")} {index + 1}
									</Button>}
								</div>
							);
						})}
						<Button type="button" className="self-start" variant="outline" size="sm" disabled={actions.fields.length >= 10} onClick={() => actions.append(emptyAction)}>
							{t("alerts.channel.add")}
						</Button>
					</FieldSet>}
				</form>
				<DialogFooter className="flex-row flex-wrap justify-end">
					{channels && Boolean(error) && <ErrorAlert title={t("alerts.saveError")} error={error} />}
					<Button type="button" variant="outline" disabled={pending} onClick={onClose}>{t("common.cancel")}</Button>
					{channels && <Button type="button" variant="outline" disabled={pending} onClick={() => setChannels(false)}>{t("alerts.back")}</Button>}
					<Button type="submit" form="alert-rule" disabled={pending}>{t(channels ? "common.save" : "alerts.next")}</Button>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}
