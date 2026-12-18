import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { ErrorAlert } from "@/components/error-alert";
import { releaseKeys } from "@/entities/release";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { unwrap } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/shared/ui/dialog";
import { Field, FieldError, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Skeleton } from "@/shared/ui/skeleton";

const path = "/api/0/organizations/{org}/releases/{version}/deploys/";
const pageSize = 5;
type Props = { org: string; version: string; project: string; environment?: string };

export function Deployments({ org, version, project, environment }: Props) {
	const { t } = useTranslation();
	const format = useFormatters();
	const client = useQueryClient();
	const [offset, setOffset] = useState(0);
	const [open, setOpen] = useState(false);
	const [invalidDates, setInvalidDates] = useState(false);
	const key = [...releaseKeys.detail(org, version), "deploys", project];
	const history = useQuery({
		queryKey: [...key, { environment, offset }],
		queryFn: ({ signal }) => unwrap(apiClient.GET(path, {
			signal,
			params: { path: { org, version }, query: { project, environment, limit: pageSize + 1, offset } },
		})),
	});
	const create = useMutation({
		mutationFn: (body: components["schemas"]["ReleaseDeployCreate"]) => unwrap(apiClient.POST(path, {
			params: { path: { org, version } }, body,
		})),
		onSuccess: () => {
			setOpen(false);
			setOffset(0);
			toast.success(t("releases.deploy.saved"));
			void client.invalidateQueries({ queryKey: key });
		},
	});
	const next = (history.data?.length ?? 0) > pageSize;
	return (
		<Card>
			<CardHeader>
				<div className="flex flex-wrap items-center justify-between gap-2">
					<CardTitle>{t("releases.deploy.title")}</CardTitle>
					<Dialog open={open} onOpenChange={(value) => {
						if (create.isPending) return;
						create.reset();
						setInvalidDates(false);
						setOpen(value);
					}}>
						<DialogTrigger asChild><Button variant="outline">{t("releases.deploy.add")}</Button></DialogTrigger>
						<DialogContent className="max-h-[90dvh] overflow-y-auto">
							<DialogHeader>
								<DialogTitle>{t("releases.deploy.add")}</DialogTitle>
								<DialogDescription className="wrap-anywhere">{t("releases.deploy.description", { project, version })}</DialogDescription>
							</DialogHeader>
							<form className="space-y-4" onSubmit={(event) => {
								event.preventDefault();
								if (create.isPending) return;
								const data = new FormData(event.currentTarget);
								const text = (key: string) => String(data.get(key) ?? "").trim();
								const started = text("started") ? new Date(text("started")) : undefined;
								const finished = text("finished") ? new Date(text("finished")) : undefined;
								if (started && started > (finished ?? new Date())) {
									setInvalidDates(true);
									return;
								}
								setInvalidDates(false);
								create.mutate({
									environment: text("environment"), projects: [project],
									name: text("name") || undefined, url: text("url") || undefined,
									dateStarted: started?.toISOString(), dateFinished: finished?.toISOString(),
								});
							}}>
								<Field>
									<FieldLabel htmlFor="deploy-environment">{t("releases.health.environment")} *</FieldLabel>
									<Input id="deploy-environment" name="environment" defaultValue={environment} required pattern=".*\S.*" maxLength={64} />
								</Field>
								<Field>
									<FieldLabel htmlFor="deploy-name">{t("releases.deploy.name")}</FieldLabel>
									<Input id="deploy-name" name="name" maxLength={64} />
								</Field>
								<Field>
									<FieldLabel htmlFor="deploy-url">{t("releases.deploy.url")}</FieldLabel>
									<Input id="deploy-url" name="url" type="url" pattern="https?://.+" maxLength={2083} />
								</Field>
								{["started", "finished"].map((name) => (
									<Field key={name}>
										<FieldLabel htmlFor={`deploy-${name}`}>{t(`releases.deploy.${name}`)}</FieldLabel>
										<Input id={`deploy-${name}`} name={name} type="datetime-local" max="9999-12-31T23:59" aria-invalid={invalidDates} onChange={() => setInvalidDates(false)} />
									</Field>
								))}
								{invalidDates && <FieldError>{t("releases.deploy.invalid")}</FieldError>}
								<ErrorAlert error={create.error} />
								<DialogFooter>
									<Button type="button" variant="outline" disabled={create.isPending} onClick={() => setOpen(false)}>{t("common.cancel")}</Button>
									<Button type="submit" disabled={create.isPending}>{t("common.save")}</Button>
								</DialogFooter>
							</form>
						</DialogContent>
					</Dialog>
				</div>
				<CardDescription className="wrap-anywhere">{t("releases.deploy.history", { project, environment: environment ?? t("releases.health.all") })}</CardDescription>
			</CardHeader>
			<CardContent className="space-y-3 text-sm">
				{history.isPending && <Skeleton className="h-16" />}
				<ErrorAlert error={history.error} />
				{history.error && <Button variant="outline" onClick={() => void history.refetch()}>{t("common.retry")}</Button>}
				{history.data?.length === 0 && <p className="text-muted-foreground">{t("releases.deploy.empty")}</p>}
				<ul className="divide-y">
					{history.data?.slice(0, pageSize).map((deploy) => (
						<li key={deploy.id} className="flex flex-wrap items-center gap-2 py-3 wrap-anywhere">
							<Badge variant="secondary" className="max-w-full whitespace-normal">{deploy.environment}</Badge>
							{deploy.url && /^https?:\/\//i.test(deploy.url)
								? <a href={deploy.url} className="underline underline-offset-4" target="_blank" rel="noopener noreferrer">{deploy.name || deploy.url}</a>
								: deploy.name}
							<span className="text-xs text-muted-foreground tabular-nums sm:ml-auto">
								{deploy.dateStarted && `${format.dateTime(deploy.dateStarted)} – `}{format.dateTime(deploy.dateFinished)}
							</span>
						</li>
					))}
				</ul>
				{(offset > 0 || next) && (
					<div className="flex justify-end gap-2">
						<Button size="sm" variant="outline" disabled={!offset} onClick={() => setOffset(offset - pageSize)}>{t("common.previous")}</Button>
						<Button size="sm" variant="outline" disabled={!next} onClick={() => setOffset(offset + pageSize)}>{t("common.next")}</Button>
					</div>
				)}
			</CardContent>
		</Card>
	);
}
