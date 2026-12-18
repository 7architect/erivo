import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { isOrganizationOwner, membersQuery, organizationQuery, type Member } from "@/entities/organization";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { ApiError, unwrap } from "@/shared/api/unwrap";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import { Spinner } from "@/shared/ui/spinner";
import { ScimCard } from "./scim-card";

const path = "/api/0/organizations/{org}/sso/bindings/";

export function SsoPage() {
	const { org = "" } = useParams();
	return <OrganizationSso key={org} org={org} />;
}

function OrganizationSso({ org }: { org: string }) {
	const { t } = useTranslation();
	const client = useQueryClient();
	const organization = useQuery(organizationQuery(org));
	const members = useQuery(membersQuery(org));
	const options = useQuery({
		queryKey: ["sso", "options"],
		queryFn: () => unwrap(apiClient.GET("/api/0/auth/sso/options/")),
	});
	const links = useQuery({
		queryKey: ["sso", "bindings", "org", org],
		queryFn: () => unwrap(apiClient.GET(path, { params: { path: { org } } })),
		staleTime: 0,
	});
	const remove = useMutation({
		mutationFn: (binding_id: string) => unwrap(apiClient.DELETE("/api/0/organizations/{org}/sso/bindings/{binding_id}/", {
			params: { path: { org, binding_id } },
		})),
		onSuccess: () => client.invalidateQueries({ queryKey: ["sso", "bindings"] }),
	});
	const providers = (["oidc", "saml"] as const).filter((protocol) => options.data?.[protocol]);
	const unavailable = links.isError || members.isError || options.isError || organization.isError;

	return (
		<div className="min-w-0 space-y-6">
			<PageHeader title={t("sso.title")} description={t("sso.description")} />
			{unavailable && <div className="space-y-2">
				<ErrorAlert error={links.error ?? members.error ?? options.error ?? organization.error} />
				<Button variant="outline" disabled={links.isFetching || members.isFetching || options.isFetching || organization.isFetching}
					onClick={() => {
						void links.refetch();
						void members.refetch();
						void options.refetch();
						void organization.refetch();
					}}>{t("common.retry")}</Button>
			</div>}
			{(links.isPending || members.isPending || options.isPending || organization.isPending) && <Spinner aria-label={t("common.loading")} />}
			{links.isSuccess && (
				<div className="grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_22rem]">
					<Card className="min-w-0">
						<CardHeader><CardTitle>{t("sso.bindings")}</CardTitle></CardHeader>
						<CardContent className="divide-y">
							{!links.data.length && <p className="text-sm text-muted-foreground">{t("sso.empty")}</p>}
							{links.data.map((link) => {
								const member = members.data?.find((item) => item.id === link.user_id);
								const identity = (
									<span className="block min-w-0 flex-1 space-y-1 text-sm text-muted-foreground [overflow-wrap:anywhere]">
										<span className="block font-medium text-foreground">
											{member?.email ?? t("sso.user", { id: link.user_id })} · {link.protocol.toUpperCase()}
										</span>
										<span className="block">{t("sso.issuer")}: <bdi className="font-mono">{link.issuer}</bdi></span>
										<span className="block">{t("sso.subject")}: <bdi className="font-mono whitespace-pre-wrap text-foreground">{link.subject}</bdi></span>
									</span>
								);
								return (
									<div key={link.id} className="flex flex-col gap-3 py-4 first:pt-0 last:pb-0 sm:flex-row sm:items-center">
										{identity}
										<div className="flex flex-wrap items-center gap-2 sm:flex-col sm:items-end">
											<Badge variant={link.approved ? "secondary" : "outline"}>{t(link.approved ? "sso.approved" : "sso.pending")}</Badge>
											<ConfirmDialog
												trigger={<Button variant="outline" size="sm">{t("sso.remove")}</Button>}
												title={t("sso.removeTitle")}
												description={<span className="block max-h-[45svh] overflow-y-auto"><span className="mb-3 block">{t("sso.removeHint")}</span>{identity}</span>}
												confirmLabel={t("sso.remove")}
												pending={remove.isPending}
												onConfirm={() => remove.mutateAsync(link.id)}
											/>
										</div>
									</div>
								);
							})}
						</CardContent>
					</Card>
					<div className="min-w-0 space-y-6">
						{options.isSuccess && members.isSuccess && (
							<BindingForm org={org} members={members.data} providers={providers} />
						)}
						{organization.data && isOrganizationOwner(organization.data.role) && <ScimCard id={organization.data.id} />}
					</div>
				</div>
			)}
		</div>
	);
}

type BindingInput = components["schemas"]["BindingIn"];

function BindingForm({ org, members, providers }: {
	org: string;
	members: Member[];
	providers: BindingInput["protocol"][];
}) {
	const { t } = useTranslation();
	const client = useQueryClient();
	const add = useMutation({
		mutationFn: (body: BindingInput) => unwrap(apiClient.POST(path, {
			params: { path: { org } }, body,
		})),
		onSuccess: () => client.invalidateQueries({ queryKey: ["sso", "bindings"] }),
	});

	return (
		<Card>
			<CardHeader><CardTitle>{t("sso.add")}</CardTitle></CardHeader>
			<CardContent>
				{!providers.length ? <p className="text-sm text-muted-foreground">{t("sso.unavailable")}</p> : (
					<form onSubmit={(event) => {
						event.preventDefault();
						const form = event.currentTarget;
						const data = new FormData(form);
						const protocol = providers.find((item) => item === data.get("protocol"));
						if (!protocol) return;
						add.mutate({ protocol, user_id: Number(data.get("member")), subject: String(data.get("subject")) }, {
							onSuccess: () => form.reset(),
						});
					}}>
						<FieldGroup>
							<Field>
								<FieldLabel htmlFor="sso-member">{t("sso.member")}</FieldLabel>
								<NativeSelect id="sso-member" name="member" className="w-full min-w-0" required defaultValue="" disabled={add.isPending}>
									<NativeSelectOption value="" disabled>{t("sso.choose")}</NativeSelectOption>
									{members.map((member) => <NativeSelectOption key={member.id} value={member.id}>{member.email}</NativeSelectOption>)}
								</NativeSelect>
							</Field>
							<Field>
								<FieldLabel htmlFor="sso-protocol">{t("sso.protocol")}</FieldLabel>
								<NativeSelect id="sso-protocol" name="protocol" className="w-full" disabled={add.isPending}>
									{providers.map((item) => <NativeSelectOption key={item} value={item}>{item.toUpperCase()}</NativeSelectOption>)}
								</NativeSelect>
							</Field>
							<Field>
								<FieldLabel htmlFor="sso-subject">{t("sso.subject")}</FieldLabel>
								<Input id="sso-subject" name="subject" autoComplete="off" required maxLength={255} disabled={add.isPending} />
								<FieldDescription>{t("sso.hint")}</FieldDescription>
							</Field>
							<ErrorAlert error={add.error instanceof ApiError && add.error.status === 409 ? t("sso.conflict") : add.error} />
							<Button type="submit" disabled={add.isPending}>{add.isPending && <Spinner />}{t("sso.add")}</Button>
						</FieldGroup>
					</form>
				)}
			</CardContent>
		</Card>
	);
}
