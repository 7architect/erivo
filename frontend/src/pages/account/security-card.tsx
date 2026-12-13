import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { CopyButton } from "@/components/copy-button";
import { ErrorAlert } from "@/components/error-alert";
import { securityQuery, sessionApi, sessionKeys } from "@/entities/session";
import { clearToken } from "@/shared/api/token";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { Field, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";

export function SecurityCard() {
	const { t } = useTranslation();
	const client = useQueryClient();
	const status = useQuery(securityQuery());
	const enabled = status.data?.second_factor;
	const [secret, setSecret] = useState("");
	const [open, setOpen] = useState(false);
	const end = useMutation({
		mutationFn: sessionApi.endSessions,
		onSuccess: () => {
			clearToken();
			client.clear();
			window.location.replace("/login");
		},
	});
	const factor = useMutation({
		mutationFn: async (form: FormData) => {
			const password = String(form.get("password"));
			const code = String(form.get("code"));
			if (enabled) {
				await sessionApi.disableFactor(password, code);
			} else if (secret) {
				await sessionApi.enableFactor(password, code);
			} else {
				setSecret((await sessionApi.beginSetup(password)).secret);
				return;
			}
			setSecret("");
			setOpen(false);
			await Promise.all([
				client.invalidateQueries({ queryKey: securityQuery().queryKey }),
				client.invalidateQueries({ queryKey: sessionKeys.tokens }),
			]);
		},
	});
	const action = t(enabled ? "security.disable" : secret ? "security.enable" : "security.setup");

	return (
		<Card>
			<CardHeader>
				<CardTitle>{t("security.title")}</CardTitle>
				{status.data && <CardDescription>{t(enabled ? "security.enabled" : "security.disabled")}</CardDescription>}
			</CardHeader>
			<CardContent className="space-y-4">
				<ErrorAlert error={status.error || end.error} />
				{open ? (
					<form className="space-y-4" onSubmit={(event) => {
						event.preventDefault();
						factor.mutate(new FormData(event.currentTarget));
					}}>
						<p className="text-sm text-muted-foreground">{t("security.factorNotice")}</p>
						<Field>
							<FieldLabel htmlFor="factor-password">{t("auth.password")}</FieldLabel>
							<Input name="password" id="factor-password" type="password" autoComplete="current-password" required />
						</Field>
						{secret && (
							<div className="space-y-2 rounded-lg border p-3">
								<p className="text-sm">{t("security.secret")}</p>
								<div className="flex items-center justify-between gap-2">
									<code className="break-all text-sm">{secret}</code>
									<CopyButton value={secret} />
								</div>
							</div>
						)}
						{(secret || enabled) && (
							<Field>
								<FieldLabel htmlFor="factor-code">{t("security.code")}</FieldLabel>
								<Input name="code" id="factor-code" inputMode="numeric" pattern="[0-9]{6}" autoComplete="one-time-code" required />
							</Field>
						)}
						<ErrorAlert error={factor.error} />
						<div className="flex flex-wrap gap-2">
							<Button type="submit" disabled={factor.isPending}>{action}</Button>
							<Button type="button" variant="outline" disabled={factor.isPending} onClick={() => {
								setOpen(false);
								setSecret("");
								factor.reset();
							}}>{t("common.cancel")}</Button>
						</div>
					</form>
				) : (
					<div className="flex flex-wrap gap-2">
						{status.data && <Button variant="outline" onClick={() => setOpen(true)}>{action}</Button>}
						<ConfirmDialog
							trigger={<Button variant="outline">{t("security.end")}</Button>}
							title={t("security.end")}
							description={t("security.endHint")}
							confirmLabel={t("security.end")}
							pending={end.isPending}
							onConfirm={() => end.mutateAsync()}
						/>
					</div>
				)}
			</CardContent>
		</Card>
	);
}
