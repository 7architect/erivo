import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useRef, useState } from "react";
import { Controller, useFieldArray, useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Link, useBeforeUnload, useBlocker, useNavigate, useParams } from "react-router";
import { ArrowDownIcon } from "@solar-icons/react/linear/arrow-down";
import { ArrowUpIcon } from "@solar-icons/react/linear/arrow-up";
import { AddCircleIcon } from "@solar-icons/react/linear/add-circle";
import { CopyIcon } from "@solar-icons/react/linear/copy";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Badge } from "@/shared/ui/badge";
import { Card, CardContent } from "@/shared/ui/card";
import { ProjectSelect } from "@/blocks/project-select";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { PeriodSelect } from "@/components/period-select";
import { dashboardApi, dashboardKeys, dashboardsQuery, statsPeriods, widgetTypes, type DashboardConfig, type DashboardInput } from "@/entities/dashboard";
import { meQuery } from "@/entities/session";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/shared/ui/alert-dialog";
import { Button } from "@/shared/ui/button";
import { Field, FieldError, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/shared/ui/select";
import { Skeleton } from "@/shared/ui/skeleton";
import { Switch } from "@/shared/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import { Textarea } from "@/shared/ui/textarea";
import { DashboardCanvas } from "./dashboard-canvas";
import { WidgetValue } from "./dashboard-widget";
import { compileFormula, formulaVariables } from "./formula";
import { MetricField } from "./metric-field";
import { dashboardPreset } from "./presets";
import { dashboardPeriod, dashboardSchema, emptyWidget, numberFormats, parseWidgets, projectsWithIngestion, widgetDisplay, widgetDisplays, widgetWidths } from "./widget-config";

export function DashboardEditorPage() {
	const { org = "", dashboardId } = useParams();
	const { t } = useTranslation();
	const list = useQuery({ ...dashboardsQuery(org), enabled: Boolean(dashboardId) });
	const user = useQuery(meQuery());
	const dashboard = list.data?.find((item) => String(item.id) === dashboardId);
	const path = `/o/${org}/dashboards`;

	if (dashboardId && (list.isPending || user.isPending)) return <Skeleton className="h-52" />;
	const error = dashboardId && (list.error || user.error);
	const feedback = error && <div className="space-y-2">
		<ErrorAlert error={error} />
		<Button variant="outline" onClick={() => {
			if (list.error) void list.refetch();
			if (user.error) void user.refetch();
		}}>{t("common.retry")}</Button>
	</div>;
	if (error && (!list.data || !user.data)) return feedback;
	if (dashboardId && (!dashboard || dashboard.user_id !== user.data?.id)) {
		return <EmptyState
			title={t(dashboard ? "dashboards.editor.readOnly" : "common.noResults")}
			action={<Button asChild variant="outline"><Link to={dashboard ? `${path}/${dashboard.id}` : path}>{t("dashboards.back")}</Link></Button>}
		/>;
	}

	if (dashboard && parseWidgets(dashboard).length !== dashboard.widgets.length) {
		return <EmptyState title={t("dashboards.ui.invalidWidgets")} action={<Button asChild variant="outline"><Link to={`${path}/${dashboard.id}`}>{t("dashboards.back")}</Link></Button>} />;
	}

	return <>
		{feedback}
		<Editor key={`${org}/${dashboardId ?? "new"}`} org={org} dashboard={dashboard} path={path} />
	</>;
}

function Editor({ org, dashboard, path }: { org: string; dashboard?: DashboardConfig; path: string }) {
	const { t } = useTranslation();
	const { params, apply } = useUrlFilters();
	const period = dashboardPeriod(params);
	const preset = dashboard ? undefined : dashboardPreset(params.get("preset"), t);
	const backParams = new URLSearchParams(params);
	backParams.delete("preset");
	const search = backParams.size ? `?${backParams}` : "";
	const navigate = useNavigate();
	const client = useQueryClient();
	const allowExit = useRef(false);
	const [index, select] = useState(0);
	const settings = useRef<HTMLElement>(null);
	function selectSettings(position: number) {
		select(position);
		requestAnimationFrame(() => settings.current?.scrollIntoView({ block: "nearest" }));
	}
	const existing = preset?.widgets ?? parseWidgets(dashboard);
	const form = useForm<DashboardInput>({
		resolver: zodResolver(dashboardSchema),
		defaultValues: {
			name: dashboard?.name ?? preset?.name ?? "",
			shared: dashboard?.shared ?? false,
			widgets: existing.length ? existing : [{ ...emptyWidget }],
		},
	});
	const { fields, append, insert, move, remove } = useFieldArray({ control: form.control, name: "widgets" });
	const widgets = form.watch("widgets");
	const widget = widgets[index];
	const shared = form.watch("shared");
	const errors = form.formState.errors;
	const widgetErrors = errors.widgets?.[index];
	const formula = widget?.type === "formula" ? compileFormula(widget.formula ?? "") : undefined;
	const hasMetric = widget?.type === "metric" || Boolean(formula?.variables.has("metric"));
	const save = useMutation({
		mutationFn: (values: DashboardInput) => dashboard ? dashboardApi.update(org, dashboard.id, values) : dashboardApi.create(org, values),
		onSuccess: (item) => {
			client.setQueryData<DashboardConfig[]>(dashboardKeys.list(org), (current) => [...(current ?? []).filter((entry) => entry.id !== item.id), item]);
			void client.invalidateQueries({ queryKey: dashboardKeys.list(org) });
			allowExit.current = true;
			navigate(`${path}/${item.id}${search}`, { replace: true });
		},
	});
	const dirty = form.formState.isDirty;
	const blocker = useBlocker(({ currentLocation, nextLocation }) =>
		!allowExit.current && (dirty || save.isPending) && currentLocation.pathname !== nextLocation.pathname);
	useBeforeUnload(useCallback((event) => {
		if (!allowExit.current && (dirty || save.isPending)) {
			event.preventDefault();
			event.returnValue = "";
		}
	}, [dirty, save.isPending]));

	function clearMetric() {
		form.setValue(`widgets.${index}.metric_name`, null);
		form.setValue(`widgets.${index}.metric_type`, null);
		form.setValue(`widgets.${index}.metric_unit`, null);
	}

	const submit = form.handleSubmit((values) => {
		if (save.isPending) return;
		for (const [position, item] of values.widgets.entries()) {
			const parsed = item.type === "formula" ? compileFormula(item.formula ?? "") : undefined;
			if (item.type === "formula" && !parsed) {
				selectSettings(position);
				form.setError(`widgets.${position}.formula`, { message: t("dashboards.formula.invalid") });
				return;
			}
			if ((item.type === "metric" || parsed?.variables.has("metric")) && (!item.project_slug || !item.metric_name)) {
				selectSettings(position);
				form.setError(`widgets.${position}.metric_name`, { message: t("dashboards.widget.metricProjectRequired") });
				return;
			}
			if (!widgetDisplays(item).includes(item.display)) item.display = "auto";
			if (item.type !== "formula") item.formula = null;
			if (item.type !== "metric" && !parsed?.variables.has("metric")) {
				item.metric_name = item.metric_type = item.metric_unit = null;
			}
		}
		save.mutate(values);
	}, (invalid) => {
		const first = invalid.widgets?.findIndex?.(Boolean) ?? -1;
		if (first >= 0 && !invalid.name) selectSettings(first);
	});

	return (
		<form className="space-y-5" onSubmit={submit}>
			<PageHeader title={t(dashboard ? "dashboards.edit" : "dashboards.create")} className="max-sm:flex-col"
				description={t("dashboards.createDescription")}
				meta={dirty && <Badge variant="secondary">{t("dashboards.editor.unsaved")}</Badge>} actions={
				<>
					<Button variant="outline" asChild>
						<Link to={dashboard ? `${path}/${dashboard.id}${search}` : `${path}${search}`}>{t("common.cancel")}</Link>
					</Button>
					<Button type="submit" disabled={save.isPending}>{t(save.isPending ? "dashboards.ui.saving" : "common.save")}</Button>
				</>
			} />
			<ErrorAlert error={save.error} />
			{Object.keys(errors).length > 0 && <FieldError>{t("common.checkFields")}</FieldError>}
			<fieldset disabled={save.isPending} className="min-w-0 space-y-5">
				<Card>
					<CardContent className="grid items-center gap-4 md:grid-cols-2">
						<Field>
							<FieldLabel htmlFor="dashboard-name">{t("dashboards.fields.name")}</FieldLabel>
							<Input id="dashboard-name" maxLength={100} placeholder={t("dashboards.ui.nameHint")} aria-invalid={Boolean(errors.name)} {...form.register("name")} />
							{errors.name && <FieldError>{t("common.required")}</FieldError>}
						</Field>
						<Field orientation="horizontal">
							<Controller name="shared" control={form.control} render={({ field }) => <Switch id="dashboard-shared" checked={field.value} onCheckedChange={field.onChange} />} />
							<div className="space-y-1">
								<FieldLabel htmlFor="dashboard-shared">{t("dashboards.fields.shared")}</FieldLabel>
								<p className="text-xs text-muted-foreground">{t(shared ? "dashboards.ui.sharedHint" : "dashboards.ui.privateHint")}</p>
							</div>
						</Field>
					</CardContent>
				</Card>
				<div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_21rem] xl:grid-cols-[minmax(0,1fr)_24rem]">
					<section className="order-2 min-w-0 rounded-xl border bg-muted/25 p-3 lg:sticky lg:top-[calc(var(--header-height)+1rem)] lg:order-1" aria-label={t("dashboards.preview")}>
						<Tabs defaultValue={dashboard || preset ? "board" : "widget"} className="gap-4 wrap-anywhere">
							<div className="flex flex-wrap items-center justify-between gap-2">
								<TabsList className="max-w-full [&_button]:text-xs" aria-label={t("dashboards.preview")}>
									<TabsTrigger value="widget">{t("dashboards.editor.widgetPreview")}</TabsTrigger>
									<TabsTrigger value="board">{t("dashboards.editor.boardPreview")}</TabsTrigger>
								</TabsList>
								<PeriodSelect value={period} options={statsPeriods} onValueChange={(next) => apply({ period: next })} />
							</div>
							{params.has("project") && <p className="text-xs text-muted-foreground">{t("dashboards.ui.previewHint")}</p>}
							<TabsContent value="widget">
								{widget && <WidgetValue org={org} widget={widget} period={period} includeIngestion={projectsWithIngestion(widgets).has(widget.project_slug ?? "")} preview />}
							</TabsContent>
							<TabsContent value="board">
								<DashboardCanvas org={org} widgets={widgets} period={period} selection={{ index, select: selectSettings, ids: fields.map(({ id }) => id) }} />
							</TabsContent>
						</Tabs>
					</section>
					<aside className="order-1 min-w-0 space-y-4 rounded-xl border bg-card p-4 lg:order-2">
						<section className="space-y-3 border-b pb-3" aria-labelledby="dashboard-widgets">
							<div className="flex flex-wrap items-center justify-between gap-2">
								<h2 id="dashboard-widgets" className="text-sm font-semibold">{t("dashboards.widgets")} · {fields.length}</h2>
								<Button type="button" variant="outline" size="sm" onClick={() => { append({ ...emptyWidget }); selectSettings(fields.length); }}><AddCircleIcon />{t("dashboards.widget.add")}</Button>
							</div>
							<ol className="max-h-52 space-y-1 overflow-y-auto p-0.5">
								{fields.map(({ id }, position) => {
									const entry = widgets[position];
									if (!entry) return null;
									return <li key={id}>
										<Button type="button" variant={position === index ? "secondary" : "ghost"} aria-pressed={position === index}
											className="h-auto w-full justify-start gap-3 px-2 py-2 text-left" onClick={() => selectSettings(position)}>
											<Badge variant={position === index ? "default" : "outline"}>{position + 1}</Badge>
											<span className="grid min-w-0 flex-1">
												<span className="truncate">{entry.title || t(`dashboards.widget.types.${entry.type}`)}</span>
												<span className="truncate text-xs font-normal text-muted-foreground">{entry.project_slug || t("projects.all")} · {t(`dashboards.widget.displays.${widgetDisplay(entry)}`)}</span>
											</span>
											{errors.widgets?.[position] && <span className="text-destructive" aria-label={t("common.checkFields")}>!</span>}
										</Button>
									</li>;
								})}
							</ol>
						</section>
						{widget && <section key={fields[index]?.id} ref={settings} className="scroll-mt-20 space-y-3" aria-labelledby="widget-settings">
							<div className="flex items-center justify-between gap-2">
								<h2 id="widget-settings" className="text-sm font-semibold">{t("dashboards.editor.settings")}</h2>
								<div className="flex items-center gap-1">
									<Button type="button" size="icon-sm" variant="ghost" aria-label={t("dashboards.editor.up")} disabled={index === 0} onClick={() => { move(index, index - 1); select(index - 1); }}><ArrowUpIcon /></Button>
									<Button type="button" size="icon-sm" variant="ghost" aria-label={t("dashboards.editor.down")} disabled={index === fields.length - 1} onClick={() => { move(index, index + 1); select(index + 1); }}><ArrowDownIcon /></Button>
								</div>
							</div>
							<Field>
								<FieldLabel htmlFor="widget-title">{t("dashboards.widget.title")}</FieldLabel>
								<Input key={fields[index]?.id} id="widget-title" aria-invalid={Boolean(widgetErrors?.title)} {...form.register(`widgets.${index}.title`)} />
								{widgetErrors?.title && <FieldError>{t("common.required")}</FieldError>}
							</Field>
							<Field>
								<FieldLabel htmlFor="widget-type">{t("dashboards.widget.type")}</FieldLabel>
								<Controller name={`widgets.${index}.type`} control={form.control} render={({ field }) => (
									<Select value={field.value} onValueChange={(value) => {
										field.onChange(value);
										clearMetric();
										form.clearErrors([`widgets.${index}.metric_name`, `widgets.${index}.formula`]);
										form.setValue(`widgets.${index}.display`, "auto");
									}}>
										<SelectTrigger id="widget-type" className="w-full"><SelectValue /></SelectTrigger>
										<SelectContent>{widgetTypes.map((type) => <SelectItem key={type} value={type}>{t(`dashboards.widget.types.${type}`)}</SelectItem>)}</SelectContent>
									</Select>
								)} />
							</Field>
							<Field>
								<FieldLabel htmlFor="widget-project">{t("dashboards.widget.project")}</FieldLabel>
								<Controller name={`widgets.${index}.project_slug`} control={form.control} render={({ field }) =>
									<ProjectSelect id="widget-project" org={org} value={field.value ?? undefined} onValueChange={(slug) => { if (slug !== field.value) { field.onChange(slug ?? null); clearMetric(); } }} allowAll={!hasMetric} />
								} />
								{!hasMetric && <p className="text-xs text-muted-foreground">{t("dashboards.ui.projectHint")}</p>}
							</Field>
							{widget.type === "formula" && (
								<>
									<Field>
										<FieldLabel htmlFor="widget-formula">{t("dashboards.formula.expression")}</FieldLabel>
										<Textarea
											key={fields[index]?.id}
											id="widget-formula"
											maxLength={256}
											rows={2}
											dir="ltr"
											spellCheck={false}
											className="font-mono"
											placeholder={t("dashboards.ui.example")}
											aria-describedby="formula-help"
											aria-invalid={Boolean(widgetErrors?.formula)}
											{...form.register(`widgets.${index}.formula`)}
										/>
										<FieldError errors={[widgetErrors?.formula]} />
										{!widget.formula && <Button type="button" variant="outline" size="sm" onClick={() => {
											form.setValue(`widgets.${index}.formula`, "accepted / ingested", { shouldDirty: true });
											form.setValue(`widgets.${index}.number_format`, "percent", { shouldDirty: true });
											form.clearErrors(`widgets.${index}.formula`);
										}}>{t("dashboards.ui.useExample")}</Button>}
										<p id="formula-help" className="text-xs text-muted-foreground">{t("dashboards.formula.syntax")}</p>
										<details className="text-xs text-muted-foreground">
											<summary className="cursor-pointer font-medium">{t("dashboards.formula.variables")}</summary>
											<dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
												{formulaVariables.map((name) => <div key={name} className="contents"><dt className="font-mono text-foreground">{name}</dt><dd>{t(`dashboards.formula.inputs.${name}`)}</dd></div>)}
											</dl>
										</details>
									</Field>
									<ChoiceField id="widget-number-format" label={t("dashboards.formula.format")} options={numberFormats} value={widget.number_format} optionLabel={(value) => t(`dashboards.formula.formats.${value}`)} onChange={(value) => form.setValue(`widgets.${index}.number_format`, value, { shouldDirty: true })} />
								</>
							)}
							{hasMetric && <MetricField org={org} period={period} widget={widget} index={index} control={form.control} onIdentity={(type, unit) => {
								form.setValue(`widgets.${index}.metric_type`, type, { shouldDirty: true });
								form.setValue(`widgets.${index}.metric_unit`, unit, { shouldDirty: true });
							}} />}
							<div className="grid gap-3">
								<ChoiceField id="widget-display" label={t("dashboards.widget.display")} options={widgetDisplays(widget)} value={widgetDisplays(widget).includes(widget.display) ? widget.display : "auto"} optionLabel={(value) => t(`dashboards.widget.displays.${value}`)} onChange={(value) => form.setValue(`widgets.${index}.display`, value, { shouldDirty: true })} />
								<ChoiceField id="widget-width" label={t("dashboards.editor.width")} options={widgetWidths} value={widget.width} optionLabel={(value) => t(`dashboards.editor.widths.${value}`)} onChange={(value) => form.setValue(`widgets.${index}.width`, value, { shouldDirty: true })} />
							</div>
							<div className="flex flex-wrap gap-2">
								<Button type="button" variant="outline" size="sm" onClick={() => { insert(index + 1, { ...widget }); select(index + 1); }}><CopyIcon />{t("dashboards.editor.duplicate")}</Button>
								<ConfirmDialog
									trigger={<Button type="button" variant="ghost" size="sm" className="text-destructive" disabled={fields.length === 1}>{t("dashboards.widget.remove")}</Button>}
									title={<span className="wrap-anywhere">{t("dashboards.ui.removeWidget", { title: widget.title || t(`dashboards.widget.types.${widget.type}`) })}</span>}
									onConfirm={async () => { remove(index); select(Math.min(index, fields.length - 2)); }}
								/>
							</div>
						</section>}
					</aside>
				</div>
			</fieldset>
			<AlertDialog open={blocker.state === "blocked"} onOpenChange={(open) => { if (!open && blocker.state === "blocked") blocker.reset(); }}>
				<AlertDialogContent>
					<AlertDialogHeader>
						<AlertDialogTitle>{t("dashboards.editor.unsaved")}</AlertDialogTitle>
						<AlertDialogDescription>{t("dashboards.editor.unsavedDetail")}</AlertDialogDescription>
					</AlertDialogHeader>
					<AlertDialogFooter>
						<AlertDialogCancel>{t("dashboards.editor.keepEditing")}</AlertDialogCancel>
						<AlertDialogAction disabled={save.isPending} onClick={() => { if (blocker.state === "blocked") blocker.proceed(); }}>{t("dashboards.editor.discard")}</AlertDialogAction>
					</AlertDialogFooter>
				</AlertDialogContent>
			</AlertDialog>
		</form>
	);
}

function ChoiceField<T extends string>({ id, label, options, value, optionLabel, onChange }: {
	id: string; label: string; options: readonly T[]; value: T; optionLabel: (value: T) => string; onChange: (value: T) => void;
}) {
	return (
		<Field>
			<FieldLabel htmlFor={id}>{label}</FieldLabel>
			<Select value={value} onValueChange={(next) => {
				const option = options.find((item) => item === next);
				if (option) onChange(option);
			}}>
				<SelectTrigger id={id} className="w-full"><SelectValue /></SelectTrigger>
				<SelectContent>{options.map((item) => <SelectItem key={item} value={item}>{optionLabel(item)}</SelectItem>)}</SelectContent>
			</Select>
		</Field>
	);
}
