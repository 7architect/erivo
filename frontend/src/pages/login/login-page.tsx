import { ApiError } from "@/shared/api/unwrap";
import { zodResolver } from "@hookform/resolvers/zod";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Link, Navigate, useLocation, useNavigate } from "react-router";
import { z } from "zod";
import { LanguageSwitch } from "@/components/language-switch";
import { meQuery, optionsQuery, sessionApi } from "@/entities/session";
import { ErrorAlert } from "@/components/error-alert";
import { clearAuthReturn, getAuthReturn } from "@/shared/lib/auth-return";
import { setToken } from "@/shared/api/token";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/shared/ui/card";
import { Field, FieldError, FieldGroup, FieldLabel, FieldSeparator } from "@/shared/ui/field";
import { Spinner } from "@/shared/ui/spinner";
import { Input } from "@/shared/ui/input";
import { Logo } from "@/components/logo";
import { useSso } from "./sso";
import { ThemeSwitch } from "@/components/theme-switch";

const schema = z.object({
	email: z.string().trim().email(),
	password: z.string().min(1),
	code: z.string().optional(),
});

type FormValues = z.infer<typeof schema>;

export function LoginPage() {
	const { t } = useTranslation();
	const navigate = useNavigate();
	const location = useLocation();
	const queryClient = useQueryClient();
	const { data: options } = useQuery(optionsQuery());
	const [error, setError] = useState<unknown>(null);
	const form = useForm<FormValues>({
		resolver: zodResolver(schema),
		defaultValues: { email: "", password: "" },
	});
	const path = getAuthReturn(location.state);
	const from = /[\p{Cc}\\]/u.test(path) ? "/" : path;
	const invited = from.startsWith("/invite?");
	const [needsCode, setNeedsCode] = useState(false);

	async function finish(token: string) {
		queryClient.clear();
		setToken(token);
		await queryClient.fetchQuery(meQuery());
		clearAuthReturn();
		navigate(from, { replace: true });
	}
	const sso = useSso(from, finish);
	const busy = form.formState.isSubmitting || sso.start.isPending;
	const hint = needsCode || sso.phase === "otp" ? "onboarding.codeHint"
		: invited ? "onboarding.invitedLogin" : "auth.loginDescription";

	const onSubmit = form.handleSubmit(async (values) => {
		setError(null);
		if (needsCode && !/^[0-9]{6}$/.test(values.code ?? "")) {
			form.setError("code", { message: t("onboarding.codeHint") }, { shouldFocus: true });
			return;
		}
		try {
			const issued = await sessionApi.login({ ...values, code: values.code || undefined });
			await finish(issued.token);
		} catch (cause) {
			if (cause instanceof ApiError && cause.code === "code_required") {
				setNeedsCode(true);
				return;
			}
			if (cause instanceof ApiError && cause.code === "invalid_code") {
				form.setError("code", { message: t("security.invalidCode") }, { shouldFocus: true });
				return;
			}
			if (cause instanceof ApiError && cause.code === "invalid_credentials") setError(t("onboarding.credentials"));
			else if (cause instanceof ApiError && cause.status === 429) setError(t("onboarding.rateLimit"));
			else setError(cause);
		}
	});

	if (options?.setup) return <Navigate to="/register" state={location.state} replace />;

	return (
		<main className="relative flex min-h-svh items-center justify-center bg-muted/30 px-4 pt-20 pb-12">
			<div className="absolute top-4 right-4 flex gap-2"><LanguageSwitch /><ThemeSwitch /></div>
			<Card className="w-full min-w-0 max-w-md rounded-xl shadow-sm [--card-spacing:--spacing(5)] sm:[--card-spacing:--spacing(7)]">
				<CardHeader className="gap-2">
					<Logo className="mb-3 h-7 w-auto" />
					<CardTitle className="text-xl tracking-tight"><h1>{t("auth.loginTitle")}</h1></CardTitle>
					<CardDescription>{t(sso.phase === "verifying" ? "sso.verifying" : hint)}</CardDescription>
				</CardHeader>
				{sso.phase === "verifying" ? (
					<CardContent className="flex justify-center"><Spinner aria-label={t("sso.verifying")} /></CardContent>
				) : sso.phase === "otp" ? (
					<CardContent>
						<form className="space-y-4" onSubmit={(event) => {
							event.preventDefault();
							void sso.exchange(String(new FormData(event.currentTarget).get("otp")));
						}}>
							<Field>
								<FieldLabel htmlFor="sso-otp">{t("security.code")}</FieldLabel>
								<Input id="sso-otp" name="otp" autoFocus required inputMode="numeric" pattern="[0-9]{6}" maxLength={6}
									autoComplete="one-time-code" className="h-10 font-mono tracking-widest" />
							</Field>
							<ErrorAlert error={sso.error} />
							<Button type="submit" className="h-10 w-full">{t("onboarding.verify")}</Button>
							<Button type="button" className="w-full" variant="ghost" onClick={sso.reset}>{t("common.cancel")}</Button>
						</form>
					</CardContent>
				) : <>
					<CardContent>
						<form id="login" onSubmit={onSubmit} noValidate>
							<FieldGroup>
								<Field>
									<FieldLabel htmlFor="login-email">{t("auth.email")}</FieldLabel>
									<Input id="login-email" className="h-10" type="email" autoComplete="email" aria-invalid={Boolean(form.formState.errors.email)} {...form.register("email", {
										onChange: () => {
											if (needsCode) {
												setNeedsCode(false);
												form.unregister("code");
											}
										},
									})} />
									{form.formState.errors.email && <FieldError>{t("auth.invalidEmail")}</FieldError>}
								</Field>
								<Field>
									<FieldLabel htmlFor="login-password">{t("auth.password")}</FieldLabel>
									<Input
										id="login-password"
										className="h-10"
										type="password"
										autoComplete="current-password"
										aria-invalid={Boolean(form.formState.errors.password)} {...form.register("password")}
									/>
									{form.formState.errors.password && <FieldError>{t("auth.passwordRequired")}</FieldError>}
								</Field>
								{needsCode && (
									<Field>
										<FieldLabel htmlFor="login-code">{t("security.code")}</FieldLabel>
										<Input id="login-code" autoFocus className="h-10 font-mono tracking-widest" aria-invalid={Boolean(form.formState.errors.code)} inputMode="numeric" autoComplete="one-time-code" maxLength={6} {...form.register("code")} />
										{form.formState.errors.code && <FieldError>{form.formState.errors.code.message}</FieldError>}
									</Field>
								)}
							</FieldGroup>
						</form>
						{error != null && <div className="mt-4"><ErrorAlert error={error} /></div>}
					</CardContent>
					<CardFooter className="flex-col gap-3">
						<Button type="submit" form="login" className="h-10 w-full" disabled={busy}>
							{form.formState.isSubmitting && <Spinner aria-label={t("common.loading")} />}
							{t(needsCode ? "onboarding.verify" : "auth.login")}
						</Button>
						{options?.recovery && <Link className="text-sm underline" to="/reset-password">{t("security.forgot")}</Link>}
						{(invited || options?.registration) && <p className="text-sm text-muted-foreground">
							{t("auth.noAccount")} <Link className="font-medium text-foreground underline underline-offset-4" to="/register" state={location.state}>{t("auth.register")}</Link>
						</p>}
						{sso.options.isPending && <Spinner aria-label={t("common.loading")} />}
						<ErrorAlert error={sso.error} title={t("sso.title")} />
						{sso.options.isError && <Button variant="outline" disabled={sso.options.isFetching}
							onClick={() => void sso.options.refetch()}>{t("common.retry")}</Button>}
						{(sso.options.data?.oidc || sso.options.data?.saml) && <FieldSeparator className="my-1 w-full text-center">{t("sso.title")}</FieldSeparator>}
						{(["oidc", "saml"] as const).map((protocol) => sso.options.data?.[protocol] && (
							<Button key={protocol} className="h-10 w-full" variant="outline" disabled={busy}
								onClick={() => { setError(null); sso.start.mutate(protocol); }}>
								{sso.start.isPending && sso.start.variables === protocol && <Spinner />}
								{t("sso.login", { protocol: protocol.toUpperCase() })}
							</Button>
						))}
					</CardFooter>
				</>}
			</Card>
		</main>
	);
}
