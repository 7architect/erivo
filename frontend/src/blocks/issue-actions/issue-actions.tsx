import { AltArrowDownIcon } from "@solar-icons/react/linear/alt-arrow-down";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { issueApi, issueKeys, type Issue, type IssueStatus, type IssueUpdate } from "@/entities/issue";
import { membersQuery } from "@/entities/organization";
import { Combobox, ComboboxContent, ComboboxEmpty, ComboboxInput, ComboboxItem, ComboboxList } from "@/shared/ui/combobox";
import { ErrorAlert } from "@/components/error-alert";
import { StatusBadge } from "@/components/status-badge";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { ButtonGroup } from "@/shared/ui/button-group";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/shared/ui/dropdown-menu";
import { Button } from "@/shared/ui/button";


export function useInvalidateIssues(org: string) {
	const queryClient = useQueryClient();
	return () => queryClient.invalidateQueries({ queryKey: ["issues", org] });
}

const ignoreDurations = [
	{ hours: 1, label: "issues.triage.hour" },
	{ hours: 24, label: "issues.triage.day" },
	{ hours: 168, label: "issues.triage.week" },
] as const;

export function IssueStatusButtons({
	org,
	issueId,
	status,
	metadata,
}: {
	org: string;
	issueId: string;
	status: IssueStatus;
	metadata: Issue["metadata"];
}) {
	const { t } = useTranslation();
	const format = useFormatters();
	const invalidate = useInvalidateIssues(org);
	const { mutate, isPending, error } = useMutation({
		mutationFn: (update: IssueUpdate) => issueApi.update(org, issueId, update),
		onSuccess: invalidate,
	});
	const details = metadata.statusDetails as { resolveInNextRelease?: boolean; ignoreUntil?: string } | undefined;
	const nextRelease = status === "resolved" && details?.resolveInNextRelease === true;
	const until = status === "ignored" && details?.ignoreUntil;

	return (
		<div className="min-w-0 space-y-2">
			<div className="flex flex-wrap items-center gap-2">
				<div role="status" className="flex flex-wrap items-center gap-2 text-sm">
					<StatusBadge tone={status === "resolved" ? "success" : "neutral"}>
						{t(`issues.inbox.status.${status}`)}
					</StatusBadge>
					{nextRelease && t("issues.triage.nextRelease")}
					{until && <time dateTime={until}>{t("issues.triage.until", { date: format.dateTime(until) })}</time>}
				</div>
				{status !== "unresolved" && (
					<Button size="sm" variant="outline" disabled={isPending} onClick={() => mutate({ status: "unresolved" })}>
						{t("issues.inbox.reopen")}
					</Button>
				)}
				<ButtonGroup aria-label={t("issues.inbox.resolve")}>
					<Button size="sm" variant="outline" disabled={isPending || (status === "resolved" && !nextRelease)}
						onClick={() => mutate({ status: "resolved" })}>
						{t("issues.triage.resolveNow")}
					</Button>
					{!nextRelease && (
						<DropdownMenu>
							<DropdownMenuTrigger asChild>
								<Button size="icon-sm" variant="outline" disabled={isPending} aria-label={t("issues.triage.resolveOptions")}>
									<AltArrowDownIcon aria-hidden />
								</Button>
							</DropdownMenuTrigger>
							<DropdownMenuContent className="w-72 max-w-[calc(100vw-1rem)]">
								<DropdownMenuItem className="flex-col items-start" onSelect={() => mutate({ status: "resolved", resolveInNextRelease: true })}>
									{t("issues.triage.nextRelease")}
									<span className="text-xs text-muted-foreground">{t("issues.triage.releaseHint")}</span>
								</DropdownMenuItem>
							</DropdownMenuContent>
						</DropdownMenu>
					)}
				</ButtonGroup>
				<DropdownMenu>
					<DropdownMenuTrigger asChild>
						<Button size="sm" variant="outline" disabled={isPending}>
							{t("issues.inbox.ignore")} <AltArrowDownIcon aria-hidden />
						</Button>
					</DropdownMenuTrigger>
					<DropdownMenuContent className="w-60 max-w-[calc(100vw-1rem)]">
						<DropdownMenuItem disabled={status === "ignored" && !until} onSelect={() => mutate({ status: "ignored" })}>
							{t("issues.triage.indefinitely")}
						</DropdownMenuItem>
						<DropdownMenuSeparator />
						{ignoreDurations.map(({ hours, label }) => (
							<DropdownMenuItem key={hours} onSelect={() => mutate({
								status: "ignored",
								ignoreUntil: new Date(Date.now() + hours * 3_600_000).toISOString(),
							})}>
								{t(label)}
							</DropdownMenuItem>
						))}
						<p className="p-1.5 text-xs text-muted-foreground">{t("issues.triage.ignoreHint")}</p>
					</DropdownMenuContent>
				</DropdownMenu>
			</div>
			{(nextRelease || until) && (
				<p className="max-w-prose text-xs text-muted-foreground">
					{t(nextRelease ? "issues.triage.releaseHint" : "issues.triage.ignoreHint")}
				</p>
			)}
			<ErrorAlert error={error} />
		</div>
	);
}

export function IssueAssigneeSelect({
	org,
	issueId,
	assignedTo,
}: {
	org: string;
	issueId: string;
	assignedTo: string | null | undefined;
}) {
	const { t } = useTranslation();
	const { data: members = [], error } = useQuery(membersQuery(org));
	const invalidate = useInvalidateIssues(org);
	const queryClient = useQueryClient();
	const mutation = useMutation({
		mutationFn: (value: string) =>
			issueApi.update(org, issueId, { assignedTo: value === "none" ? null : value }),
		onSuccess: async () => {
			await invalidate();
			await queryClient.invalidateQueries({ queryKey: issueKeys.detail(org, issueId) });
		},
	});

	const current = assignedTo ? `user:${assignedTo.replace(/^user:/, "")}` : "none";
	const items = [
		{ value: "none", label: t("issues.unassigned") },
		...members.map((member) => ({ value: `user:${member.id}`, label: member.email })),
	];
	const value = items.find((item) => item.value === current) ?? { value: current, label: assignedTo ?? t("issues.unassigned") };

	return (
		<div className="flex min-w-0 items-center gap-2">
			<Combobox items={items} value={value} itemToStringLabel={(item) => item.label} isItemEqualToValue={(item, value) => item.value === value.value}
				onValueChange={(item) => { if (item) mutation.mutate(item.value); }} disabled={mutation.isPending}
			>
				<ComboboxInput aria-label={t("issues.columns.assignee")} placeholder={t("issues.columns.assignee")} className="w-56 max-w-full" />
				<ComboboxContent>
					<ComboboxEmpty>{t("common.noResults")}</ComboboxEmpty>
					<ComboboxList>{(item: { value: string; label: string }) => <ComboboxItem key={item.value} value={item}>{item.label}</ComboboxItem>}</ComboboxList>
				</ComboboxContent>
			</Combobox>
			<ErrorAlert error={mutation.error ?? error} />
		</div>
	);
}
