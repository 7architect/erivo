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
import { Field, FieldError, FieldGroup, FieldLabel } from "@/shared/ui/field";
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
	const { data: options } = useQuery(optionsQuery());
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
		try {
			if (setup) await sessionApi.bootstrap(values);
			else await sessionApi.register({ ...values, invitation });
			const issued = await sessionApi.login(values);
			queryClient.clear();
			setToken(issued.token);
			await queryClient.fetchQuery(meQuery());
			clearAuthReturn();
			navigate(invitation ? "/" : from, { replace: true });
		} catch (cause) {
			if (setup) await queryClient.invalidateQueries({ queryKey: optionsQuery().queryKey });
			setError(cause);
		}
	});

	return (
		<main className="relative flex min-h-svh items-center justify-center p-4 pt-16 sm:pt-4">
			<div className="absolute top-4 right-4 flex gap-2"><LanguageSwitch /><ThemeSwitch /></div>
			<Card className="w-full max-w-sm">
				<CardHeader className="items-center text-center">
					<Logo className="mb-2 h-6 w-auto" />
					<CardTitle><h1>{t(setup ? "setup.title" : "auth.registerTitle")}</h1></CardTitle>
					<CardDescription>{t(setup ? "setup.description" : closed ? "security.closed" : invitation ? "security.invited" : "auth.registerDescription")}</CardDescription>
				</CardHeader>
				{!closed && <CardContent>
					<form id="register" onSubmit={onSubmit} noValidate>
						<FieldGroup>
							<Field>
								<FieldLabel htmlFor="register-email">{t("auth.email")}</FieldLabel>
								<Input id="register-email" type="email" autoComplete="email" aria-invalid={Boolean(form.formState.errors.email)} {...form.register("email")} />
								{form.formState.errors.email && <FieldError>{t("auth.invalidEmail")}</FieldError>}
							</Field>
							<Field>
								<FieldLabel htmlFor="register-password">{t("auth.password")}</FieldLabel>
								<Input
									id="register-password"
									type="password"
									autoComplete="new-password"
									aria-invalid={Boolean(form.formState.errors.password)} {...form.register("password")}
								/>
								{form.formState.errors.password && <FieldError>{t("auth.passwordLength")}</FieldError>}
							</Field>
						</FieldGroup>
						<div className="mt-4">
							<ErrorAlert error={error} />
						</div>
					</form>
				</CardContent>}
				<CardFooter className="flex-col gap-3">
					{!closed && <Button type="submit" form="register" className="w-full" disabled={form.formState.isSubmitting}>
						{t(setup ? "setup.create" : "auth.register")}
					</Button>}
					{!setup && <p className="text-sm text-muted-foreground">
						{t("auth.haveAccount")} <Link className="underline" to="/login" state={location.state}>{t("auth.login")}</Link>
					</p>}
				</CardFooter>
			</Card>
		</main>
	);
}
