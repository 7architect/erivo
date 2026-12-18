import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ErrorAlert } from "@/components/error-alert";
import { releaseKeys, releasesQuery, type Release } from "@/entities/release";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Field, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import { Skeleton } from "@/shared/ui/skeleton";
import { Deployments } from "./deployments";
import { HealthReport } from "./health-report";
import { RecordFix } from "./record-fix";

const periods = ["24h", "7d", "30d", "90d"];

export function ReleaseHealth({ org, release }: { org: string; release: Release }) {
	const { t } = useTranslation();
	const { params, apply } = useUrlFilters();
	const requested = params.get("project");
	const project = requested ? release.projects.find((item) => item.slug === requested) : release.projects[0];
	const { version } = release;
	const releases = useQuery({ ...releasesQuery(org), enabled: Boolean(project) });
	const comparisons = releases.data?.filter((item) => item.version !== version && item.projects.some((p) => p.id === project?.id)) ?? [];
	const period = periods.find((value) => value === params.get("period")) ?? "7d";
	const environment = params.get("environment") || undefined;
	const platform = params.get("platform") || undefined;
	const baseline = params.get("compare");
	const compare = baseline && baseline !== version ? baseline : undefined;
	const dimension = params.get("groupBy");
	const groupBy = dimension === "environment" || dimension === "platform" ? dimension : undefined;
	const minCrashFreeSessions = params.get("minCrashFreeSessions") || undefined;
	const minCrashFreeUsers = params.get("minCrashFreeUsers") || undefined;
	const filters = { environment, platform, compare, groupBy, minCrashFreeSessions, minCrashFreeUsers };
	const report = useQuery({
		queryKey: [...releaseKeys.detail(org, version), "health", project?.slug, period, filters],
		enabled: Boolean(project),
		queryFn: ({ signal }) => {
			const end = Date.now();
			const days = period === "24h" ? 1 : Number.parseInt(period, 10);
			return unwrap(apiClient.GET("/api/0/organizations/{org}/releases/{version}/health/", {
				signal,
				params: {
					path: { org, version },
					query: {
						project: project?.slug ?? "",
						environment, platform, compare, groupBy,
						minCrashFreeSessions: minCrashFreeSessions ? Number(minCrashFreeSessions) : undefined,
						minCrashFreeUsers: minCrashFreeUsers ? Number(minCrashFreeUsers) : undefined,
						interval: days === 1 ? "hour" : "day",
						start: new Date(end - days * 86_400_000).toISOString(),
						end: new Date(end).toISOString(),
					},
				},
			}));
		},
	});

	return (
		<>
			<Card>
				<CardHeader>
					<div className="flex flex-wrap items-center justify-between gap-2">
						<CardTitle>{t("releases.health.title")}</CardTitle>
						{release.projects.length > 0 && (
							<NativeSelect className="max-w-full" aria-label={t("releases.health.project")}
								value={project?.slug ?? ""} onChange={(event) => apply({ project: event.target.value, compare: undefined })}>
								{!project && <NativeSelectOption value="" disabled>{t("releases.health.choose")}</NativeSelectOption>}
								{release.projects.map(({ slug, name }) => (
									<NativeSelectOption key={slug} value={slug}>{name === slug ? name : `${name} (${slug})`}</NativeSelectOption>
								))}
							</NativeSelect>
						)}
					</div>
				</CardHeader>
				{!project ? <CardContent>{t("releases.health.noProject")}</CardContent> : (
					<CardContent className="space-y-5">
						<form key={params.toString()} className="grid grid-cols-2 items-end gap-3 lg:grid-cols-4" onSubmit={(event) => {
							event.preventDefault();
							const form = new FormData(event.currentTarget);
							const values = Object.fromEntries([...form].map(([key, value]) => [key, (key === "compare" ? String(value) : String(value).trim()) || undefined]));
							apply(values);
						}}>
							<Field className="min-w-0">
								<FieldLabel htmlFor="period">{t("common.period")}</FieldLabel>
								<NativeSelect id="period" name="period" defaultValue={period} className="w-full">
									{periods.map((key) => <NativeSelectOption key={key} value={key}>{t(key === "90d" ? "releases.health.90d" : `periods.${key}`)}</NativeSelectOption>)}
								</NativeSelect>
							</Field>
							<Field className="min-w-0">
								<FieldLabel htmlFor="compare">{t("releases.health.compare")}</FieldLabel>
								<NativeSelect id="compare" name="compare" defaultValue={compare ?? ""} className="w-full">
									<NativeSelectOption value="">{t("releases.health.none")}</NativeSelectOption>
									{compare && !comparisons.some((item) => item.version === compare) && <NativeSelectOption value={compare}>{compare}</NativeSelectOption>}
									{comparisons.map((item) => <NativeSelectOption key={item.version} value={item.version}>{item.version}</NativeSelectOption>)}
								</NativeSelect>
							</Field>
							{(["environment", "platform"] as const).map((name) => (
								<Field key={name} className="min-w-0">
									<FieldLabel htmlFor={name}>{t(`releases.health.${name}`)}</FieldLabel>
									<Input id={name} name={name} defaultValue={filters[name]} placeholder={t("releases.health.all")} maxLength={512} />
								</Field>
							))}
							<fieldset className="col-span-2 grid min-w-0 grid-cols-2 items-end gap-3">
								<legend className="mb-1 text-xs text-muted-foreground">{t("releases.health.targets")}</legend>
								{(["minCrashFreeSessions", "minCrashFreeUsers"] as const).map((name) => (
									<Field key={name} className="min-w-0">
										<FieldLabel htmlFor={name}>{t(name === "minCrashFreeSessions" ? "releases.health.sessions" : "releases.health.users")}</FieldLabel>
										<Input id={name} name={name} defaultValue={filters[name]} type="number" min="0" max="100" step="any" placeholder="—" />
									</Field>
								))}
							</fieldset>
							<Field className="col-span-2 min-w-0 lg:col-span-1">
								<FieldLabel htmlFor="groupBy">{t("releases.health.groupBy")}</FieldLabel>
								<NativeSelect className="w-full" id="groupBy" name="groupBy" defaultValue={groupBy ?? ""}>
									<NativeSelectOption value="">{t("releases.health.ungrouped")}</NativeSelectOption>
									<NativeSelectOption value="environment">{t("releases.health.environment")}</NativeSelectOption>
									<NativeSelectOption value="platform">{t("releases.health.platform")}</NativeSelectOption>
								</NativeSelect>
							</Field>
							<div className="col-span-2 flex flex-wrap justify-end gap-2 lg:col-span-1">
								<Button type="button" variant="ghost" onClick={(event) => {
									event.currentTarget.form?.reset();
									apply({ period: undefined, groupBy: undefined, compare: undefined, environment: undefined, platform: undefined, minCrashFreeSessions: undefined, minCrashFreeUsers: undefined });
								}}>{t("common.resetFilters")}</Button>
								<Button type="submit">{t("releases.health.apply")}</Button>
							</div>
						</form>
						<ErrorAlert error={releases.error} title={t("releases.health.compare")} />
						<ErrorAlert error={report.error} />
						{report.isPending && <Skeleton className="h-60" />}
						{report.data && <HealthReport org={org} report={report.data} />}
						<div className="flex flex-wrap justify-between gap-2">
							<Button variant="outline" disabled={report.isFetching} onClick={() => {
								void report.refetch();
								if (releases.error) void releases.refetch();
							}}>{t(report.error ? "common.retry" : "common.refresh")}</Button>
							<RecordFix key={project.id} org={org} version={version} project={project.slug} />
						</div>
					</CardContent>
				)}
			</Card>
			{project && <Deployments key={JSON.stringify([project.id, environment])} org={org} version={version} project={project.slug} environment={environment} />}
		</>
	);
}
