import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router";
import { z } from "zod";
import { CursorPagination } from "@/components/cursor-pagination";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { organizationKeys } from "@/entities/organization";
import { apiClient } from "@/shared/api/client";
import type { components } from "@/shared/api/schema";
import { ApiError, unwrapPage } from "@/shared/api/unwrap";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { useUrlFilters } from "@/shared/hooks/use-url-filters";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Card, CardContent } from "@/shared/ui/card";
import { Field, FieldError, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { NativeSelect, NativeSelectOption } from "@/shared/ui/native-select";
import { Skeleton } from "@/shared/ui/skeleton";
import { Spinner } from "@/shared/ui/spinner";

const events = [
	"organization.created",
	"organization.updated",
	"member.invited",
	"invitation.accepted",
	"member.role_updated",
	"member.removed",
	"team.created",
	"team.updated",
	"team.deleted",
	"team.member_added",
	"team.member_removed",
	"project.team_added",
	"project.team_removed",
	"project.privacy_updated",
	"project.created",
	"project.updated",
	"project.deleted",
	"key.created",
	"key.updated",
	"key.deleted",
	"ownership.created",
	"ownership.deleted",
	"alert.created",
	"alert.updated",
	"alert.deleted",
] satisfies components["schemas"]["AuditEvent"][];

// Dates in the URL are local calendar days. Include the whole final day, even across DST.
function dayBoundary(day: string, end = false) {
	if (!day || !z.iso.date().safeParse(day).success) return undefined;
	const date = new Date(`${day}T${end ? "23:59:59" : "00:00:00"}`).toISOString();
	return end ? date.replace(".000Z", ".999999Z") : date;
}

export function AuditPage() {
	const { org = "" } = useParams();
	const { t } = useTranslation();
	const { params, apply, cursorHref } = useUrlFilters();
	const event = events.find((value) => value === params.get("event"));
	const actor = params.get("actor") || "";
	const from = params.get("from") || "";
	const to = params.get("to") || "";
	const cursor = params.get("cursor") || undefined;
	const start = dayBoundary(from);
	const end = dayBoundary(to, true);
	const invalid = Boolean(
		(params.has("event") && !event) ||
		(from && !start) || (to && !end) || (from && to && from > to) ||
		(actor && (!/^[1-9]\d*$/.test(actor) || !Number.isSafeInteger(Number(actor))))
	);
	const query = { event, actor: actor ? Number(actor) : undefined, start, end, cursor };
	const { data, error, isFetching, refetch } = useQuery({
		queryKey: [...organizationKeys.detail(org), "audit", query],
		enabled: !invalid,
		queryFn: async ({ signal }) => {
			const result = await apiClient.GET("/api/0/organizations/{org}/audit-logs/", {
				params: { path: { org }, query }, signal,
			});
			const page = await unwrapPage(Promise.resolve({ ...result, data: result.data?.rows }));
			return { ...page, options: result.data?.options ?? [] };
		},
	});
	const denied = !invalid && error instanceof ApiError && error.status === 403;
	const filtered = Boolean(invalid || event || actor || from || to || cursor);
	const options = data?.options ?? events;

	return (
		<div className="space-y-5">
			<PageHeader title={t("audit.title")} description={t("audit.description")} />
			{denied ? <EmptyState title={t("audit.denied")} /> : (
				<Card>
					<CardContent className="@container">
						<form
							key={`${org}?${params}`}
							className="grid items-end gap-3 @lg:grid-cols-2 @5xl:grid-cols-[minmax(12rem,2fr)_1fr_1fr_1fr_auto]"
							onSubmit={(e) => {
								e.preventDefault();
								const form = new FormData(e.currentTarget);
								apply({
									event: form.get("event")?.toString() || null,
									actor: form.get("actor")?.toString().trim() || null,
									from: form.get("from")?.toString() || null,
									to: form.get("to")?.toString() || null,
								});
							}}
						>
							<Field className="min-w-0">
								<FieldLabel htmlFor="audit-event">{t("audit.event")}</FieldLabel>
								<NativeSelect id="audit-event" name="event" className="w-full" defaultValue={event ?? ""}>
									<NativeSelectOption value="">{t("audit.all")}</NativeSelectOption>
									{options.map((value) => (
										<NativeSelectOption key={value} value={value}>{t(`audit.action.${value}`)}</NativeSelectOption>
									))}
								</NativeSelect>
							</Field>
							<Field>
								<FieldLabel htmlFor="audit-actor">{t("audit.actor")}</FieldLabel>
								<Input id="audit-actor" name="actor" defaultValue={actor} inputMode="numeric" pattern="[1-9][0-9]*" placeholder={t("audit.anyActor")} />
							</Field>
							<Field>
								<FieldLabel htmlFor="audit-from">{t("audit.from")}</FieldLabel>
								<Input id="audit-from" name="from" type="date" defaultValue={from} />
							</Field>
							<Field>
								<FieldLabel htmlFor="audit-to">{t("audit.to")}</FieldLabel>
								<Input id="audit-to" name="to" type="date" defaultValue={to} />
							</Field>
							<div className="flex flex-wrap gap-2 @lg:col-span-2 @5xl:col-span-1">
								<Button type="submit">{t("audit.apply")}</Button>
								{filtered && <Button type="button" variant="ghost" onClick={() => apply({ event: null, actor: null, from: null, to: null })}>{t("common.resetFilters")}</Button>}
							</div>
							{invalid && <FieldError className="col-span-full">{t(params.has("event") && !event ? "common.invalidValue" : "audit.invalid")}</FieldError>}
						</form>
					</CardContent>
				</Card>
			)}
			{!invalid && !denied && error && (
				<>
					<ErrorAlert error={error} />
					<Button variant="outline" disabled={isFetching} onClick={() => refetch()}>{t("common.retry")}</Button>
				</>
			)}
			{!invalid && !error && !data && <Skeleton className="h-72" aria-label={t("common.loading")} />}
			{!invalid && !error && data && (
				<>
					<div className="flex flex-wrap items-center justify-between gap-2">
						<CursorPagination count={data.items.length} previous={data.previous} next={data.next} href={cursorHref} />
						<Button variant="outline" size="sm" disabled={isFetching} onClick={() => refetch()}>
							{isFetching && <Spinner />}{t("common.refresh")}
						</Button>
					</div>
					{data.items.length === 0 ? (
						<EmptyState title={t(filtered ? "common.noResults" : "audit.empty")} description={filtered && t("audit.noMatch")} />
					) : (
						<AuditHistory rows={data.items} />
					)}
					{(data.next || data.previous) && <CursorPagination previous={data.previous} next={data.next} href={cursorHref} />}
				</>
			)}
		</div>
	);
}

function AuditHistory({ rows }: { rows: components["schemas"]["AuditRow"][] }) {
	const { t } = useTranslation();
	const format = useFormatters();
	return (
		<Card className="py-0">
			<ol className="divide-y">
				{rows.map((row) => (
					<li key={row.id} className="space-y-2 p-4 wrap-anywhere">
						<div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
							<h2 className="font-medium">{t(`audit.action.${row.event}`)}</h2>
							<time className="text-xs text-muted-foreground tabular-nums" dateTime={row.created_at}>
								{format.dateTime(row.created_at)}
							</time>
						</div>
						<div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-muted-foreground">
							<Badge variant="secondary">{t("audit.user", { id: row.actor_id })}</Badge>
							<span>{t("audit.target", { id: row.target_id })}</span>
							{row.project_id != null && <span>{t("audit.project", { id: row.project_id })}</span>}
							{row.detail.member_id != null && <span>{t("audit.member", { id: row.detail.member_id })}</span>}
							{row.detail.role && <Badge variant="outline">{t(`roles.${row.detail.role}`)}</Badge>}
							{row.detail.is_private != null && <Badge variant="outline">{t(row.detail.is_private ? "audit.private" : "audit.public")}</Badge>}
						</div>
						{!!row.detail.fields?.length && (
							<p className="text-xs text-muted-foreground">{t("audit.fields")}: <code>{row.detail.fields.join(", ")}</code></p>
						)}
					</li>
				))}
			</ol>
		</Card>
	);
}
