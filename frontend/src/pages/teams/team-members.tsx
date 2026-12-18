import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { ErrorAlert } from "@/components/error-alert";
import { OptionPicker } from "@/components/option-picker";
import { UserAvatar } from "@/components/user-avatar";
import { membersQuery, organizationKeys } from "@/entities/organization";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { unwrap } from "@/shared/api/unwrap";
import { Button } from "@/shared/ui/button";
import { Skeleton } from "@/shared/ui/skeleton";

type Team = components["schemas"]["TeamOut"];

export function TeamMembers({ org, team, canManage }: { org: string; team: Team; canManage: boolean }) {
	const { t } = useTranslation();
	const client = useQueryClient();
	const [selected, setSelected] = useState<string[]>([]);
	const path = { org, team: team.slug };
	const queryKey = [...organizationKeys.members(org), "team", team.id, team.slug];
	const roster = useQuery({
		queryKey,
		queryFn: () => unwrap(apiClient.GET("/api/0/teams/{org}/{team}/members/", { params: { path } })),
	});
	const members = useQuery({ ...membersQuery(org), enabled: canManage });
	const current = new Set(roster.data?.map(({ id }) => id));
	const available = members.data?.filter(({ id }) => !current.has(id)) ?? [];
	const candidate = available.find(({ id }) => String(id) === selected[0]);
	const refresh = () => client.invalidateQueries({ queryKey });
	const add = useMutation({
		mutationFn: (id: number) => unwrap(apiClient.PUT("/api/0/teams/{org}/{team}/members/{member_id}/", {
			params: { path: { ...path, member_id: id } },
		})),
		onSuccess: () => {
			setSelected([]);
			return refresh();
		},
	});
	const remove = useMutation({
		mutationFn: (id: number) => unwrap(apiClient.DELETE("/api/0/teams/{org}/{team}/members/{member_id}/", {
			params: { path: { ...path, member_id: id } },
		})),
		onSuccess: refresh,
	});

	if (roster.error) return (
		<div className="space-y-2 p-4">
			<ErrorAlert error={roster.error} />
			<Button variant="outline" onClick={() => void roster.refetch()}>{t("common.retry")}</Button>
		</div>
	);
	if (roster.isPending) return <Skeleton className="m-4 h-20" />;

	return (
		<>
			{canManage && (
				<div className="space-y-2 bg-muted/30 p-4">
					{members.error ? (
						<>
							<ErrorAlert error={members.error} />
							<Button variant="outline" onClick={() => void members.refetch()}>{t("common.retry")}</Button>
						</>
					) : members.isPending ? <Skeleton className="h-9" /> : available.length ? (
						<>
							<div className="grid grid-cols-1 gap-2 sm:grid-cols-[minmax(0,22rem)_auto] sm:justify-start">
								<OptionPicker
									label={t("teams.pickMember")}
									placeholder={t("teams.pickMember")}
									items={available.map(({ id, email }) => ({ value: String(id), label: email }))}
									values={candidate ? selected : []}
									onChange={(values) => { add.reset(); setSelected(values); }}
									disabled={add.isPending}
									allowClear={false}
								/>
								<Button disabled={!candidate || add.isPending} onClick={() => candidate && add.mutate(candidate.id)}>
									{t("teams.add")}
								</Button>
							</div>
							<p className="text-xs text-muted-foreground">{t("teams.addHelp")}</p>
							<ErrorAlert error={add.error} />
						</>
					) : <p className="text-sm text-muted-foreground">{t("teams.allAdded")}</p>}
				</div>
			)}
			{roster.data.length === 0 && <p className="p-8 text-center text-sm text-muted-foreground">{t("teams.emptyTeam")}</p>}
			<ul className="divide-y">
				{roster.data.map(({ id, email }) => (
					<li key={id} className="flex items-center gap-2 px-4 py-3 text-sm">
						<UserAvatar email={email} size="sm" />
						<span className="min-w-0 flex-1 wrap-anywhere">{email}</span>
						{canManage && (
							<ConfirmDialog
								trigger={<Button variant="outline" size="sm" disabled={add.isPending}>{t("members.remove")}</Button>}
								title={<span className="wrap-anywhere">{t("teams.removeTitle", { email, team: team.slug })}</span>}
								description={t("teams.removeHelp")}
								confirmLabel={t("members.remove")}
								pending={remove.isPending}
								onConfirm={() => remove.mutateAsync(id)}
							/>
						)}
					</li>
				))}
			</ul>
		</>
	);
}
