import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { checkInsQuery, monitorChecksQuery } from "@/entities/monitor";
import { projectsQuery } from "@/entities/project";
import { CheckInTable } from "@/blocks/check-in-table";
import { ProjectSelect } from "@/blocks/project-select";
import { OptionPicker } from "@/components/option-picker";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/shared/ui/button";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";

export function CheckInsPage() {
	const { org = "" } = useParams();
	const { t } = useTranslation();
	const { params, apply } = useUrlFilters();
	const project = params.get("project") ?? undefined;
	const slug = params.get("monitor") ?? undefined;
	const all = useQuery(checkInsQuery(org, project));
	const history = useQuery({ ...monitorChecksQuery(org, slug ?? "", project), enabled: Boolean(slug) });
	const { data: projects = [] } = useQuery(projectsQuery(org));
	const lookup = new Map(projects.map((item) => [item.id, item]));
	const items = [...new Set(all.data?.map((item) => item.monitorSlug))].map((value) => ({ value, label: value }));
	const results = slug ? history : all;

	return (
		<div className="space-y-5">
			<PageHeader title={t("monitors.title")} description={t("monitors.description")} />
			<div className="flex flex-wrap items-center gap-2">
				<ProjectSelect org={org} allowAll value={project} onValueChange={(project) => apply({ project, monitor: null })} />
				<OptionPicker label={t("monitors.search")} placeholder={t("monitors.all")} items={items} values={slug ? [slug] : []} onChange={([monitor]) => apply({ monitor })} />
				{project && <Button asChild variant="outline"><Link to={`/o/${org}/p/${encodeURIComponent(project)}/cron`}>{t("watch.manage")}</Link></Button>}
			</div>
			{!project && <p className="text-sm text-muted-foreground">{t("watch.choose")}</p>}
			<h2 className="text-sm font-medium wrap-anywhere">{slug ? `${t("monitors.history")} · ${slug}` : t("monitors.latest")}</h2>
			<CheckInTable data={results.data ?? []} pending={results.isPending} error={results.error} onRetry={() => void results.refetch()} projectName={(id) => lookup.get(id)?.name} onMonitor={(row) => apply({ monitor: row.monitorSlug, project: lookup.get(row.project_id)?.slug })} />
		</div>
	);
}
