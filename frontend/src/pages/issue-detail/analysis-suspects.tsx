import { CodeIcon } from "@solar-icons/react/linear/code";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { AnalysisPanel, EventLink } from "./analysis-panel";

export function AnalysisSuspects({ issueId }: { issueId: number }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const query = useQuery({
		queryKey: ["issues", issueId, "suspects"],
		queryFn: ({ signal }) => unwrap(apiClient.GET("/api/0/issues/{issue_id}/suspects/", {
			params: { path: { issue_id: issueId } }, signal,
		})),
	});
	const data = query.data;
	return (
		<AnalysisPanel title={t("analysis.suspects")} icon={<CodeIcon />} query={query}>
			{data && <>
				{(data.basis || data.event_id) && (
					<div className="flex flex-wrap justify-between gap-2 text-xs text-muted-foreground">
						{data.basis && <span>{t(`analysis.basis.${data.basis}`, { release: data.release })}</span>}
						{data.event_id && <EventLink id={data.event_id} />}
					</div>
				)}
				{!data.candidates?.length && <p className="text-muted-foreground">{t(`analysis.commit.${data.status}`)}</p>}
				{data.partial && <p className="text-muted-foreground">{t("analysis.partial")}</p>}
				{(data.status === "unavailable" || data.partial) && (
					<Button size="sm" variant="outline" disabled={query.isFetching} onClick={() => query.refetch()}>{t("common.retry")}</Button>
				)}
				<ol className="divide-y">
					{data.candidates?.map(commit => (
						<li key={commit.sha} className="space-y-2 py-3 first:pt-0 last:pb-0">
							<a className="font-medium hover:underline" href={commit.url} target="_blank" rel="noreferrer">
								<code className="mr-2 text-xs underline underline-offset-2">{commit.sha.slice(0, 8)}</code>
								{commit.message}
							</a>
							<div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
								{commit.author ?? commit.author_login}
								{commit.date && <time dateTime={commit.date}>{format.dateTime(commit.date)}</time>}
								{commit.change_request && <a className="underline underline-offset-2" href={commit.change_request.url} target="_blank" rel="noreferrer">
									#{commit.change_request.number} {commit.change_request.title}
								</a>}
							</div>
							{commit.evidence.map(item => (
								<div key={item.path} className="flex flex-wrap items-baseline gap-2">
									<Badge variant="secondary">{t(`analysis.match.${item.match}`)}</Badge>
									<code className="text-xs">{item.path}</code>
								</div>
							))}
						</li>
					))}
				</ol>
			</>}
		</AnalysisPanel>
	);
}
