import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { Controller, useForm } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router";
import { z } from "zod";
import { membersQuery } from "@/entities/organization";
import { ownershipMatchers, ownershipQuery, projectApi, projectKeys, type Ownership } from "@/entities/project";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { OptionPicker } from "@/components/option-picker";
import { DataTable } from "@/components/data-table";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { StatusBadge } from "@/components/status-badge";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { CodeownersImport } from "./codeowners-import";
import { Button } from "@/shared/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/shared/ui/dialog";
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/shared/ui/select";

const schema = z.object({
	matcher: z.enum(ownershipMatchers),
	pattern: z.string().trim().min(1),
	assignee: z.string(),
});
type FormValues = z.infer<typeof schema>;

export function ProjectOwnershipPage() {
	const { org = "", project = "" } = useParams();
	const { t } = useTranslation();
	const queryClient = useQueryClient();
	const [open, setOpen] = useState(false);
	const rules = useQuery(ownershipQuery(org, project));
	const members = useQuery(membersQuery(org));
	const teams = useQuery({
		queryKey: [...projectKeys.detail(org, project), "teams"],
		queryFn: () => unwrap(apiClient.GET("/api/0/projects/{org}/{project}/teams/", {
			params: { path: { org, project } },
		})),
	});
	const choices = [
		...(teams.data?.teams ?? []).map((team) => ({
			value: `team:${team.id}`,
			label: t("projects.ownership.team", { name: `${team.name} (#${team.slug})` }),
		})),
		...(members.data ?? []).map((member) => ({ value: String(member.id), label: member.email })),
	];
	const labels = new Map(choices.map(({ value, label }) => [value, label]));
	function ownerLabel(rule: Pick<Ownership, "assignee_team_id" | "assignee_user_id">) {
		const team = rule.assignee_team_id;
		if (team != null) return labels.get(`team:${team}`) ?? t("projects.ownership.team", { name: `#${team}` });
		return labels.get(String(rule.assignee_user_id)) ?? `#${rule.assignee_user_id}`;
	}
	const choicesError = members.error ?? teams.error;
	const choicesHint = members.isPending || teams.isPending ? t("common.loading")
		: !choices.length ? t("projects.ownership.noOwners")
		: teams.data?.teams.length === 0 ? t("projects.ownership.noTeams") : null;
	const form = useForm<FormValues>({
		resolver: zodResolver(schema),
		defaultValues: { matcher: "path", pattern: "", assignee: "" },
	});
	const invalidate = () => queryClient.invalidateQueries({ queryKey: projectKeys.ownership(org, project) });

	const create = useMutation({
		mutationFn: (values: FormValues) =>
			projectApi.createOwnership(org, project, {
				matcher: values.matcher,
				pattern: values.pattern,
				...(values.assignee.startsWith("team:")
					? { assignee_team_id: Number(values.assignee.slice(5)) }
					: { assignee_user_id: Number(values.assignee) }),
				is_active: true,
			}),
		onSuccess: async () => {
			await invalidate();
			setOpen(false);
			form.reset();
		},
	});
	const remove = useMutation({
		mutationFn: (ruleId: number) => projectApi.removeOwnership(org, project, ruleId),
		onSuccess: invalidate,
	});

	const matcherLabel = (rule: Ownership) => t(`projects.ownership.matchers.${rule.matcher}`, { defaultValue: rule.matcher });
	const status = (rule: Ownership) => rule.is_active
		? <StatusBadge tone="success">{t("projects.active")}</StatusBadge>
		: <StatusBadge>{t("projects.inactive")}</StatusBadge>;
	const columns: ColumnDef<Ownership, unknown>[] = [
		{ accessorKey: "matcher", header: t("projects.ownership.matcher"), cell: ({ row }) => matcherLabel(row.original) },
		{
			accessorKey: "pattern",
			header: t("projects.ownership.pattern"),
			cell: ({ row: { original: rule } }) => (
				<div className="space-y-1 whitespace-normal [overflow-wrap:anywhere]">
					<div className="text-muted-foreground sm:hidden">{matcherLabel(rule)}</div>
					<div className="font-mono text-xs">{rule.pattern}</div>
					{rule.source && <div className="text-xs text-muted-foreground">{rule.source}</div>}
					<div className="sm:hidden">{ownerLabel(rule)}</div>
					<div className="sm:hidden">{status(rule)}</div>
				</div>
			),
		},
		{ id: "assignee", header: t("projects.ownership.assignee"), cell: ({ row }) => (
			<span className="whitespace-normal [overflow-wrap:anywhere]">{ownerLabel(row.original)}</span>
		) },
		{
			accessorKey: "is_active",
			header: t("projects.ownership.status"),
			cell: ({ row }) => status(row.original),
		},
		{
			id: "actions",
			meta: { className: "max-sm:w-28" },
			header: "",
			cell: ({ row }) => (
				<ConfirmDialog
					trigger={<Button variant="destructive" size="sm">{t("common.delete")}</Button>}
					title={t("projects.ownership.removeTitle")}
					description={`${row.original.pattern} · ${ownerLabel(row.original)}`}
					pending={remove.isPending}
					onConfirm={() => remove.mutateAsync(row.original.id)}
				/>
			),
		},
	];

	return (
		<div className="space-y-6">
			<PageHeader
				title={t("projects.ownership.title")}
				description={t("projects.ownership.description")}
				actions={
					<Dialog open={open} onOpenChange={(next) => {
						if (create.isPending) return;
						create.reset();
						setOpen(next);
					}}>
						<DialogTrigger asChild>
							<Button>{t("projects.ownership.create")}</Button>
						</DialogTrigger>
						<DialogContent className="max-h-[90dvh] overflow-y-auto">
							<DialogHeader>
								<DialogTitle>{t("projects.ownership.create")}</DialogTitle>
								<DialogDescription>{t("projects.ownership.createDescription")}</DialogDescription>
							</DialogHeader>
							<form id="create-ownership" className="space-y-4" onSubmit={form.handleSubmit((values) => {
									if (!labels.has(values.assignee)) {
										form.setError("assignee", { message: t("projects.ownership.pickOwner") });
										return;
									}
									create.mutate(values);
								})}>
								<FieldGroup>
									<Field>
										<FieldLabel>{t("projects.ownership.matcher")}</FieldLabel>
										<Controller
											control={form.control}
											name="matcher"
											render={({ field }) => (
												<Select value={field.value} onValueChange={field.onChange}>
													<SelectTrigger className="w-full">
														<SelectValue />
													</SelectTrigger>
													<SelectContent>
														{ownershipMatchers.map((matcher) => (
															<SelectItem key={matcher} value={matcher}>
																{t(`projects.ownership.matchers.${matcher}`)}
															</SelectItem>
														))}
													</SelectContent>
												</Select>
											)}
										/>
									</Field>
									<Field>
										<FieldLabel htmlFor="ownership-pattern">{t("projects.ownership.pattern")}</FieldLabel>
										<Input id="ownership-pattern" maxLength={500} placeholder="src/checkout/*" {...form.register("pattern")} />
										<FieldDescription>{t("projects.ownership.matcherHint")}</FieldDescription>
										{form.formState.errors.pattern && <FieldError>{t("common.invalidValue")}</FieldError>}
									</Field>
									<Field>
										<FieldLabel>{t("projects.ownership.assignee")}</FieldLabel>
										<Controller
											control={form.control}
											name="assignee"
											render={({ field }) => (
												<OptionPicker
													label={t("projects.ownership.assignee")}
													placeholder={t("projects.ownership.pickOwner")}
													items={choices}
													values={field.value ? [field.value] : []}
													onChange={([id]) => field.onChange(id)}
													allowClear={false}
													disabled={!choices.length || create.isPending}
												/>
											)}
										/>
									</Field>
								</FieldGroup>
								<FieldError errors={[form.formState.errors.assignee]} />
								{choicesHint && <FieldDescription>{choicesHint}</FieldDescription>}
								<ErrorAlert error={choicesError} />
								<ErrorAlert error={create.error} />
							</form>
							<DialogFooter>
								<Button type="submit" form="create-ownership" disabled={!choices.length || create.isPending}>
									{t("common.create")}
								</Button>
							</DialogFooter>
						</DialogContent>
					</Dialog>
				}
			/>
			{choicesError && (
				<div className="space-y-2">
					<ErrorAlert error={choicesError} />
					<Button variant="outline" onClick={() => {
						if (teams.error) void teams.refetch();
						if (members.error) void members.refetch();
					}}>{t("common.retry")}</Button>
				</div>
			)}
			<CodeownersImport org={org} project={project} choices={choices} ownerLabel={ownerLabel} onApplied={invalidate} />
			<DataTable
				columns={columns}
				data={rules.data ?? []}
				mobileHiddenColumns={["matcher", "assignee", "is_active"]}
				error={rules.error}
				onRetry={() => void rules.refetch()}
				isLoading={rules.isPending}
				emptyMessage={t("projects.ownership.empty")}
			/>
		</div>
	);
}
