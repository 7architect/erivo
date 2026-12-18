import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from "@/shared/ui/card";
import { Skeleton } from "@/shared/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/shared/ui/table";
import { execute, type Query, type Scope } from "./api";
import { Details } from "./details";
import { dateField, drilldown, validation } from "./query";
import { ResultChart } from "./result-chart";

export function QueryResults({ scope, query, onDrill }: { scope: Scope; query: Query; onDrill: (next: Query) => void }) {
	const { t } = useTranslation();
	const format = useFormatters();
	const [request, setRequest] = useState(query);
	const [problem, setProblem] = useState<string>();
	const [id, setId] = useState<string>();
	const { data, error, isFetching, refetch } = useQuery({
		queryKey: ["discover", scope, "result", request],
		queryFn: ({ signal }) => unwrap(apiClient.POST(execute, { params: { path: scope }, body: request, signal })),
		refetchOnMount: "always", refetchOnWindowFocus: false, retry: false,
	});
	if (isFetching) return <Skeleton className="h-72" aria-label={t("discover.results")} />;
	if (error || !data) return <div className="space-y-2">
		<ErrorAlert error={error} />
		<Button variant="outline" onClick={() => void refetch()}>{t("discover.retry")}</Button>
	</div>;

	const { current, comparison, columns } = data;
	const summary = !!query.aggregates?.length;
	const populated = current.rows.length > 0 || !!comparison?.rows.length;
	const { offset = 0, limit = 50 } = request;
	const more = current.has_more || comparison?.has_more;
	function move(next: number) {
		// Freeze relative dates for all pages of this result.
		setProblem(undefined);
		setRequest({ ...request, time: { start: current.start, end: current.end }, offset: next });
	}
	return <Card>
		<CardHeader><CardTitle>{t("discover.results")}</CardTitle></CardHeader>
		<CardContent className="min-w-0 space-y-5">
			{summary && populated && <ResultChart results={data} groups={query.group_by ?? []} />}
			{problem && <p role="alert" className="text-destructive">{t(problem)}</p>}
			{(["current", "comparison"] as const).map((series) => {
				const page = data[series];
				if (!page) return null;
				return <section key={series} className="space-y-2">
					<div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
						<h3 className="font-medium">{t(`discover.${series}`)}</h3>
						<span className="text-xs text-muted-foreground">{format.dateTime(page.start)} – {format.dateTime(page.end)}</span>
					</div>
					{!page.rows.length ? <EmptyState title={t("discover.empty")} description={t(offset ? "discover.pageEmpty" : "discover.hint")} /> :
						<div className="min-w-0 overflow-hidden rounded-lg border">
							<Table>
								<TableHeader className="bg-muted/50"><TableRow>
									<TableHead className="w-1"><span className="sr-only">{t("discover.details")}</span></TableHead>
									{columns.map((column) => <TableHead key={column} className="font-mono text-xs">{column}</TableHead>)}
								</TableRow></TableHeader>
								<TableBody>{page.rows.map((row, index) => <TableRow key={row.id ?? index}>
									<TableCell><Button variant="secondary" size="xs" onClick={() => {
										if (row.id) return setId(row.id);
										const next = drilldown(query, page, row);
										const issue = validation(next);
										if (issue) setProblem(issue);
										else onDrill(next);
									}}>{t(summary ? "discover.drill" : "discover.details")}</Button></TableCell>
									{columns.map((column) => {
										const value = row.values[column];
										const text = dateField(column) && typeof value === "string" ? format.dateTime(value) : String(value ?? "—");
										return <TableCell key={column} className="max-w-80 truncate tabular-nums" title={String(value ?? "—")}>{text}</TableCell>;
									})}
								</TableRow>)}</TableBody>
							</Table>
						</div>}
				</section>;
			})}
		</CardContent>
		{(offset > 0 || more) && <CardFooter className="flex-wrap justify-between gap-2">
			<span className="text-xs text-muted-foreground">{t("discover.page", { number: Math.floor(offset / limit) + 1 })}</span>
			<div className="flex gap-2">
				<Button variant="outline" size="sm" disabled={!offset} onClick={() => move(Math.max(0, offset - limit))}>{t("discover.prev")}</Button>
				<Button variant="outline" size="sm" disabled={!more || offset + limit > 1000} onClick={() => move(offset + limit)}>{t("discover.next")}</Button>
			</div>
		</CardFooter>}
		{id && <Details scope={scope} id={id} dataset={query.dataset} onClose={() => setId(undefined)} />}
	</Card>;
}
