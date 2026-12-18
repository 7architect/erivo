import { UsersGroupRoundedIcon } from "@solar-icons/react/linear/users-group-rounded";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { OptionPicker } from "@/components/option-picker";
import { PageHeader } from "@/components/page-header";
import { organizationQuery } from "@/entities/organization";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { ApiError, unwrap } from "@/shared/api/unwrap";
import { Button } from "@/shared/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/shared/ui/dialog";
import { Field, FieldError, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Skeleton } from "@/shared/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import { ProjectAccess } from "./project-access";
import { TeamMembers } from "./team-members";

type Team = components["schemas"]["TeamOut"];

export function TeamsPage() {
	const { org = "" } = useParams();
	return <OrganizationTeams key={org} org={org} />;
}

function OrganizationTeams({ org }: { org: string }) {
	const { t } = useTranslation();
	const client = useQueryClient();
	const [tab, setTab] = useState("members");
	const [selected, setSelected] = useState<number>();
	const organization = useQuery(organizationQuery(org));
	const canManage = organization.data?.role === "owner" || organization.data?.role === "manager";
	const teams = useQuery({
		queryKey: ["teams", org],
		queryFn: () => unwrap(apiClient.GET("/api/0/organizations/{org}/teams/", { params: { path: { org } } })),
	});
	const team = teams.data?.find((item) => item.id === selected) ?? teams.data?.[0];
	const refresh = () => client.invalidateQueries({ queryKey: ["teams", org] });
	const remove = useMutation({
		mutationFn: (slug: string) => unwrap(apiClient.DELETE("/api/0/teams/{org}/{team}/", {
			params: { path: { org, team: slug } },
		})),
		onSuccess: refresh,
	});
	async function onSaved(saved: Team) {
		await refresh();
		setSelected(saved.id);
		setTab("members");
	}

	return (
		<div className="min-w-0 space-y-5">
			<PageHeader
				className="flex-col sm:flex-row"
				title={t("teams.title")}
				description={t("teams.description")}
				actions={
					<>
						<Button asChild variant="outline"><Link to={`/o/${org}/members`}>{t("members.title")}</Link></Button>
						{canManage && <TeamForm org={org} onSaved={onSaved} />}
					</>
				}
			/>
			{organization.error || teams.error ? (
				<div className="space-y-2">
					<ErrorAlert error={organization.error ?? teams.error} />
					<Button variant="outline" onClick={() => { void organization.refetch(); void teams.refetch(); }}>{t("common.retry")}</Button>
				</div>
			) : organization.isPending || teams.isPending ? (
				<Skeleton className="h-48" />
			) : (
				<Tabs value={tab} onValueChange={setTab} className="gap-4">
					{!canManage && <p className="text-sm text-muted-foreground">{t("teams.readonly")}</p>}
					<TabsList>
						<TabsTrigger value="members">{t("teams.roster")}</TabsTrigger>
						<TabsTrigger value="access">{t("teams.access")}</TabsTrigger>
					</TabsList>
					<TabsContent value="members" className="min-w-0">
						{team ? (
							<section className="divide-y rounded-xl border bg-card">
								<div className="grid grid-cols-1 items-center justify-between gap-3 p-4 sm:grid-cols-[minmax(0,22rem)_auto]">
									<OptionPicker
										label={t("teams.pickTeam")}
										placeholder={t("teams.pickTeam")}
										items={teams.data.map(({ id, slug, name }) => ({ value: String(id), label: `${name} · #${slug}` }))}
										values={[String(team.id)]}
										onChange={([id]) => setSelected(Number(id))}
										allowClear={false}
									/>
									{canManage && (
										<div key={team.id} className="flex gap-2">
											<TeamForm org={org} team={team} onSaved={onSaved} />
											<ConfirmDialog
												trigger={<Button variant="ghost" className="text-destructive">{t("common.delete")}</Button>}
												title={<span className="wrap-anywhere">{t("teams.deleteTitle", { team: team.slug })}</span>}
												description={t("teams.deleteHelp")}
												pending={remove.isPending}
												onConfirm={() => remove.mutateAsync(team.slug)}
											/>
										</div>
									)}
								</div>
								<TeamMembers key={team.id} org={org} team={team} canManage={canManage} />
							</section>
						) : (
							<EmptyState
								icon={<UsersGroupRoundedIcon />}
								title={t("teams.empty")}
								description={t("teams.emptyHelp")}
							/>
						)}
					</TabsContent>
					<TabsContent value="access" className="min-w-0">
						<ProjectAccess org={org} teams={teams.data} canManage={canManage} />
					</TabsContent>
				</Tabs>
			)}
		</div>
	);
}

function TeamForm({ org, team, onSaved }: { org: string; team?: Team; onSaved: (team: Team) => Promise<void> }) {
	const { t } = useTranslation();
	const [open, setOpen] = useState(false);
	const [name, setName] = useState("");
	const [slug, setSlug] = useState("");
	const validSlug = /^[a-z0-9][a-z0-9-]{0,62}$/.test(slug);
	const save = useMutation({
		mutationFn: () => {
			const body = { name: name.trim(), slug };
			return team
				? unwrap(apiClient.PUT("/api/0/teams/{org}/{team}/", { params: { path: { org, team: team.slug } }, body }))
				: unwrap(apiClient.POST("/api/0/organizations/{org}/teams/", { params: { path: { org } }, body }));
		},
		onSuccess: async (saved) => {
			await onSaved(saved);
			setOpen(false);
		},
	});
	const conflict = save.error instanceof ApiError && save.error.status === 409;
	return (
		<Dialog open={open} onOpenChange={(next) => {
			if (save.isPending) return;
			setName(team?.name ?? "");
			setSlug(team?.slug ?? "");
			save.reset();
			setOpen(next);
		}}>
			<DialogTrigger asChild>
				<Button variant={team ? "outline" : "default"}>{team ? t("common.edit") : t("teams.create")}</Button>
			</DialogTrigger>
			<DialogContent>
				<DialogHeader>
					<DialogTitle>{team ? t("teams.edit") : t("teams.create")}</DialogTitle>
					<DialogDescription>{t("teams.emptyHelp")}</DialogDescription>
				</DialogHeader>
				<form className="space-y-4" onSubmit={(event) => { event.preventDefault(); save.mutate(); }}>
					<Field>
						<FieldLabel htmlFor="team-name">{t("teams.name")}</FieldLabel>
						<Input id="team-name" disabled={save.isPending} required maxLength={100} value={name} onChange={(event) => setName(event.target.value)} />
					</Field>
					<Field>
						<FieldLabel htmlFor="team-slug">{t("teams.slug")}</FieldLabel>
						<Input id="team-slug" disabled={save.isPending} required maxLength={63} value={slug} autoCapitalize="none" spellCheck={false}
							aria-describedby="slug-help" aria-invalid={conflict || (!!slug && !validSlug)}
							onChange={(event) => { setSlug(event.target.value); if (save.isError) save.reset(); }} />
						<p id="slug-help" className="text-xs text-muted-foreground">{t("teams.slugHelp")}</p>
						{conflict && <FieldError>{t("teams.slugTaken")}</FieldError>}
					</Field>
					{!conflict && <ErrorAlert error={save.error} />}
					<DialogFooter>
						<Button type="button" variant="outline" disabled={save.isPending} onClick={() => setOpen(false)}>{t("common.cancel")}</Button>
						<Button type="submit" disabled={save.isPending || !name.trim() || !validSlug || conflict}>
							{team ? t("common.save") : t("common.create")}
						</Button>
					</DialogFooter>
				</form>
			</DialogContent>
		</Dialog>
	);
}
