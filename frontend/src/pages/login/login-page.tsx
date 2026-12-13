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
import { Field, FieldError, FieldGroup, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Logo } from "@/components/logo";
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
	const from = getAuthReturn(location.state);
	const invited = from.startsWith("/invite?");
	const [needsCode, setNeedsCode] = useState(false);

	const onSubmit = form.handleSubmit(async (values) => {
		setError(null);
		try {
			const issued = await sessionApi.login({ ...values, code: values.code || undefined });
			queryClient.clear();
			setToken(issued.token);
			await queryClient.fetchQuery(meQuery());
			clearAuthReturn();
			navigate(from, { replace: true });
		} catch (cause) {
			if (cause instanceof ApiError && cause.code === "code_required") {
				setNeedsCode(true);
				return;
			}
			setError(cause);
		}
	});

	if (options?.setup) return <Navigate to="/register" replace />;

	return (
		<main className="relative flex min-h-svh items-center justify-center p-4 pt-16 sm:pt-4">
			<div className="absolute top-4 right-4 flex gap-2"><LanguageSwitch /><ThemeSwitch /></div>
			<Card className="w-full max-w-sm">
				<CardHeader className="items-center text-center">
					<Logo className="mb-2 h-6 w-auto" />
					<CardTitle><h1>{t("auth.loginTitle")}</h1></CardTitle>
					<CardDescription>{t("auth.loginDescription")}</CardDescription>
				</CardHeader>
				<CardContent>
					<form id="login" onSubmit={onSubmit} noValidate>
						<FieldGroup>
							<Field>
								<FieldLabel htmlFor="login-email">{t("auth.email")}</FieldLabel>
								<Input id="login-email" type="email" autoComplete="email" aria-invalid={Boolean(form.formState.errors.email)} {...form.register("email")} />
								{form.formState.errors.email && <FieldError>{t("auth.invalidEmail")}</FieldError>}
							</Field>
							<Field>
								<FieldLabel htmlFor="login-password">{t("auth.password")}</FieldLabel>
								<Input
									id="login-password"
									type="password"
									autoComplete="current-password"
									aria-invalid={Boolean(form.formState.errors.password)} {...form.register("password")}
								/>
								{form.formState.errors.password && <FieldError>{t("auth.passwordRequired")}</FieldError>}
							</Field>
							{needsCode && (
								<Field>
									<FieldLabel htmlFor="login-code">{t("security.code")}</FieldLabel>
									<Input id="login-code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} {...form.register("code")} />
								</Field>
							)}
						</FieldGroup>
						<div className="mt-4">
							<ErrorAlert error={error} title={error instanceof ApiError && error.code === "invalid_code" ? t("security.invalidCode") : undefined} />
						</div>
					</form>
				</CardContent>
				<CardFooter className="flex-col gap-3">
					<Button type="submit" form="login" className="w-full" disabled={form.formState.isSubmitting}>
						{t("auth.login")}
					</Button>
					{options?.recovery && <Link className="text-sm underline" to="/reset-password">{t("security.forgot")}</Link>}
					{(invited || options?.registration) && <p className="text-sm text-muted-foreground">
						{t("auth.noAccount")} <Link className="underline" to="/register" state={location.state}>{t("auth.register")}</Link>
					</p>}
				</CardFooter>
			</Card>
		</main>
	);
}
