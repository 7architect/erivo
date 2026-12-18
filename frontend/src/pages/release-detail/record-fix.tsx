import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { ErrorAlert } from "@/components/error-alert";
import { issueQuery } from "@/entities/issue";
import { releaseKeys } from "@/entities/release";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { Button } from "@/shared/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/shared/ui/dialog";
import { Field, FieldLabel } from "@/shared/ui/field";
import { Input } from "@/shared/ui/input";

export function RecordFix({ org, version, project }: { org: string; version: string; project: string }) {
	const { t } = useTranslation();
	const client = useQueryClient();
	const [open, setOpen] = useState(false);
	const [id, setId] = useState("");
	const preview = useMutation({
		mutationFn: async () => {
			if (!Number.isSafeInteger(Number(id))) throw new Error(t("common.invalidValue"));
			const issue = await client.fetchQuery({ ...issueQuery(org, id), staleTime: 0 });
			if (issue.project.slug !== project || issue.status !== "resolved") throw new Error(t("releases.health.invalidIssue"));
			return issue;
		},
	});
	const save = useMutation({
		mutationFn: (issueId: string) => unwrap(apiClient.PUT("/api/0/organizations/{org}/releases/{version}/health/fixes/{issue_id}/", {
			params: { path: { org, version, issue_id: Number(issueId) } },
		})),
		onSuccess: () => {
			setOpen(false);
			toast.success(t("releases.health.saved"));
			void client.invalidateQueries({ queryKey: releaseKeys.list(org) });
		},
	});
	const pending = preview.isPending || save.isPending;
	return (
		<Dialog open={open} onOpenChange={(value) => {
			if (save.isPending) return;
			setOpen(value);
			preview.reset();
			save.reset();
			setId("");
		}}>
			<DialogTrigger asChild><Button variant="outline">{t("releases.health.recordFix")}</Button></DialogTrigger>
			<DialogContent>
				<DialogHeader>
					<DialogTitle>{t("releases.health.recordFix")}</DialogTitle>
					<DialogDescription className="wrap-anywhere">{t("releases.health.fixIntro", { project, version })}</DialogDescription>
				</DialogHeader>
				<form className="space-y-4" onSubmit={(event) => {
					event.preventDefault();
					if (pending) return;
					if (preview.data) save.mutate(preview.data.id);
					else preview.mutate();
				}}>
					<Field>
						<FieldLabel htmlFor="fix-id">{t("releases.health.issueId")}</FieldLabel>
						<Input id="fix-id" inputMode="numeric" pattern="[1-9][0-9]*" required disabled={pending} value={id} onChange={(event) => {
							setId(event.target.value);
							preview.reset();
							save.reset();
						}} />
					</Field>
					{preview.data && <p className="wrap-anywhere text-sm">{preview.data.shortId} · {preview.data.title}</p>}
					<ErrorAlert error={preview.error ?? save.error} />
					<DialogFooter>
						<Button type="submit" disabled={pending}>{t(preview.data ? "common.save" : "common.search")}</Button>
					</DialogFooter>
				</form>
			</DialogContent>
		</Dialog>
	);
}
