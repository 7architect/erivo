import { AltArrowRightIcon } from "@solar-icons/react/linear/alt-arrow-right";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { toast } from "sonner";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { organizationApi, organizationKeys, organizationQuery, type Organization } from "@/entities/organization";
import { asRecord } from "@/shared/lib/records";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/shared/ui/accordion";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { Field, FieldDescription, FieldError, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Item, ItemContent, ItemDescription, ItemTitle } from "@/shared/ui/item";
import { Skeleton } from "@/shared/ui/skeleton";
import { Spinner } from "@/shared/ui/spinner";
import { Textarea } from "@/shared/ui/textarea";

export function OrganizationSettingsPage() {
	const { org = "" } = useParams();
	const { t } = useTranslation();
	const { data, error, isPending, refetch } = useQuery(organizationQuery(org));
	const canEdit = data?.role === "manager" || data?.role === "owner";
	const links = [
		{ path: "members", title: t("nav.members"), hint: t("organization.settings.memberHint") },
		{ path: "teams", title: t("organization.settings.teamLink"), hint: t("organization.settings.teamHint") },
	];
	if (canEdit) links.push({ path: "audit", title: t("audit.title"), hint: t("organization.settings.auditHint") });
	if (canEdit) links.push({ path: "sso", title: t("organization.settings.ssoLink"), hint: t("organization.settings.ssoHint") });

	return (
		<div className="space-y-5">
			<PageHeader title={t("organization.settings.title")} description={data?.slug ?? org} />
			{isPending && <Skeleton className="h-64" aria-label={t("common.loading")} />}
			<ErrorAlert error={error} />
			{error && <Button variant="outline" onClick={() => refetch()}>{t("common.retry")}</Button>}
			{data && !error && (
				<div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1.6fr)_minmax(17rem,1fr)]">
					<SettingsForm key={data.id} org={org} organization={data} canEdit={canEdit} />
					<Card>
						<CardHeader>
							<CardTitle>{t("organization.settings.access")}</CardTitle>
							{data.role && <CardDescription>{t("organization.settings.role", { role: t(`roles.${data.role}`) })}</CardDescription>}
						</CardHeader>
						<CardContent className="divide-y">
							{links.map(({ path, title, hint }) => (
								<Item key={path} className="rounded-none border-0 px-0" asChild>
									<Link to={`/o/${org}/${path}`}>
										<ItemContent>
											<ItemTitle>{title}</ItemTitle>
											<ItemDescription className="line-clamp-none">{hint}</ItemDescription>
										</ItemContent>
										<AltArrowRightIcon aria-hidden className="size-4 text-muted-foreground" />
									</Link>
								</Item>
							))}
						</CardContent>
					</Card>
				</div>
			)}
		</div>
	);
}

function SettingsForm({ org, organization, canEdit }: { org: string; organization: Organization; canEdit: boolean }) {
	const { t } = useTranslation();
	const queryClient = useQueryClient();
	const [name, setName] = useState<string>();
	const [settings, setSettings] = useState<string>();
	const [invalidJson, setInvalidJson] = useState(false);
	const [section, setSection] = useState("");
	const currentJson = JSON.stringify(organization.settings, null, 2);
	const nameChanged = name !== undefined && name !== organization.name;
	const invalidName = nameChanged && !name.trim();
	const jsonChanged = settings !== undefined && settings !== currentJson;
	const dirty = nameChanged || jsonChanged;

	function reset() {
		setName(undefined);
		setSettings(undefined);
		setInvalidJson(false);
	}

	const save = useMutation({
		mutationFn: (body: Parameters<typeof organizationApi.update>[1]) => organizationApi.update(org, body),
		onSuccess: (value) => {
			// PUT returns the organization without the viewer's role.
			queryClient.setQueryData(organizationKeys.detail(org), { ...value, role: organization.role });
			reset();
			void queryClient.invalidateQueries({ queryKey: organizationKeys.all });
			toast.success(t("common.updated"));
		},
	});

	function submit() {
		if (!canEdit || !dirty || save.isPending || invalidName) return;
		let parsed: Record<string, unknown> | undefined;
		if (jsonChanged) {
			try {
				parsed = asRecord(JSON.parse(settings));
			} catch {
				parsed = undefined;
			}
			if (!parsed) {
				setInvalidJson(true);
				setSection("advanced");
				return;
			}
		}
		save.mutate({ name: nameChanged ? name.trim() : undefined, settings: parsed });
	}

	return (
		<section className="space-y-5">
			<header className="space-y-1">
				<h2 className="text-lg font-semibold tracking-tight">{t("organization.settings.general")}</h2>
				<p className="text-sm text-muted-foreground">{t(canEdit ? "organization.settings.description" : "organization.settings.readOnly")}</p>
			</header>
			<form className="space-y-4" onSubmit={(event) => { event.preventDefault(); submit(); }}>
				<Field data-invalid={invalidName}>
					<FieldLabel htmlFor="org-settings-name">{t("orgs.fields.name")}</FieldLabel>
					<Input
						id="org-settings-name" value={name ?? organization.name} maxLength={100}
						onChange={(event) => setName(event.target.value)} readOnly={!canEdit || save.isPending}
						aria-invalid={invalidName}
					/>
					{invalidName && <FieldError>{t("common.required")}</FieldError>}
				</Field>
				<Accordion type="single" collapsible value={section} onValueChange={setSection} className="border-y">
					<AccordionItem value="advanced">
						<AccordionTrigger>{t("organization.settings.advanced")}</AccordionTrigger>
						<AccordionContent>
							<Field data-invalid={invalidJson}>
								<FieldLabel htmlFor="org-settings-json">{t("organization.settings.json")}</FieldLabel>
								{canEdit && <FieldDescription>{t("organization.settings.jsonHint")}</FieldDescription>}
								<Textarea
									id="org-settings-json" className="min-h-36 font-mono text-xs" spellCheck={false}
									value={settings ?? currentJson} readOnly={!canEdit || save.isPending} aria-invalid={invalidJson}
									onChange={(event) => { setSettings(event.target.value); setInvalidJson(false); }}
								/>
								{invalidJson && <FieldError>{t("organization.settings.invalidJson")}</FieldError>}
							</Field>
						</AccordionContent>
					</AccordionItem>
				</Accordion>
				<ErrorAlert error={save.error} />
				{canEdit && (
					<div className="flex flex-wrap gap-2">
						<Button type="submit" disabled={!dirty || save.isPending || invalidName}>
							{save.isPending && <Spinner />}{t("common.save")}
						</Button>
						{(dirty || save.error) && (
							<Button type="button" variant="ghost" disabled={save.isPending} onClick={() => { reset(); save.reset(); }}>
								{t("common.cancel")}
							</Button>
						)}
					</div>
				)}
			</form>
		</section>
	);
}
