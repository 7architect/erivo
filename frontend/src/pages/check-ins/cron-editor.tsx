import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ErrorAlert } from "@/components/error-alert";
import type { components } from "@/shared/api/schema";
import { ApiError } from "@/shared/api/unwrap";
import { Button } from "@/shared/ui/button";
import { DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/shared/ui/dialog";
import { Field, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import { Switch } from "@/shared/ui/switch";

type Monitor = components["schemas"]["CronMonitorOut"];
type Interval = components["schemas"]["IntervalSchedule"];
const limits = { minute: 525600, hour: 8760, day: 365, week: 52, month: 12, year: 1 };
const units: Interval["unit"][] = ["minute", "hour", "day", "week", "month", "year"];

export function CronEditor({ monitor, pending, error, onSubmit, onCancel }: {
	monitor: Monitor | null;
	pending: boolean;
	error: Error | null;
	onSubmit: (body: components["schemas"]["CronMonitorIn"]) => void;
	onCancel: () => void;
}) {
	const { t } = useTranslation();
	const config = monitor?.config;
	const schedule = config?.schedule;
	const [kind, setKind] = useState<string>(schedule?.type ?? (monitor ? "none" : "interval"));
	const [unit, setUnit] = useState<Interval["unit"]>(schedule?.type === "interval" ? schedule.unit : "hour");

	function submit(form: FormData) {
		const text = (name: string) => String(form.get(name) ?? "").trim();
		onSubmit({
			name: text("name"), slug: text("slug"), environment: monitor?.environment ?? text("environment"), is_active: form.has("active"),
			config: kind === "none" ? null : {
				schedule: kind === "interval" ? { type: "interval", unit, value: Number(text("interval")) }
					: { type: "crontab", value: text("crontab") },
				timezone: text("timezone"), checkin_margin: Number(text("margin")), max_runtime: Number(text("runtime")),
				failure_issue_threshold: Number(text("failures")), recovery_threshold: Number(text("recovery")),
			},
		});
	}

	return (
		<DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-xl">
			<DialogHeader>
				<DialogTitle>{t(monitor ? "common.edit" : "uptime.create")}</DialogTitle>
				<DialogDescription>{t("watch.setup")}</DialogDescription>
			</DialogHeader>
			<form className="space-y-4" onSubmit={(event) => {
				event.preventDefault();
				submit(new FormData(event.currentTarget));
			}}>
				<Field>
					<FieldLabel htmlFor="name">{t("uptime.columns.name")}</FieldLabel>
					<Input id="name" name="name" required pattern=".*\S.*" maxLength={128} defaultValue={monitor?.name} />
				</Field>
				<div className="grid gap-3 sm:grid-cols-2">
					<Field>
						<FieldLabel htmlFor="slug">{t("watch.slug")}</FieldLabel>
						<Input id="slug" name="slug" readOnly={!!monitor} required pattern="[A-Za-z0-9][A-Za-z0-9_.\-]*" maxLength={128} defaultValue={monitor?.slug} />
					</Field>
					<Field>
						<FieldLabel htmlFor="environment">{t("watch.environment")}</FieldLabel>
						<Input id="environment" name="environment" readOnly={!!monitor} required pattern=".*\S.*" maxLength={64} defaultValue={monitor?.environment ?? "production"} />
					</Field>
				</div>
				<Field>
					<FieldLabel htmlFor="schedule">{t("watch.schedule")}</FieldLabel>
					<NativeSelect className="w-full" id="schedule" value={kind} onChange={(e) => setKind(e.target.value)}>
						{["interval", "crontab", "none"].map((key) => <NativeSelectOption key={key} value={key}>{t(`watch.${key}`)}</NativeSelectOption>)}
					</NativeSelect>
				</Field>
				{kind === "none" ? <p className="text-sm text-muted-foreground">{t("watch.noMiss")}</p> : <>
					{kind === "interval" ? <div className="flex gap-2">
						<Input aria-label={t("watch.interval")} name="interval" type="number" required min={1} max={limits[unit]} defaultValue={schedule?.type === "interval" ? schedule.value : 1} />
						<NativeSelect aria-label={t("watch.unit")} className="shrink-0" value={unit} onChange={(e) => {
							const value = units.find((key) => key === e.target.value);
							if (value) setUnit(value);
						}}>
							{units.map((key) => <NativeSelectOption key={key} value={key}>{t(`watch.${key}`)}</NativeSelectOption>)}
						</NativeSelect>
					</div> : <Field>
						<Input aria-label={t("watch.crontab")} name="crontab" required pattern="\s*\S+(\s+\S+){4}\s*" maxLength={128} defaultValue={schedule?.type === "crontab" ? schedule.value : "0 9 * * 1-5"} />
						<p className="text-xs text-muted-foreground">{t("watch.cronHelp")}</p>
					</Field>}
					<Field>
						<FieldLabel htmlFor="timezone">{t("watch.zone")}</FieldLabel>
						<Input id="timezone" name="timezone" required maxLength={128} defaultValue={config?.timezone ?? "UTC"} />
					</Field>
					<div className="grid gap-3 sm:grid-cols-2">
						{[
							{ key: "margin", min: 0, max: 1440, value: config?.checkin_margin ?? 1 },
							{ key: "runtime", min: 1, max: 40320, value: config?.max_runtime ?? 30 },
							{ key: "failures", min: 1, max: 100, value: config?.failure_issue_threshold ?? 1 },
							{ key: "recovery", min: 1, max: 100, value: config?.recovery_threshold ?? 1 },
						].map(({ key, min, max, value }) => <Field key={key}>
							<FieldLabel htmlFor={key}>{t(`watch.${key}`)}</FieldLabel>
							<Input type="number" id={key} name={key} required min={min} max={max} defaultValue={value} />
						</Field>)}
					</div>
					<p className="text-xs text-muted-foreground">{t("watch.signals")} {t("watch.thresholds")}</p>
				</>}
				<Field orientation="horizontal">
					<Switch id="active" name="active" defaultChecked={monitor?.is_active ?? true} />
					<FieldLabel htmlFor="active">{t("watch.active")}</FieldLabel>
				</Field>
				{monitor?.config_source === "sdk" && <p className="text-sm font-medium">{t("watch.sdk")}</p>}
				<ErrorAlert error={error instanceof ApiError && error.status === 422 ? t("watch.invalid") : error} />
				<DialogFooter>
					<Button type="button" variant="outline" disabled={pending} onClick={onCancel}>{t("common.cancel")}</Button>
					<Button type="submit" disabled={pending}>{t(monitor ? "common.save" : "common.create")}</Button>
				</DialogFooter>
			</form>
		</DialogContent>
	);
}
