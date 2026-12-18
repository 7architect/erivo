import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { ErrorAlert } from "@/components/error-alert";
import { organizationsQuery } from "@/entities/organization";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { Spinner } from "@/shared/ui/spinner";

export function SsoCard() {
	const { t } = useTranslation();
	const client = useQueryClient();
	const organizations = useQuery(organizationsQuery());
	const links = useQuery({
		queryKey: ["sso", "bindings", "personal"],
		queryFn: () => unwrap(apiClient.GET("/api/0/auth/sso/bindings/")),
		staleTime: 0,
	});
	const refresh = () => client.invalidateQueries({ queryKey: ["sso", "bindings"] });
	const approve = useMutation({
		mutationFn: (binding_id: string) => unwrap(apiClient.POST("/api/0/auth/sso/bindings/{binding_id}/approve/", {
			params: { path: { binding_id } },
		})),
		onSuccess: refresh,
	});
	const remove = useMutation({
		mutationFn: (binding_id: string) => unwrap(apiClient.DELETE("/api/0/auth/sso/bindings/{binding_id}/", {
			params: { path: { binding_id } },
		})),
		onSuccess: refresh,
	});

	return (
		<Card>
			<CardHeader>
				<CardTitle>{t("sso.title")}</CardTitle>
				<CardDescription>{t("sso.personal")}</CardDescription>
			</CardHeader>
			<CardContent className="space-y-3">
				{links.isPending && <Spinner aria-label={t("common.loading")} />}
				<ErrorAlert error={links.error} />
				{links.isError && <Button variant="outline" disabled={links.isFetching}
					onClick={() => void links.refetch()}>{t("common.retry")}</Button>}
				{links.isSuccess && !links.data.length && <p className="text-sm text-muted-foreground">{t("sso.empty")}</p>}
				{links.isSuccess && links.data.map((link) => {
					const org = organizations.data?.find((item) => item.id === link.organization_id);
					const identity = (
						<span className="block min-w-0 space-y-1 text-sm [overflow-wrap:anywhere]">
							<span className="block font-medium text-foreground">
								{link.protocol.toUpperCase()} · {org?.name} {t("sso.org", { id: link.organization_id })}
							</span>
							<span className="block">{t("sso.issuer")}: <bdi className="font-mono text-foreground">{link.issuer}</bdi></span>
							<span className="block">{t("sso.subject")}: <bdi className="font-mono whitespace-pre-wrap text-foreground">{link.subject}</bdi></span>
						</span>
					);
					return (
						<div key={link.id} className="space-y-3 rounded-lg border p-4 text-muted-foreground">
							<Badge variant={link.approved ? "secondary" : "outline"}>{t(link.approved ? "sso.approved" : "sso.pending")}</Badge>
							{identity}
							<div className="flex flex-wrap gap-2">
								{!link.approved && (
									<ConfirmDialog
										trigger={<Button size="sm">{t("sso.approve")}</Button>}
										title={t("sso.confirm")}
										description={<span className="block max-h-[45svh] overflow-y-auto"><span className="mb-3 block">{t("sso.warning")}</span>{identity}</span>}
										confirmLabel={t("sso.approve")}
										pending={approve.isPending}
										onConfirm={() => approve.mutateAsync(link.id)}
									/>
								)}
								<ConfirmDialog
									trigger={<Button size="sm" variant="outline">{t("sso.remove")}</Button>}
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
	);
}
