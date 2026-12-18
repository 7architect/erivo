import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { Controller, useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { z } from "zod";
import {
	canChangeMemberRole,
	isOrganizationOwner,
	membersQuery,
	organizationApi,
	organizationKeys,
	organizationQuery,
	type Member,
} from "@/entities/organization";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { CopyButton } from "@/components/copy-button";
import { SearchField } from "@/components/search-field";
import { DataTable } from "@/components/data-table";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { UserAvatar } from "@/components/user-avatar";
import { Button } from "@/shared/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/shared/ui/dialog";
import { Field, FieldError, FieldGroup, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/shared/ui/select";
import { Badge } from "@/shared/ui/badge";

const inviteSchema = z.object({
	email: z.string().trim().email(),
	role: z.enum(["manager", "member"]),
});

type InviteValues = z.infer<typeof inviteSchema>;
type Row = Member & { id: number };

export function MembersPage() {
	const { org = "" } = useParams();
	const { t } = useTranslation();
	const queryClient = useQueryClient();
	const [inviteOpen, setInviteOpen] = useState(false);
	const [search, setSearch] = useState("");
	const [inviteToken, setInviteToken] = useState<string | null>(null);
	const { data: organization } = useQuery(organizationQuery(org));
	const { data: members = [], isPending, error } = useQuery(membersQuery(org));
	const canInvite = isOrganizationOwner(organization?.role);
	const form = useForm<InviteValues>({
		resolver: zodResolver(inviteSchema),
		defaultValues: { email: "", role: "member" },
	});

	const invalidate = () => queryClient.invalidateQueries({ queryKey: organizationKeys.members(org) });

	const invite = useMutation({
		mutationFn: (values: InviteValues) => organizationApi.invite(org, values.email, values.role),
		onSuccess: (invitation) => {
			setInviteToken(invitation.token);
			form.reset();
			void invalidate();
		},
	});
	const changeRole = useMutation({
		mutationFn: ({ id, role }: { id: number; role: "manager" | "member" }) =>
			organizationApi.updateMember(org, id, role),
		onSuccess: invalidate,
	});
	const remove = useMutation({
		mutationFn: (id: number) => organizationApi.removeMember(org, id),
		onSuccess: invalidate,
	});

	const rows: Row[] = members.filter((member) => member.email.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase())).map((member) => ({ ...member, id: member.id }));
	const columns: ColumnDef<Row, unknown>[] = [
		{
			accessorKey: "email",
			header: t("members.columns.email"),
			cell: ({ row }) => (
				<span className="inline-flex items-center gap-2">
					<UserAvatar email={row.original.email} size="sm" />
					{row.original.email}
				</span>
			),
		},
		{
			accessorKey: "role",
			header: t("members.columns.role"),
			cell: ({ row }) =>
				canChangeMemberRole(organization?.role, row.original.role) ? (
					<Select
						value={row.original.role}
						onValueChange={(role) => changeRole.mutate({ id: row.original.id, role: role as "manager" | "member" })}
					>
						<SelectTrigger size="sm" className="w-36">
							<SelectValue />
						</SelectTrigger>
						<SelectContent>
							<SelectItem value="manager">{t("roles.manager")}</SelectItem>
							<SelectItem value="member">{t("roles.member")}</SelectItem>
						</SelectContent>
					</Select>
				) : (
					<Badge variant="secondary">{t(`roles.${row.original.role}`, { defaultValue: row.original.role })}</Badge>
				),
		},
		{
			id: "actions",
			header: "",
			cell: ({ row }) =>
				canChangeMemberRole(organization?.role, row.original.role) ? (
					<div className="flex justify-end">
						<ConfirmDialog
							trigger={<Button variant="destructive" size="sm">{t("members.remove")}</Button>}
							title={t("members.removeTitle", { email: row.original.email })}
							description={t("members.removeDescription")}
							confirmLabel={t("members.remove")}
							pending={remove.isPending}
							onConfirm={() => remove.mutateAsync(row.original.id)}
						/>
					</div>
				) : null,
		},
	];

	return (
		<div className="space-y-6">
			<PageHeader
				title={t("members.title")}
				description={t("members.description")}
				actions={
					canInvite && (
						<Dialog open={inviteOpen} onOpenChange={(open) => { setInviteOpen(open); setInviteToken(null); }}>
							<DialogTrigger asChild>
								<Button>{t("members.invite")}</Button>
							</DialogTrigger>
							<DialogContent>
								<DialogHeader>
									<DialogTitle>{t("members.invite")}</DialogTitle>
									<DialogDescription>{t("members.inviteDescription")}</DialogDescription>
								</DialogHeader>
								<form id="invite" className="space-y-4" onSubmit={form.handleSubmit((values) => invite.mutate(values))}>
									<FieldGroup>
										<Field>
											<FieldLabel htmlFor="invite-email">{t("auth.email")}</FieldLabel>
											<Input id="invite-email" type="email" aria-invalid={Boolean(form.formState.errors.email)} {...form.register("email")} />
											{form.formState.errors.email && <FieldError>{t("auth.invalidEmail")}</FieldError>}
										</Field>
										<Field>
											<FieldLabel>{t("members.columns.role")}</FieldLabel>
											<Controller
												control={form.control}
												name="role"
												render={({ field }) => (
													<Select value={field.value} onValueChange={field.onChange}>
														<SelectTrigger className="w-full">
															<SelectValue />
														</SelectTrigger>
														<SelectContent>
															<SelectItem value="manager">{t("roles.manager")}</SelectItem>
															<SelectItem value="member">{t("roles.member")}</SelectItem>
														</SelectContent>
													</Select>
												)}
											/>
										</Field>
									</FieldGroup>
									<ErrorAlert error={invite.error} />
									{inviteToken && (
										<div className="space-y-2 rounded-lg border p-3">
											<p className="text-sm">{t("members.inviteToken")}</p>
											<p className="text-xs text-muted-foreground">{t("members.inviteHelp")}</p>
											<code className="block break-all rounded bg-muted p-2 text-xs">{`${window.location.origin}/invite?token=${inviteToken}`}</code>
											<CopyButton value={`${window.location.origin}/invite?token=${inviteToken}`} />
										</div>
									)}
								</form>
								<DialogFooter>
									<Button type="submit" form="invite" disabled={invite.isPending}>
										{t("members.invite")}
									</Button>
								</DialogFooter>
							</DialogContent>
						</Dialog>
					)
				}
			/>
			<div className="flex flex-wrap items-center justify-between gap-2">
				<SearchField className="max-w-sm" label={t("members.search")} value={search} onChange={setSearch} />
				<Button asChild variant="outline"><Link to={`/o/${org}/teams`}>{t("teams.title")}</Link></Button>
			</div>
			<ErrorAlert error={changeRole.error} />
			<DataTable columns={columns} data={rows} isLoading={isPending} error={error} emptyMessage={t("members.empty")} />
		</div>
	);
}
