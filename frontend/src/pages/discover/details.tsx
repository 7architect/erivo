import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { ErrorAlert } from "@/components/error-alert";
import { JsonView } from "@/components/json-view";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { Button } from "@/shared/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/shared/ui/sheet";
import { Skeleton } from "@/shared/ui/skeleton";
import type { Dataset, Scope } from "./api";

export function Details({ scope, dataset, id, onClose }: { scope: Scope; dataset: Dataset; id: string; onClose: () => void }) {
	const { t } = useTranslation();
	const [showPayload, setShowPayload] = useState(false);
	const [opener] = useState(() => document.activeElement);
	const detail = useQuery({
		queryKey: ["discover", scope, dataset, id],
		queryFn: ({ signal }) => unwrap(apiClient.GET("/api/0/projects/{org}/{project}/discover/details/{dataset}/{item_id}/", {
			params: { path: { ...scope, dataset, item_id: id } }, signal,
		})),
	});
	const payload = useQuery({
		queryKey: ["discover", scope, "payload", id],
		enabled: showPayload && dataset === "events" && !!detail.data?.payload_available,
		queryFn: ({ signal }) => unwrap(apiClient.GET("/api/0/projects/{org}/{project}/events/{event_id}/", {
			params: { path: { ...scope, event_id: id } }, signal,
		})),
	});
	const issue = detail.data?.values.issue_id;
	const trace = detail.data?.values.trace_id;
	const project = `/o/${scope.org}/p/${scope.project}`;
	return <Sheet open onOpenChange={(open) => { if (!open) onClose(); }}>
		<SheetContent className="w-full gap-0 overflow-y-auto sm:max-w-2xl" onCloseAutoFocus={(event) => {
			if (opener instanceof HTMLElement && opener.isConnected) {
				event.preventDefault();
				opener.focus();
			}
		}}>
			<SheetHeader>
				<SheetTitle>{t(`discover.${dataset}`)}</SheetTitle>
				<SheetDescription className="font-mono break-all">{id}</SheetDescription>
			</SheetHeader>
			<div className="min-w-0 space-y-4 p-4 pt-0">
				{detail.isPending ? <Skeleton className="h-48" /> : detail.error ? <>
					<ErrorAlert error={detail.error} /><Button onClick={() => void detail.refetch()}>{t("discover.retry")}</Button>
				</> : <>
					<div className="flex flex-wrap gap-2 empty:hidden">
						{dataset === "events" && typeof issue === "number" && <Button asChild variant="outline">
							<Link to={`/o/${scope.org}/issues/${issue}${detail.data.payload_available ? `?event=${encodeURIComponent(id)}` : ""}`}>{t("nav.openIssue", { id: issue })}</Link>
						</Button>}
						{dataset === "transactions" && <Button asChild variant="outline">
							<Link to={`${project}/transactions/${encodeURIComponent(id)}`}>{t("discover.transaction")}</Link>
						</Button>}
						{typeof trace === "string" && trace && <Button asChild variant="outline">
							<Link to={`${project}/traces/${encodeURIComponent(trace)}`}>{t("transactions.viewTrace")}</Link>
						</Button>}
					</div>
					<JsonView title={t("discover.details")} value={detail.data.values} />
					<JsonView title={t("discover.dimensions")} value={detail.data.dimensions} />
					{dataset === "events" && (!detail.data.payload_available ? <p className="text-sm text-muted-foreground">{t("discover.unavailable")}</p>
						: !showPayload ? <Button variant="outline" onClick={() => setShowPayload(true)}>{t("discover.payload")}</Button>
						: payload.isPending ? <Skeleton className="h-32" /> : payload.error ? <>
							<ErrorAlert error={payload.error} /><Button onClick={() => void payload.refetch()}>{t("discover.retry")}</Button>
						</> : <JsonView title={t("discover.payload")} value={payload.data} />)}
				</>}
			</div>
		</SheetContent>
	</Sheet>;
}
