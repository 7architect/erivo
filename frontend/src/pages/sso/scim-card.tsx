import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { CopyButton } from "@/components/copy-button";
import { ErrorAlert } from "@/components/error-alert";
import { sessionKeys } from "@/entities/session";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { RadioGroup, RadioGroupItem } from "@/shared/ui/radio-group";
import { Spinner } from "@/shared/ui/spinner";

export function ScimCard({ id }: { id: number }) {
	const { t } = useTranslation();
	const client = useQueryClient();
	const [write, setWrite] = useState(false);
	const create = useMutation({
		gcTime: 0,
		mutationFn: () => unwrap(apiClient.POST("/api/0/auth/tokens/", {
			body: {
				name: `SCIM #${id}`,
				expires_in_days: 90,
				scopes: [`scim:${write ? "write" : "read"}:${id}`],
			},
		})),
		onSuccess: () => void client.invalidateQueries({ queryKey: sessionKeys.tokens }),
	});

	return (
		<Card>
			<CardHeader>
				<CardTitle>{t("sso.scim")}</CardTitle>
				<CardDescription>{t("sso.scimHint")}</CardDescription>
			</CardHeader>
			<CardContent className="space-y-4 text-sm">
				{create.isSuccess ? (
					<>
						<p role="status">{t("account.tokens.issued")} {t("account.tokens.issuedHint")}</p>
						<code className="block rounded-md bg-muted p-2 text-xs break-all">{create.data.token}</code>
						<div className="flex justify-between gap-2">
							<CopyButton value={create.data.token} />
							<Button variant="outline" onClick={() => { create.reset(); setWrite(false); }}>{t("common.close")}</Button>
						</div>
					</>
				) : (
					<>
						<RadioGroup value={write ? "write" : "read"} disabled={create.isPending}
							onValueChange={(value) => setWrite(value === "write")} aria-label={t("sso.scim")}>
							<label className="flex items-start gap-2"><RadioGroupItem value="read" />{t("sso.scimRead")}</label>
							<label className="flex items-start gap-2"><RadioGroupItem value="write" />{t("sso.scimWrite")}</label>
						</RadioGroup>
						<ErrorAlert error={create.error} />
						<Button className="w-full" variant="outline" disabled={create.isPending} onClick={() => create.mutate()}>
							{create.isPending && <Spinner />}{t("sso.scimCreate")}
						</Button>
					</>
				)}
			</CardContent>
		</Card>
	);
}
