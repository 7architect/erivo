import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Controller, useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { z } from "zod";
import {
	apiTokenScopes,
	apiTokensQuery,
	sessionApi,
	sessionKeys,
	type ApiTokenScope,
	type IssuedToken,
} from "@/entities/session";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { CopyButton } from "@/components/copy-button";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { RelativeTime } from "@/components/relative-time";
import { DataTable } from "@/components/data-table";
import { SecurityCard } from "./security-card";
import { SsoCard } from "./sso-card";
import { i18next, languageNames, supportedLanguages } from "@/shared/i18n";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { Checkbox } from "@/shared/ui/checkbox";
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Badge } from "@/shared/ui/badge";
import type { ColumnDef } from "@tanstack/react-table";
import type { ApiToken } from "@/entities/session";

const schema = z.object({
	name: z.string().trim().min(1),
	days: z.number().int().min(1).max(3650),
	scopes: z.array(z.string()).min(1),
});

type FormValues = z.infer<typeof schema>;

export function AccountPage() {
	const { t, i18n } = useTranslation();
	const queryClient = useQueryClient();
	const { data: tokens = [], isPending, error } = useQuery(apiTokensQuery());
	const [issued, setIssued] = useState<IssuedToken | null>(null);
	const form = useForm<FormValues>({
		resolver: zodResolver(schema),
		defaultValues: { name: "", days: 90, scopes: ["org:read", "project:read", "event:read"] },
	});

	const create = useMutation({
		mutationFn: (values: FormValues) =>
			sessionApi.createToken(values.name, values.scopes as ApiTokenScope[], values.days),
		onSuccess: (token) => {
			setIssued(token);
			form.reset({ name: "", days: 90, scopes: form.getValues("scopes") });
			void queryClient.invalidateQueries({ queryKey: sessionKeys.tokens });
		},
	});

	const revoke = useMutation({
		mutationFn: (id: number) => sessionApi.revokeToken(id),
		onSuccess: () => queryClient.invalidateQueries({ queryKey: sessionKeys.tokens }),
	});

	const columns: ColumnDef<ApiToken, unknown>[] = [
		{ accessorKey: "name", header: t("account.tokens.name") },
		{
			accessorKey: "scopes",
			header: t("account.tokens.scopes"),
			cell: ({ row }) => (
				<div className="flex flex-wrap gap-1">
					{row.original.scopes.map((scope) => (
						<Badge key={scope} variant="secondary">
							{scope}
						</Badge>
					))}
				</div>
			),
		},
		{
			accessorKey: "last_used_at",
			header: t("account.tokens.lastUsed"),
			cell: ({ row }) => <RelativeTime value={row.original.last_used_at} />,
		},
		{
			accessorKey: "expires_at",
			header: t("security.expiration"),
			cell: ({ row }) => row.original.expires_at && Date.parse(row.original.expires_at) < Date.now()
				? t("security.expired")
				: <RelativeTime value={row.original.expires_at} />,
		},
		{
			id: "actions",
			header: "",
			cell: ({ row }) => (
				<ConfirmDialog
					trigger={<Button variant="outline" size="sm">{t("account.tokens.revoke")}</Button>}
					title={t("account.tokens.revokeTitle", { name: row.original.name })}
					description={t("account.tokens.revokeDescription")}
					confirmLabel={t("account.tokens.revoke")}
					pending={revoke.isPending}
					onConfirm={() => revoke.mutateAsync(row.original.id)}
				/>
			),
		},
	];

	return (
		<div className="space-y-6">
			<PageHeader title={t("account.title")} description={t("account.description")} />
			<div className="grid gap-6 xl:grid-cols-[1fr_22rem]">
				<div className="min-w-0 space-y-6">
					<SecurityCard />
					<SsoCard />
					<Card>
						<CardHeader>
							<CardTitle>{t("account.tokens.title")}</CardTitle>
							<CardDescription>{t("account.tokens.description")}</CardDescription>
						</CardHeader>
						<CardContent className="space-y-4">
							<ErrorAlert error={error} />
							<DataTable
								columns={columns}
								data={tokens.map((token) => ({ ...token, id: token.id }))}
								isLoading={isPending}
								error={error}
								emptyMessage={t("account.tokens.empty")}
							/>
						</CardContent>
					</Card>
				</div>
				<div className="space-y-6">
					<Card>
						<CardHeader>
							<CardTitle>{t("account.tokens.create")}</CardTitle>
						</CardHeader>
						<CardContent>
							<form id="create-token" className="space-y-4" onSubmit={form.handleSubmit((values) => create.mutate(values))}>
								<FieldGroup>
									<Field>
										<FieldLabel htmlFor="token-name">{t("account.tokens.name")}</FieldLabel>
										<Input id="token-name" aria-invalid={Boolean(form.formState.errors.name)} {...form.register("name")} />
										{form.formState.errors.name && <FieldError>{t("common.required")}</FieldError>}
									</Field>
									<Field>
										<FieldLabel htmlFor="token-days">{t("security.days")}</FieldLabel>
										<Input id="token-days" type="number" min={1} max={3650} {...form.register("days", { valueAsNumber: true })} />
										{form.formState.errors.days && <FieldError>{t("common.invalidValue")}</FieldError>}
									</Field>
									<Field>
										<FieldLabel>{t("account.tokens.scopes")}</FieldLabel>
										<FieldDescription>{t("account.tokens.scopesHelp")}</FieldDescription>
										<Controller
											control={form.control}
											name="scopes"
											render={({ field }) => (
												<div className="grid grid-cols-2 gap-2">
													{apiTokenScopes.map((scope) => (
														<label key={scope} className="flex items-center gap-2 text-sm">
															<Checkbox
																checked={field.value.includes(scope)}
																onCheckedChange={(checked) =>
																	field.onChange(
																		checked
																			? [...field.value, scope]
																			: field.value.filter((item) => item !== scope)
																	)
																}
															/>
															{scope}
														</label>
													))}
												</div>
											)}
										/>
									</Field>
								</FieldGroup>
								{form.formState.errors.scopes && <FieldError>{t("common.required")}</FieldError>}
								<ErrorAlert error={create.error} />
								<Button type="submit" className="w-full" disabled={create.isPending}>
									{t("account.tokens.create")}
								</Button>
							</form>
							{issued && (
								<div className="mt-4 space-y-2 rounded-lg border p-3">
									<p className="text-sm font-medium">{t("account.tokens.issued")}</p>
									<p className="text-xs text-muted-foreground">{t("account.tokens.issuedHint")}</p>
									<code className="block break-all rounded bg-muted p-2 text-xs">{issued.token}</code>
									<CopyButton value={issued.token} />
								</div>
							)}
						</CardContent>
					</Card>
					<Card>
						<CardHeader>
							<CardTitle>{t("account.language")}</CardTitle>
						</CardHeader>
						<CardContent className="flex flex-wrap gap-2">
							{supportedLanguages.map((language) => (
								<Button
									key={language}
									variant={i18n.resolvedLanguage === language ? "default" : "outline"}
									onClick={() => void i18next.changeLanguage(language)}
								>
									{languageNames[language]}
								</Button>
							))}
						</CardContent>
					</Card>
				</div>
			</div>
		</div>
	);
}
