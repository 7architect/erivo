import { ArrowRightIcon } from "@solar-icons/react/linear/arrow-right";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { organizationsQuery } from "@/entities/organization";
import { CreateOrganizationDialog } from "@/blocks/create-organization-dialog";
import { SearchField } from "@/components/search-field";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Card, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";
import { Skeleton } from "@/shared/ui/skeleton";

export function OrganizationsPage() {
	const { t } = useTranslation();
	const [createOpen, setCreateOpen] = useState(false);
	const [search, setSearch] = useState("");
	const { data, isPending, error, refetch } = useQuery(organizationsQuery());
	const recent = localStorage.getItem("erivo.recentOrg");
	const rows = (data ?? []).filter((item) => [item.name, item.slug].join(" ").toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
	rows.sort((a, b) => Number(b.slug === recent) - Number(a.slug === recent));

	return (
		<div className="space-y-6">
			<PageHeader
				title={t("orgs.title")}
				className="flex-col sm:flex-row"
				description={data?.length === 0 ? undefined : t("orgs.description")}
				actions={Boolean(data?.length) && <Button onClick={() => setCreateOpen(true)}>{t("orgs.create")}</Button>}
			/>
			<ErrorAlert error={error} />
			{error && <Button variant="outline" onClick={() => void refetch()}>{t("common.retry")}</Button>}
			{Boolean(data?.length) && <SearchField className="max-w-sm" label={t("orgs.search")} value={search} onChange={setSearch} />}
			{isPending && (
				<div className="grid gap-4 md:grid-cols-3">
					{Array.from({ length: 3 }).map((_, index) => (
						<Skeleton key={index} className="h-24" />
					))}
				</div>
			)}
			{data && data.length === 0 && (
				<EmptyState
					title={t("orgs.empty")}
					description={t("onboarding.orgIntro")}
					action={<Button onClick={() => setCreateOpen(true)}>{t("orgs.create")}</Button>}
				/>
			)}
			{Boolean(data?.length) && !rows.length && (
				<EmptyState title={t("common.noResults")} action={<Button variant="outline" onClick={() => setSearch("")}>{t("common.resetFilters")}</Button>} />
			)}
			<div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
				{rows.map((org) => (
					<Card key={org.slug} className="relative min-w-0 justify-between transition-colors hover:border-ring focus-within:border-ring">
						<CardHeader>
							<CardTitle className="text-base wrap-anywhere">
								<Link to={`/o/${org.slug}/overview`} className="after:absolute after:inset-0">{org.name}</Link>
							</CardTitle>
							<CardDescription className="wrap-anywhere">{org.slug}</CardDescription>
						</CardHeader>
						<div className="flex flex-wrap items-center justify-between gap-2 px-4">
							{org.slug === recent && <Badge variant="secondary">{t("orgs.recent")}</Badge>}
							<Button asChild variant="outline" size="sm" className="relative ml-auto">
								<Link to={`/o/${org.slug}/projects`}>{t("projects.title")}<ArrowRightIcon aria-hidden="true" /></Link>
							</Button>
						</div>
					</Card>
				))}
			</div>
			<CreateOrganizationDialog open={createOpen} onOpenChange={setCreateOpen} />
		</div>
	);
}
