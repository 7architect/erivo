import { queryOptions } from "@tanstack/react-query";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";

export const attachmentsQuery = (org: string, project: string, eventId: string) =>
	queryOptions({
		queryKey: ["attachments", org, project, eventId],
		queryFn: ({ signal }) =>
			unwrap(apiClient.GET("/api/0/projects/{org}/{project}/events/{event_id}/attachments/", {
				signal,
				params: { path: { org, project, event_id: eventId } },
			})),
	});

export function getAttachment(org: string, project: string, eventId: string, attachmentId: string) {
	return unwrap(apiClient.GET("/api/0/projects/{org}/{project}/events/{event_id}/attachments/{attachment_id}/", {
		params: { path: { org, project, event_id: eventId, attachment_id: attachmentId } },
		parseAs: "blob",
	}));
}
