import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { ErrorAlert } from "@/components/error-alert";
import { LanguageSwitch } from "@/components/language-switch";
import { Logo } from "@/components/logo";
import { ThemeSwitch } from "@/components/theme-switch";
import { sessionApi } from "@/entities/session";
import { clearToken } from "@/shared/api/token";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/shared/ui/card";
import { Field, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";

export function RecoveryPage() {
	const { t } = useTranslation();
	const client = useQueryClient();
	const [token] = useState(() => window.location.hash.slice(1));
	const reset = useMutation({
		mutationFn: async (value: string) => {
			if (!token) {
				await sessionApi.requestReset(value);
				return;
			}
			await sessionApi.resetPassword(token, value);
			clearToken();
			client.clear();
			window.history.replaceState(null, "", "/reset-password");
		},
	});
	const notice = reset.isSuccess
		? t(token ? "security.changed" : "security.sent")
		: t(token ? "security.resetHint" : "security.recoveryHint");

	return (
		<main className="relative flex min-h-svh items-center justify-center p-4 pt-16 sm:pt-4">
			<div className="absolute top-4 right-4 flex gap-2"><LanguageSwitch /><ThemeSwitch /></div>
			<Card className="w-full max-w-sm">
				<CardHeader className="items-center text-center">
					<Logo className="mb-2 h-6 w-auto" />
					<CardTitle><h1>{t("security.recover")}</h1></CardTitle>
					<CardDescription role="status">{notice}</CardDescription>
				</CardHeader>
				{!reset.isSuccess && (
					<CardContent>
						<form className="space-y-4" onSubmit={(event) => {
							event.preventDefault();
							reset.mutate(String(new FormData(event.currentTarget).get("value")));
						}}>
							<Field>
								<FieldLabel htmlFor="reset-value">{t(token ? "security.newPassword" : "auth.email")}</FieldLabel>
								<Input id="reset-value" name="value" type={token ? "password" : "email"}
									autoComplete={token ? "new-password" : "email"} required
									minLength={token ? 8 : 3} maxLength={token ? 1024 : 254} />
							</Field>
							<ErrorAlert error={reset.error} />
							<Button type="submit" className="w-full" disabled={reset.isPending}>
								{t(token ? "security.recover" : "security.sendLink")}
							</Button>
						</form>
					</CardContent>
				)}
				<CardFooter className="justify-center">
					<Link className="text-sm underline" to="/login">{t("auth.login")}</Link>
				</CardFooter>
			</Card>
		</main>
	);
}
