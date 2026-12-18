import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { useInvalidateIssues } from "@/blocks/issue-actions";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { CopyButton } from "@/components/copy-button";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { issueKeys } from "@/entities/issue";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { ApiError, unwrap } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Alert, AlertDescription, AlertTitle } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { Skeleton } from "@/shared/ui/skeleton";
import { useIssueFilters } from "./use-issue-filters";

type UnmergeInput = components["schemas"]["UnmergeIn"];

export function IssueFingerprints({ issueId }: { issueId: number }) {
	const { org = "" } = useParams();
	const { t } = useTranslation();
	const queryClient = useQueryClient();
	const invalidate = useInvalidateIssues(org);
	const params = { path: { org, issue_id: issueId } };
	const query = useQuery({
		queryKey: [...issueKeys.detail(org, String(issueId)), "fingerprints"],
		queryFn: ({ signal }) => unwrap(apiClient.GET(
			"/api/0/organizations/{org}/issues/{issue_id}/fingerprints/", { params, signal }
		)),
	});
	const split = useMutation({
		mutationFn: (body: UnmergeInput) => unwrap(apiClient.POST(
			"/api/0/organizations/{org}/issues/{issue_id}/fingerprints/unmerge/", { params, body }
		)),
		onSuccess: () => Promise.all([
			invalidate(),
			queryClient.invalidateQueries({ queryKey: ["issues", String(issueId)] }),
		]),
	});
	const conflict = split.error instanceof ApiError && split.error.status === 409 ? split.error : null;

	async function unmerge(body: UnmergeInput) {
		try {
			await split.mutateAsync(body);
		} catch (error) {
			if (error instanceof ApiError && error.status === 409) {
				await query.refetch();
				return;
			}
			if (error instanceof ApiError && error.status === 403) throw new Error(t("fingerprints.denied"));
			throw new Error(t("fingerprints.failed"));
		}
	}

	const rows = query.data?.fingerprints ?? [];
	const reason = query.data?.unavailableReason;
	return (
		<Card className="min-w-0">
			<CardHeader>
				<CardTitle>{t("fingerprints.title")}</CardTitle>
				<CardDescription className="max-w-prose">{t("fingerprints.help")}</CardDescription>
			</CardHeader>
			<CardContent className="min-w-0 space-y-3">
				{split.data && (
					<Alert role="status">
						<AlertTitle>
							{t("fingerprints.success")} <Link to={`/o/${org}/issues/${split.data.issueId}`}>
								{t("fingerprints.open", { id: split.data.issueId })}
							</Link>
						</AlertTitle>
					</Alert>
				)}
				{conflict && <ErrorAlert error={conflict.code === "unmerge_busy" ? t("fingerprints.busy") : t("fingerprints.conflict")} />}
				{query.isPending ? (
					<Skeleton className="h-24" role="status" aria-label={t("common.loading")} />
				) : query.isError ? (
					<>
						<ErrorAlert error={query.error} title={t("fingerprints.loadFailed")} />
						<Button variant="outline" disabled={query.isFetching} onClick={() => query.refetch()}>
							{t("common.retry")}
						</Button>
					</>
				) : !rows.length ? (
					<EmptyState title={t("fingerprints.empty")} />
				) : (
					<>
						{reason && (
							<Alert role="note" className="bg-muted/40">
								<AlertDescription>
									{reason === "single_fingerprint" ? t("fingerprints.single") : t("fingerprints.incomplete")}
								</AlertDescription>
							</Alert>
						)}
						<ul className="divide-y">
							{rows.map((row) => (
								<FingerprintRow
									key={row.fingerprint}
									row={row}
									pending={split.isPending}
									onSplit={reason ? undefined : unmerge}
								/>
							))}
						</ul>
					</>
				)}
			</CardContent>
		</Card>
	);
}

function FingerprintRow({ row, pending, onSplit }: {
	row: components["schemas"]["FingerprintOut"];
	pending: boolean;
	onSplit?: (body: UnmergeInput) => Promise<void>;
}) {
	const { t } = useTranslation();
	const format = useFormatters();
	const { apply } = useIssueFilters();
	const { fingerprint, revision, latestEventId, timesSeen, strategies } = row;
	const unknown = t("fingerprints.strategy.unknown");

	return (
		<li className="flex flex-col gap-3 py-4 last:pb-0 lg:flex-row lg:items-center lg:justify-between">
			<div className="min-w-0 space-y-2">
				<h3 className="font-medium">
					{strategies.length ? strategies.map((strategy) => t(`fingerprints.strategy.${strategy}`, unknown)).join(" · ") : unknown}
				</h3>
				<div className="flex items-center gap-2">
					<code className="select-all text-xs break-all">{fingerprint}</code>
					<CopyButton value={fingerprint} />
				</div>
				<div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
					<span>{t("fingerprints.events")} <strong className="text-foreground tabular-nums">{format.number(timesSeen)}</strong></span>
					{latestEventId ? (
						<Button
							variant="link" size="xs" className="h-auto max-w-full p-0 text-left whitespace-normal"
							onClick={() => apply({ event: latestEventId, tab: null, compare: null })}
						>
							{t("fingerprints.latest")} <code>{latestEventId.slice(0, 8)}</code>
						</Button>
					) : t("fingerprints.noEvent")}
				</div>
			</div>
			{onSplit && (revision ? (
				<ConfirmDialog
					key={revision}
					trigger={<Button variant="outline" disabled={pending}>{t("fingerprints.split")}</Button>}
					title={t("fingerprints.confirm")}
					description={<>
						<code className="mb-2 block rounded-md bg-muted p-2 text-xs break-all text-foreground">{fingerprint}</code>
						{t("fingerprints.consequences")}
						<span className="mt-2 block">{t("fingerprints.usersNote")}</span>
					</>}
					confirmLabel={pending ? t("fingerprints.pending") : t("fingerprints.split")}
					pending={pending}
					onConfirm={() => onSplit({ fingerprint, revision })}
				/>
			) : <span className="text-xs text-muted-foreground">{t("fingerprints.unavailable")}</span>)}
		</li>
	);
}
