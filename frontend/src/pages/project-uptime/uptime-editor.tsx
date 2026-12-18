import { zodResolver } from "@hookform/resolvers/zod";
import { Controller, useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { z } from "zod";
import type { UptimeMonitor, UptimeMonitorInput } from "@/entities/monitor";
import { ErrorAlert } from "@/components/error-alert";
import { Button } from "@/shared/ui/button";
import { DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/shared/ui/dialog";
import { Field, FieldError, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Switch } from "@/shared/ui/switch";

const schema = z.object({
	slug: z.string().trim().regex(/^[a-z0-9][a-z0-9-]*$/),
	name: z.string().trim().min(1),
	url: z.string().trim().url().regex(/^https?:\/\//i),
	interval_seconds: z.number().int().min(30).max(2147483647),
	timeout_seconds: z.number().int().min(1).max(120),
	codes: z.string().trim().regex(/^[1-5]\d\d(\s*,\s*[1-5]\d\d)*$/).refine((value) => {
		const codes = value.split(",").map(Number);
		return new Set(codes).size === codes.length;
	}),
	max_latency_ms: z.number().int().min(1).max(120000).nullable(),
	is_active: z.boolean(),
});

export function UptimeEditor({ monitor, pending, error, onSubmit, onCancel }: {
	monitor: UptimeMonitor | null;
	pending: boolean;
	error: Error | null;
	onSubmit: (body: UptimeMonitorInput) => void;
	onCancel: () => void;
}) {
	const { t } = useTranslation();
	const { control, register, handleSubmit, formState: { errors } } = useForm<z.infer<typeof schema>>({
		resolver: zodResolver(schema),
		defaultValues: {
			name: monitor?.name ?? "", slug: monitor?.slug ?? "", url: monitor?.url ?? "",
			interval_seconds: monitor?.interval_seconds ?? 60, timeout_seconds: monitor?.timeout_seconds ?? 10,
			codes: monitor?.expected_statuses?.join(", ") ?? String(monitor?.expected_status ?? 200),
			max_latency_ms: monitor?.max_latency_ms ?? null, is_active: monitor?.is_active ?? true,
		},
	});
	return (
		<DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-xl">
			<DialogHeader>
				<DialogTitle>{t(monitor ? "common.edit" : "uptime.create")}</DialogTitle>
				<DialogDescription>{t("pulse.intro")}</DialogDescription>
			</DialogHeader>
			<form className="space-y-4" onSubmit={handleSubmit(({ codes, ...values }) => {
				const statuses = codes.split(",").map(Number);
				onSubmit({ ...values, expected_status: statuses[0], expected_statuses: statuses.length > 1 ? statuses : null });
			})}>
				<div className="grid gap-3 sm:grid-cols-2">
					<Field>
						<FieldLabel htmlFor="monitor-name">{t("uptime.columns.name")}</FieldLabel>
						<Input id="monitor-name" required {...register("name")} />
						{errors.name && <FieldError>{t("common.required")}</FieldError>}
					</Field>
					<Field>
						<FieldLabel htmlFor="monitor-slug">{t("watch.slug")}</FieldLabel>
						<Input id="monitor-slug" required readOnly={!!monitor} {...register("slug")} />
						{errors.slug && <FieldError>{t("pulse.slugHint")}</FieldError>}
					</Field>
				</div>
				<Field>
					<FieldLabel htmlFor="monitor-url">{t("pulse.url")}</FieldLabel>
					<Input id="monitor-url" type="url" required {...register("url")} />
					{errors.url && <FieldError>{t("common.invalidValue")}</FieldError>}
				</Field>
				<Field>
					<FieldLabel htmlFor="monitor-status">{t("pulse.codes")}</FieldLabel>
					<Input id="monitor-status" required aria-invalid={!!errors.codes} {...register("codes")} />
					{errors.codes ? <FieldError>{t("pulse.codeHint")}</FieldError> : <p className="text-xs text-muted-foreground">{t("pulse.codeHint")}</p>}
				</Field>
				<div className="grid gap-3 sm:grid-cols-3">
					<Field>
						<FieldLabel htmlFor="monitor-interval">{t("uptime.form.interval")}</FieldLabel>
						<Input id="monitor-interval" type="number" required min={30} max={2147483647} {...register("interval_seconds", { valueAsNumber: true })} />
					</Field>
					<Field>
						<FieldLabel htmlFor="monitor-timeout">{t("uptime.form.timeout")}</FieldLabel>
						<Input id="monitor-timeout" type="number" required min={1} max={120} {...register("timeout_seconds", { valueAsNumber: true })} />
					</Field>
					<Field>
						<FieldLabel htmlFor="monitor-limit">{t("pulse.limit")}</FieldLabel>
						<Input id="monitor-limit" type="number" min={1} max={120000} {...register("max_latency_ms", { setValueAs: (value) => value === "" || value == null ? null : Number(value) })} />
					</Field>
				</div>
				<p className="text-xs text-muted-foreground">{t("pulse.timeoutHint")}</p>
				<Field orientation="horizontal">
					<Controller name="is_active" control={control} render={({ field }) => <Switch id="monitor-active" checked={field.value} onCheckedChange={field.onChange} />} />
					<FieldLabel htmlFor="monitor-active">{t("watch.active")}</FieldLabel>
				</Field>
				<ErrorAlert error={error} />
				<DialogFooter>
					<Button variant="outline" type="button" disabled={pending} onClick={onCancel}>{t("common.cancel")}</Button>
					<Button type="submit" disabled={pending}>{t(monitor ? "common.save" : "common.create")}</Button>
				</DialogFooter>
			</form>
		</DialogContent>
	);
}
