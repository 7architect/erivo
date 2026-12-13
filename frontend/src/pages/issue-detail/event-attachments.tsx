import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { attachmentsQuery, getAttachment } from "@/entities/issue";
import { ErrorAlert } from "@/components/error-alert";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";

export function EventAttachments({ org, project, eventId }: { org: string; project: string; eventId: string }) {
	const { t, i18n } = useTranslation();
	const attachments = useQuery(attachmentsQuery(org, project, eventId));
	const download = useMutation({
		mutationFn: ({ id }: { id: string; name: string }) => getAttachment(org, project, eventId, id),
		gcTime: 0,
		onSuccess(blob, { name }) {
			const link = document.createElement("a");
			link.href = URL.createObjectURL(blob);
			link.download = name || "attachment";
			link.click();
			window.setTimeout(() => URL.revokeObjectURL(link.href), 30_000);
		},
	});
	if (attachments.error) return <ErrorAlert error={attachments.error} />;
	if (!attachments.data?.length) return null;
	const bytes = new Intl.NumberFormat(i18n.language, { style: "unit", unit: "byte" });

	return (
		<Card size="sm">
			<CardHeader><CardTitle>{t("guide.attachment")} · {attachments.data.length}</CardTitle></CardHeader>
			<CardContent>
				<ul className="space-y-2">
					{attachments.data.map((file) => (
						<li key={file.id} className="flex items-center justify-between gap-3">
							<div className="min-w-0">
								<p className="break-all text-sm">{file.name}</p>
								<p className="text-xs text-muted-foreground">{bytes.format(file.size)}</p>
							</div>
							<Button size="sm" variant="outline" disabled={download.isPending} onClick={() => download.mutate(file)}>
								{t("guide.download")}
							</Button>
						</li>
					))}
				</ul>
				<ErrorAlert error={download.error} />
			</CardContent>
		</Card>
	);
}
