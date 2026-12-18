import { LockIcon } from "@solar-icons/react/linear/lock";
import { LockUnlockedIcon } from "@solar-icons/react/linear/lock-unlocked";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ErrorAlert } from "@/components/error-alert";
import { SearchField } from "@/components/search-field";
import { projectsQuery, type Project } from "@/entities/project";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { unwrap } from "@/shared/api/unwrap";
import {
	AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
	AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/shared/ui/alert-dialog";
import { Button } from "@/shared/ui/button";
import { Checkbox } from "@/shared/ui/checkbox";
import { Skeleton } from "@/shared/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/shared/ui/table";

type AccessProps = {
	org: string;
	teams: components["schemas"]["TeamOut"][];
	canManage: boolean;
};

const pageSize = 10;

export function ProjectAccess({ org, teams, canManage }: AccessProps) {
	const { t } = useTranslation();
	const projects = useQuery(projectsQuery(org));
	const [search, setSearch] = useState("");
	const [page, setPage] = useState(0);
	const term = search.trim().toLocaleLowerCase();
	const filtered = projects.data?.filter(({ name, slug }) => `${name} ${slug}`.toLocaleLowerCase().includes(term)) ?? [];
	const pages = Math.ceil(filtered.length / pageSize);
	const currentPage = Math.min(page, Math.max(0, pages - 1));
	const start = currentPage * pageSize;

	if (projects.error) return (
		<div className="space-y-2">
			<ErrorAlert error={projects.error} />
			<Button variant="outline" onClick={() => void projects.refetch()}>{t("common.retry")}</Button>
		</div>
	);
	if (projects.isPending) return <Skeleton className="h-48" />;
	if (!projects.data.length) return <p className="text-sm text-muted-foreground">{t("teams.noProjects")}</p>;

	return (
		<section className="space-y-3">
			<p className="max-w-3xl text-sm text-muted-foreground">{t(teams.length ? "teams.accessHelp" : "teams.emptyHelp")}</p>
			<SearchField className="max-w-sm" label={t("teams.findProject")} value={search}
				onChange={(value) => { setSearch(value); setPage(0); }} />
			<Table aria-label={t("teams.access")} containerClassName="rounded-xl border bg-card">
				<TableHeader>
					<TableRow>
						<TableHead scope="col" className="sticky left-0 z-10 bg-card px-4">{t("teams.project")}</TableHead>
						{teams.map(({ id, slug, name }) => (
							<TableHead scope="col" key={id} className="min-w-28 py-3 text-center">
								<div className="mx-auto max-w-36 whitespace-normal wrap-anywhere">{name}</div>
								<div className="mx-auto max-w-36 text-xs font-normal whitespace-normal text-muted-foreground wrap-anywhere">#{slug}</div>
							</TableHead>
						))}
					</TableRow>
				</TableHeader>
				<TableBody>
					{filtered.slice(start, start + pageSize).map((project) => (
						<ProjectRow key={project.id} org={org} teams={teams} canManage={canManage} project={project} />
					))}
					{!filtered.length && (
						<TableRow><TableCell className="p-6 text-center text-muted-foreground" colSpan={teams.length + 1}>{t("common.noResults")}</TableCell></TableRow>
					)}
				</TableBody>
			</Table>
			{pages > 1 && (
				<div className="flex items-center justify-end gap-2 text-sm">
					<Button variant="outline" size="sm" disabled={!start} onClick={() => setPage(currentPage - 1)}>{t("common.previous")}</Button>
					<span className="tabular-nums">{currentPage + 1} / {pages}</span>
					<Button variant="outline" size="sm" disabled={start + pageSize >= filtered.length} onClick={() => setPage(currentPage + 1)}>{t("common.next")}</Button>
				</div>
			)}
		</section>
	);
}

type Change = { action: "open" | "close" } | { action: "attach" | "detach"; team: string };

function ProjectRow({ org, teams, canManage, project }: AccessProps & { project: Project }) {
	const { t } = useTranslation();
	const client = useQueryClient();
	const [change, setChange] = useState<Change>();
	const path = { org, project: project.slug };
	const queryKey = ["teams", org, "project", project.id, project.slug];
	const access = useQuery({
		queryKey,
		queryFn: () => unwrap(apiClient.GET("/api/0/projects/{org}/{project}/teams/", { params: { path } })),
	});
	const update = useMutation({
		mutationFn: async (target: Change) => {
			if (target.action === "attach") {
				await unwrap(apiClient.PUT("/api/0/projects/{org}/{project}/teams/{team}/", {
					params: { path: { ...path, team: target.team } },
				}));
			} else if (target.action === "detach") {
				await unwrap(apiClient.DELETE("/api/0/projects/{org}/{project}/teams/{team}/", {
					params: { path: { ...path, team: target.team } },
				}));
			} else {
				await unwrap(apiClient.PUT("/api/0/projects/{org}/{project}/privacy/", {
					params: { path }, body: { is_private: target.action === "close" },
				}));
			}
		},
		onSuccess: async () => {
			await client.invalidateQueries({ queryKey });
			setChange(undefined);
		},
	});
	const state = access.data;
	const linked = new Set(state?.teams.map(({ id }) => id));
	const isPrivate = state?.is_private;
	const labels = { project: project.slug, team: change && "team" in change ? change.team : undefined };
	const projectLabel = <div className="font-medium whitespace-normal wrap-anywhere">{project.slug}</div>;

	if (access.error || !state) return (
		<TableRow>
			<TableCell colSpan={teams.length + 1} className="p-4">
				<div className="sticky left-4 max-w-56 space-y-2 whitespace-normal">
					{projectLabel}
					{access.error ? (
						<>
							<ErrorAlert error={access.error} />
							<Button size="sm" variant="outline" onClick={() => void access.refetch()}>{t("common.retry")}</Button>
						</>
					) : <Skeleton className="h-6" />}
				</div>
			</TableCell>
		</TableRow>
	);

	return (
		<TableRow>
			<TableCell className="sticky left-0 z-10 w-44 bg-card px-4 py-3 sm:w-56">
				<div className="w-36 space-y-1.5 sm:w-48">
					{projectLabel}
					<Button size="sm" className="max-w-full px-1.5 disabled:opacity-100" variant={isPrivate ? "secondary" : "outline"} disabled={!canManage}
						title={canManage ? (isPrivate ? t("teams.openAction") : t("teams.closeAction")) : undefined}
						onClick={() => setChange({ action: isPrivate ? "open" : "close" })}>
						{isPrivate ? <LockIcon aria-hidden="true" /> : <LockUnlockedIcon aria-hidden="true" />}
						{isPrivate ? t("teams.private") : t("teams.open")}
					</Button>
					{isPrivate && !linked.size && <p className="text-xs whitespace-normal text-muted-foreground">{t("teams.admins")}</p>}
				</div>
				{change && (
					<AlertDialog open onOpenChange={(open) => {
						if (!open && !update.isPending) { update.reset(); setChange(undefined); }
					}}>
						<AlertDialogContent className="wrap-anywhere">
							<AlertDialogHeader>
								<AlertDialogTitle>{t(`teams.${change.action}Title`, labels)}</AlertDialogTitle>
								<AlertDialogDescription>
									{change.action === "open" && t("teams.openHelp")}
									{change.action === "close" && (linked.size ? t("teams.closeHelp") : t("teams.noTeams"))}
									{change.action === "attach" && (isPrivate ? t("teams.attachPrivate") : t("teams.attachHelp"))}
									{change.action === "detach" && (!isPrivate ? t("teams.detachOpen") : linked.size === 1 ? t("teams.noTeams") : t("teams.detachHelp"))}
								</AlertDialogDescription>
							</AlertDialogHeader>
							<ErrorAlert error={update.error} />
							<AlertDialogFooter>
								<AlertDialogCancel disabled={update.isPending}>{t("common.cancel")}</AlertDialogCancel>
								<AlertDialogAction disabled={update.isPending} onClick={(event) => { event.preventDefault(); update.mutate(change); }}>
									{change.action === "open" && t("teams.openAction")}
									{change.action === "close" && t("teams.closeAction")}
									{change.action === "attach" && t("teams.attach")}
									{change.action === "detach" && t("teams.detach")}
								</AlertDialogAction>
							</AlertDialogFooter>
						</AlertDialogContent>
					</AlertDialog>
				)}
			</TableCell>
			{teams.map(({ id, slug }) => (
				<TableCell key={id} className="text-center">
					<Checkbox
						className="mx-auto size-5 disabled:opacity-75"
						aria-label={`${project.slug} · #${slug}`}
						checked={linked.has(id)}
						disabled={!canManage}
						onCheckedChange={(checked) => setChange({ action: checked ? "attach" : "detach", team: slug })}
					/>
				</TableCell>
			))}
		</TableRow>
	);
}
