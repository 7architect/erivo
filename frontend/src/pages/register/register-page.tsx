import { ApiError } from "@/shared/api/unwrap";
import { zodResolver } from "@hookform/resolvers/zod";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Link, useLocation, useNavigate } from "react-router";
import { z } from "zod";
import { LanguageSwitch } from "@/components/language-switch";
import { meQuery, optionsQuery, sessionApi } from "@/entities/session";
import { ErrorAlert } from "@/components/error-alert";
import { clearAuthReturn, getAuthReturn } from "@/shared/lib/auth-return";
import { setToken } from "@/shared/api/token";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/shared/ui/card";
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from "@/shared/ui/field";
import { Spinner } from "@/shared/ui/spinner";
import { Input } from "@/shared/ui/input";
import { Logo } from "@/components/logo";
import { ThemeSwitch } from "@/components/theme-switch";

const schema = z.object({
	email: z.string().trim().email(),
	password: z.string().min(8),
});

type FormValues = z.infer<typeof schema>;

export function RegisterPage() {
	const { t } = useTranslation();
	const navigate = useNavigate();
	const location = useLocation();
	const queryClient = useQueryClient();
	const { data: options, error: optionsError, refetch } = useQuery(optionsQuery());
	const [error, setError] = useState<unknown>(null);
	const form = useForm<FormValues>({
		resolver: zodResolver(schema),
		defaultValues: { email: "", password: "" },
	});

	const from = getAuthReturn(location.state);
	const invitation = from.startsWith("/invite?") ? new URLSearchParams(from.slice(8)).get("token") ?? undefined : undefined;
	const setup = options?.setup;
	const closed = !setup && !invitation && options?.registration === false;
	const onSubmit = form.handleSubmit(async (values) => {
		setError(null);
		let registered = false;
		try {
			if (setup) await sessionApi.bootstrap(values);
			else await sessionApi.register({ ...values, invitation });
			registered = true;
			const issued = await sessionApi.login(values);
			queryClient.clear();
			setToken(issued.token);
			await queryClient.fetchQuery(meQuery());
			clearAuthReturn();
			navigate(invitation ? "/" : from, { replace: true });
		} catch (cause) {
			if (setup) await queryClient.invalidateQueries({ queryKey: optionsQuery().queryKey });
			if (registered) setError(t("onboarding.signInAgain"));
			else if (cause instanceof ApiError && cause.status === 409) setError(t("onboarding.accountConflict"));
			else if (invitation && cause instanceof ApiError && cause.status === 404) setError(t("onboarding.invalidInvite"));
			else setError(cause);
		}
	});

	return (
		<main className="relative flex min-h-svh items-center justify-center bg-muted/30 px-4 pt-20 pb-12">
			<div className="absolute top-4 right-4 flex gap-2"><LanguageSwitch /><ThemeSwitch /></div>
			<Card className="w-full min-w-0 max-w-md rounded-xl shadow-sm [--card-spacing:--spacing(5)] sm:[--card-spacing:--spacing(7)]">
				<CardHeader className="gap-2">
					<Logo className="mb-3 h-7 w-auto" />
					<CardTitle className="text-xl tracking-tight"><h1>{t(setup ? "setup.title" : "auth.registerTitle")}</h1></CardTitle>
					<CardDescription>{t(setup ? "setup.description" : closed ? "security.closed" : invitation ? "security.invited" : "onboarding.registerIntro")}</CardDescription>
				</CardHeader>
				{!options && <CardContent className="space-y-3">
					{optionsError ? <>
						<ErrorAlert error={optionsError} />
						<Button variant="outline" onClick={() => void refetch()}>{t("common.retry")}</Button>
					</> : <Spinner aria-label={t("common.loading")} />}
				</CardContent>}
				{options && !closed && <CardContent>
					<form id="register" onSubmit={onSubmit} noValidate>
						<FieldGroup>
							<Field>
								<FieldLabel htmlFor="register-email">{t("auth.email")}</FieldLabel>
								<Input id="register-email" className="h-10" type="email" autoComplete="email" aria-invalid={Boolean(form.formState.errors.email)} {...form.register("email")} />
								{form.formState.errors.email && <FieldError>{t("auth.invalidEmail")}</FieldError>}
							</Field>
							<Field>
								<FieldLabel htmlFor="register-password">{t("auth.password")}</FieldLabel>
								<Input
									id="register-password"
									className="h-10"
									type="password"
									autoComplete="new-password"
									aria-describedby="register-password-hint"
									aria-invalid={Boolean(form.formState.errors.password)} {...form.register("password")}
								/>
								{form.formState.errors.password
									? <FieldError id="register-password-hint">{t("auth.passwordLength")}</FieldError>
									: <FieldDescription id="register-password-hint">{t("auth.passwordLength")}</FieldDescription>}
							</Field>
						</FieldGroup>
					</form>
				</CardContent>}
				{error != null && <CardContent><ErrorAlert error={error} /></CardContent>}
				<CardFooter className="flex-col gap-3">
					{options && !closed && <Button type="submit" form="register" className="h-10 w-full" disabled={form.formState.isSubmitting}>
						{form.formState.isSubmitting && <Spinner aria-label={t("common.loading")} />}
						{t(setup ? "setup.create" : "auth.register")}
					</Button>}
					{options && !setup && <p className="text-sm text-muted-foreground">
						{t("auth.haveAccount")} <Link className="font-medium text-foreground underline underline-offset-4" to="/login" state={location.state}>{t("auth.login")}</Link>
					</p>}
				</CardFooter>
			</Card>
		</main>
	);
}
