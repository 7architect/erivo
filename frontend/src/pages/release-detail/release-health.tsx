import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ErrorAlert } from "@/components/error-alert";
import { StatCard } from "@/components/stat-card";
import { releaseQuery, type Release } from "@/entities/release";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import { Skeleton } from "@/shared/ui/skeleton";

export function ReleaseHealth({ org, release }: { org: string; release: Release }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const { params, apply } = useUrlFilters();
	const requested = params.get("project");
	const project = requested ? release.projects.find((item) => item.slug === requested) : release.projects[0];
	const { data, isLoading, error } = useQuery({
		...releaseQuery(org, release.version, project?.slug),
		enabled: Boolean(project),
	});
	const health = data?.health;
	const rate = (percent: number | null) => percent === null ? "—" : format.percent(percent / 100);

	return (
		<Card>
			<CardHeader>
				<div className="flex flex-wrap items-center justify-between gap-2">
					<CardTitle>{t("releases.health.title")}</CardTitle>
					{release.projects.length > 0 && (
						<NativeSelect className="max-w-full" aria-label={t("releases.health.project")}
							value={project?.slug ?? ""} onChange={(event) => apply({ project: event.target.value })}>
							{!project && <NativeSelectOption value="" disabled>{t("releases.health.choose")}</NativeSelectOption>}
							{release.projects.map(({ slug, name }) => (
								<NativeSelectOption key={slug} value={slug}>{name === slug ? name : `${name} (${slug})`}</NativeSelectOption>
							))}
						</NativeSelect>
					)}
				</div>
				<CardDescription>{t("releases.health.scope")}</CardDescription>
			</CardHeader>
			<CardContent aria-live="polite" className="space-y-4">
				<ErrorAlert error={error} />
				{isLoading && <Skeleton className="h-24 w-full" />}
				{!project && <p>{t("releases.health.noProject")}</p>}
				{project && !isLoading && !error && !health?.sessions && !health?.aggregateSessions && (
					<p>{t("releases.health.empty")}</p>
				)}
				{health && health.sessions > 0 && (
					<section className="space-y-2">
						<h3 className="text-sm font-medium">{t("releases.health.individual")}</h3>
						<div className="grid gap-3 lg:grid-cols-3">
							<StatCard label={t("releases.health.sessions")} value={rate(health.crashFreeSessions)}
								hint={t("releases.health.sessionCount", { total: format.number(health.sessions) })} />
							<StatCard label={t("releases.health.users")} value={rate(health.crashFreeUsers)}
								hint={health.users ? t("releases.health.userCount", { total: format.number(health.users) }) : t("releases.health.noUsers")} />
							<StatCard label={t("releases.health.errors")} value={format.number(health.errors)} hint={t("releases.health.errorSource")} />
						</div>
					</section>
				)}
				{health && health.aggregateSessions > 0 && (
					<section className="space-y-1 text-sm">
						<h3 className="font-medium">{t("releases.health.aggregates")}</h3>
						<p className="tabular-nums">{t("releases.health.aggregateCounts", {
							total: format.number(health.aggregateSessions),
							crashed: format.number(health.aggregateCrashed),
						})}</p>
					</section>
				)}
			</CardContent>
		</Card>
	);
}
