import type { ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router";
import { ErrorAlert } from "@/components/error-alert";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Skeleton } from "@/shared/ui/skeleton";

export function AnalysisPanel({ title, icon, query, action, children }: {
	title: string;
	icon: ReactNode;
	query: Pick<UseQueryResult, "isPending" | "error" | "refetch">;
	action?: ReactNode;
	children: ReactNode;
}) {
	const { t } = useTranslation();
	return (
		<Card className="min-w-0 wrap-anywhere">
			<CardHeader className="flex flex-wrap items-center justify-between gap-2">
				<CardTitle><h3 className="flex items-center gap-2 [&>svg]:size-4 [&>svg]:shrink-0">{icon}{title}</h3></CardTitle>
				{action}
			</CardHeader>
			<CardContent className="space-y-3">
				{query.isPending && <Skeleton className="h-16" />}
				{query.error && <>
					<ErrorAlert error={query.error} />
					<Button size="sm" variant="outline" onClick={() => query.refetch()}>{t("common.retry")}</Button>
				</>}
				{children}
			</CardContent>
		</Card>
	);
}

export function EventLink({ id }: { id: string }) {
	const { t } = useTranslation();
	const { state } = useLocation();
	return (
		<Link className="underline underline-offset-2" to={`?event=${id.replaceAll("-", "")}`} state={state}>
			{t("analysis.event", { id: id.slice(0, 8) })}
		</Link>
	);
}
