import { queryOptions } from "@tanstack/react-query";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import type { ReleaseCreate, ReleaseUpdate } from "@/entities/release/types";

export const releaseKeys = {
	list: (org: string) => ["releases", org] as const,
	detail: (org: string, version: string) => ["releases", org, version] as const,
	files: (org: string, version: string) => ["releases", org, version, "files"] as const,
};

export const releasesQuery = (org: string) =>
	queryOptions({
		queryKey: releaseKeys.list(org),
		queryFn: () =>
			unwrap(
				apiClient.GET("/api/0/organizations/{org}/releases/", { params: { path: { org } } })
			),
	});

export const releaseQuery = (org: string, version: string, project?: string) =>
	queryOptions({
		queryKey: [...releaseKeys.detail(org, version), { project }],
		queryFn: () =>
			unwrap(
				apiClient.GET("/api/0/organizations/{org}/releases/{version}/", {
					params: { path: { org, version }, query: { project } },
				})
			),
	});

export const releaseFilesQuery = (org: string, version: string) =>
	queryOptions({
		queryKey: releaseKeys.files(org, version),
		queryFn: () =>
			unwrap(
				apiClient.GET("/api/0/organizations/{org}/releases/{version}/files/", {
					params: { path: { org, version } },
				})
			),
	});

export const releaseApi = {
	create: (org: string, body: ReleaseCreate) =>
		unwrap(
			apiClient.POST("/api/0/organizations/{org}/releases/", {
				params: { path: { org } },
				body,
			})
		),
	update: (org: string, version: string, body: ReleaseUpdate) =>
		unwrap(
			apiClient.PUT("/api/0/organizations/{org}/releases/{version}/", {
				params: { path: { org, version } },
				body,
			})
		),
	uploadFile: (org: string, version: string, file: File, dist?: string) =>
		unwrap(
			apiClient.POST("/api/0/organizations/{org}/releases/{version}/files/", {
				params: { path: { org, version } },
				body: { file: file as unknown as string, dist: dist ?? null },
				bodySerializer: (body) => {
					const form = new FormData();
					form.append("file", body.file as unknown as Blob);
					if (body.dist) {
						form.append("dist", body.dist);
					}
					return form;
				},
			})
		),
};
