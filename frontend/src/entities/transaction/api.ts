import { queryOptions } from "@tanstack/react-query";
import { apiClient } from "@/shared/api/client";
import { unwrap, unwrapPage } from "@/shared/api/unwrap";
import type { StatsPeriod } from "@/entities/dashboard/types";

type TraceScope = "organization" | "project";

export const transactionKeys = {
	list: (org: string, project: string, period: StatsPeriod, name?: string, cursor?: string) => ["transactions", org, project, "list", period, name, cursor] as const,
	summary: (org: string, project: string, period: StatsPeriod) =>
		["transactions", org, project, "summary", period] as const,
	detail: (org: string, project: string, id: string) =>
		["transactions", org, project, id] as const,
	trace: (org: string, project: string, traceId: string, scope: TraceScope = "project") =>
		["traces", org, project, traceId, scope] as const,
};

export const transactionsQuery = (org: string, project: string, period: StatsPeriod, name?: string, cursor?: string) =>
	queryOptions({
		queryKey: transactionKeys.list(org, project, period, name, cursor),
		queryFn: ({ signal }) =>
			unwrapPage(
				apiClient.GET("/api/0/projects/{org}/{project}/transactions/", {
					params: { path: { org, project }, query: { limit: 50, period, name, cursor } }, signal,
				})
			),
	});

export const transactionSummaryQuery = (org: string, project: string, period: StatsPeriod) =>
	queryOptions({
		queryKey: transactionKeys.summary(org, project, period),
		queryFn: () =>
			unwrap(
				apiClient.GET("/api/0/projects/{org}/{project}/transactions/summary/", {
					params: { path: { org, project }, query: { period } },
				})
			),
	});

export const transactionQuery = (org: string, project: string, id: string) =>
	queryOptions({
		queryKey: transactionKeys.detail(org, project, id),
		queryFn: () =>
			unwrap(
				apiClient.GET("/api/0/projects/{org}/{project}/transactions/{transaction_id}/", {
					params: { path: { org, project, transaction_id: id } },
				})
			),
	});

export const traceQuery = (org: string, project: string, traceId: string, scope: TraceScope = "project") =>
	queryOptions({
		queryKey: transactionKeys.trace(org, project, traceId, scope),
		queryFn: ({ signal }) =>
			unwrap(
				apiClient.GET("/api/0/projects/{org}/{project}/traces/{trace_id}/", {
					params: { path: { org, project, trace_id: traceId }, query: { scope } }, signal,
				})
			),
	});
