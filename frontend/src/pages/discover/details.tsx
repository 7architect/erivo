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
	return <Sheet open onOpenChange={(open) => { if (!open) onClose(); }}>
		<SheetContent className="w-full gap-0 overflow-y-auto sm:max-w-2xl">
			<SheetHeader>
				<SheetTitle>{t(`discover.${dataset}`)}</SheetTitle>
				<SheetDescription className="font-mono break-all">{id}</SheetDescription>
			</SheetHeader>
			<div className="min-w-0 space-y-4 p-4 pt-0">
				{detail.isPending ? <Skeleton className="h-48" /> : detail.error ? <>
					<ErrorAlert error={detail.error} /><Button onClick={() => void detail.refetch()}>{t("discover.retry")}</Button>
				</> : <>
					{dataset === "transactions" && <Button asChild variant="outline"><Link to={`/o/${scope.org}/p/${scope.project}/transactions/${encodeURIComponent(id)}`}>{t("discover.transaction")}</Link></Button>}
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
