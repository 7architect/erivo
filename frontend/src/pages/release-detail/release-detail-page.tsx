import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";
import { releaseApi, releaseFilesQuery, releaseKeys, releaseQuery, type ReleaseFile } from "@/entities/release";
import { toast } from "sonner";
import { FileUpload } from "@/components/file-upload";
import { DataTable } from "@/components/data-table";
import { ErrorAlert } from "@/components/error-alert";
import { PageHeader } from "@/components/page-header";
import { RelativeTime } from "@/components/relative-time";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Field, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";
import { Skeleton } from "@/shared/ui/skeleton";

import { ReleaseHealth } from "./release-health";

type Row = ReleaseFile & { id: number };

export function ReleaseDetailPage() {
	const { org = "", version = "" } = useParams();
	return <ReleaseDetail key={JSON.stringify([org, version])} org={org} version={version} />;
}

function ReleaseDetail({ org, version }: { org: string; version: string }) {
	const { t } = useTranslation();
	const queryClient = useQueryClient();
	const [file, setFile] = useState<File | null>(null);
	const [dist, setDist] = useState("");
	const release = useQuery(releaseQuery(org, version));
	const files = useQuery(releaseFilesQuery(org, version));
	const invalidate = () => queryClient.invalidateQueries({ queryKey: releaseKeys.detail(org, version) });

	const markReleased = useMutation({
		mutationFn: () => releaseApi.update(org, version, { dateReleased: new Date().toISOString() }),
		onSuccess: async () => {
			await invalidate();
			await queryClient.invalidateQueries({ queryKey: releaseKeys.list(org) });
			toast.success(t("releases.duplicateStatus"));
		},
	});
	const upload = useMutation({
		mutationFn: (selected: File) => releaseApi.uploadFile(org, version, selected, dist || undefined),
		onSuccess: async () => {
			toast.success(t("files.uploaded"));
			setFile(null);
			setDist("");
			await queryClient.invalidateQueries({ queryKey: releaseKeys.files(org, version) });
		},
	});

	const columns: ColumnDef<Row, unknown>[] = [
		{ accessorKey: "name", header: t("releases.files.name"), cell: ({ row }) => <span className="font-mono text-xs wrap-anywhere whitespace-normal">{row.original.name}</span> },
		{ accessorKey: "dist", header: t("releases.files.dist"), cell: ({ row }) => row.original.dist || "—" },
		{ accessorKey: "sha1", header: "SHA-1", cell: ({ row }) => <span className="font-mono text-xs">{row.original.sha1.slice(0, 12)}</span> },
	];

	const data = release.data;

	return (
		<div className="space-y-6">
			{release.isPending && <Skeleton className="h-16 w-full" />}
			<ErrorAlert error={release.error} />
			{release.error && <Button variant="outline" onClick={() => void release.refetch()}>{t("common.retry")}</Button>}
			{data && (
				<>
					<PageHeader
						className="wrap-anywhere max-sm:flex-col"
						eyebrow={<Link className="hover:underline" to={`/o/${org}/releases`}>{t("releases.title")}</Link>}
						title={data.version}
						meta={
							<>
								{data.dateReleased ? <StatusBadge tone="success">{t("releases.released")}</StatusBadge> : <StatusBadge tone="warning">{t("releases.unreleased")}</StatusBadge>}
								<span>{t("releases.columns.created")}: <RelativeTime value={data.dateCreated} /></span>
								{data.dateReleased && <span>{t("releases.publishedAt")}: <RelativeTime value={data.dateReleased} /></span>}
							</>
						}
						description={data.ref ?? t("releases.noRef")}
						actions={
							<>
								<Button asChild variant="outline"><Link to={`/o/${org}/issues?${new URLSearchParams({ query: `release:${JSON.stringify(version)}` })}`}>{t("releases.relatedIssues")}</Link></Button>
								{!data.dateReleased && (
									<Button onClick={() => markReleased.mutate()} disabled={markReleased.isPending}>
										{t("releases.markReleased")}
									</Button>
								)}
							</>
						}
					/>
					<ErrorAlert error={markReleased.error} />
					<ReleaseHealth org={org} release={data} />
					<Card>
						<CardHeader>
							<CardTitle>{t("releases.files.title")}</CardTitle>
						</CardHeader>
						<CardContent className="space-y-4">
							<FileUpload id="release-file" label={t("releases.files.file")} file={file} onFile={setFile} onUpload={() => file && upload.mutate(file)} pending={upload.isPending} error={upload.error}>
								<Field className="min-w-32">
									<FieldLabel htmlFor="release-dist">{t("releases.files.dist")}</FieldLabel>
									<Input id="release-dist" value={dist} onChange={(event) => setDist(event.target.value)} />
								</Field>
							</FileUpload>
							<DataTable
								columns={columns}
								data={(files.data ?? []).map((item) => ({ ...item, id: item.id }))}
								error={files.error}
								onRetry={() => void files.refetch()}
								isLoading={files.isPending}
								emptyMessage={t("releases.files.empty")}
							/>
						</CardContent>
					</Card>
				</>
			)}
		</div>
	);
}
