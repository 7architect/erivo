import { Controller, type UseFormReturn } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Field, FieldDescription, FieldError, FieldLabel, FieldLegend, FieldSet } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import { Switch } from "@/shared/ui/switch";
import type { FormValues } from "./rule-form";

const optionalNumber = { setValueAs: (value: string) => value === "" || value == null ? null : Number(value) };

export function IncidentFields({ form }: { form: UseFormReturn<FormValues> }) {
	const { t } = useTranslation();
	const { watch, register, control, formState: { errors } } = form;
	const { comparison, operator, notify_recovery } = watch("incident");
	const metric = watch("kind") === "metric" ? watch("metric") : undefined;
	const absolute = comparison === "absolute";
	const percent = comparison === "percent_change" || (metric === "error_rate" && absolute);
	const label = percent ? "alerts.percentThreshold" : metric === "error_rate" ? "alerts.incident.points"
		: metric?.endsWith("_ms") ? "alerts.msThreshold" : "alerts.threshold";
	const recoveryError = errors.incident?.recovery_threshold;

	return (
		<FieldSet className="min-w-0 rounded-xl border p-3">
			<FieldLegend>{t("alerts.incident.trigger")}</FieldLegend>
			<div className="grid gap-3 sm:grid-cols-2">
				<Field>
					<FieldLabel htmlFor="alert-comparison">{t("alerts.incident.comparison")}</FieldLabel>
					<NativeSelect id="alert-comparison" {...register("incident.comparison")}>
						{["absolute", "difference", "percent_change"].map((mode) => (
							<NativeSelectOption key={mode} value={mode}>{t(`alerts.incident.${mode}`)}</NativeSelectOption>
						))}
					</NativeSelect>
				</Field>
				<Field>
					<FieldLabel htmlFor="alert-window">{t("alerts.window")}</FieldLabel>
					<Input id="alert-window" required type="number" min={1} max={120} {...register("window_minutes", { valueAsNumber: true })} />
				</Field>
				{!absolute && <FieldDescription className="sm:col-span-2">{t("alerts.incident.compareHint")} {comparison === "percent_change" && t("alerts.incident.zero")}</FieldDescription>}
				<Field>
					<FieldLabel htmlFor="alert-operator">{t("alerts.incident.operator")}</FieldLabel>
					<NativeSelect id="alert-operator" {...register("incident.operator")}>
						<NativeSelectOption value="gte">{t("alerts.incident.gte")}</NativeSelectOption>
						<NativeSelectOption value="lte">{t("alerts.incident.lte")}</NativeSelectOption>
					</NativeSelect>
				</Field>
				<Field>
					<FieldLabel htmlFor="alert-threshold">{t(label)}</FieldLabel>
					<Input id="alert-threshold" required type="number" min={absolute ? 0 : -2147483648}
						max={absolute && percent ? 100 : 2147483647} {...register("threshold", { valueAsNumber: true })} />
				</Field>
				<Field>
					<FieldLabel htmlFor="alert-recovery">{t("alerts.incident.recovery")}</FieldLabel>
					<Input id="alert-recovery" type="number" step="any" min={absolute ? 0 : undefined} max={absolute && percent ? 100 : undefined}
						placeholder={t("alerts.incident.auto")} aria-invalid={Boolean(recoveryError)} aria-describedby="recovery-hint"
						{...register("incident.recovery_threshold", optionalNumber)} />
					{recoveryError && <FieldError>{t("alerts.incident.invalidRecovery")}</FieldError>}
					<FieldDescription id="recovery-hint">{t(operator === "gte" ? "alerts.incident.lower" : "alerts.incident.higher")}</FieldDescription>
				</Field>
				<Field>
					<FieldLabel htmlFor="alert-missing">{t("alerts.incident.noData")}</FieldLabel>
					<NativeSelect id="alert-missing" {...register("incident.no_data")}>
						<NativeSelectOption value="keep">{t("alerts.incident.keep")}</NativeSelectOption>
						<NativeSelectOption value="recover">{t("alerts.incident.recover")}</NativeSelectOption>
						<NativeSelectOption value="open">{t("alerts.incident.noOpen")}</NativeSelectOption>
					</NativeSelect>
				</Field>
			</div>
			<Field orientation="horizontal">
				<Controller control={control} name="incident.notify_recovery" render={({ field }) => (
					<Switch id="alert-notify" checked={field.value} onCheckedChange={field.onChange} />
				)} />
				<FieldLabel htmlFor="alert-notify">{t("alerts.incident.notify")}</FieldLabel>
			</Field>
			{!notify_recovery && <FieldDescription>{t("alerts.incident.silent")}</FieldDescription>}
			<Field>
				<FieldLabel htmlFor="alert-escalation">{t("alerts.incident.delay")}</FieldLabel>
				<Input id="alert-escalation" type="number" min={1} max={10080} placeholder={t("alerts.incident.off")}
					aria-describedby="escalation-hint" {...register("incident.escalation_minutes", optionalNumber)} />
				<FieldDescription id="escalation-hint">{t("alerts.incident.hint")}</FieldDescription>
			</Field>
		</FieldSet>
	);
}
