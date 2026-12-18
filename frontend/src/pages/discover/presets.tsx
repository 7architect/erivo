import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { BookmarkIcon } from "@solar-icons/react/linear/bookmark";
import { TrashBinTrashIcon } from "@solar-icons/react/linear/trash-bin-trash";
import { EmptyState } from "@/components/empty-state";
import { ErrorAlert } from "@/components/error-alert";
import { apiClient } from "@/shared/api/client";
import { unwrap } from "@/shared/api/unwrap";
import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import { Label } from "@/shared/ui/label";
import { Skeleton } from "@/shared/ui/skeleton";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/shared/ui/dialog";
import { preset, presets, type Query, type Saved, type Scope } from "./api";

type Action = { type: "save"; id?: number } | { type: "load" | "delete"; id: number };

export function Presets({ scope, active, query, onSelect }: {
	scope: Scope;
	active?: Saved;
	query?: Query;
	onSelect: (item: Saved | undefined, action: Action["type"]) => void;
}) {
	const { t } = useTranslation();
	const client = useQueryClient();
	const [dialog, setDialog] = useState<"save" | "saved" | "delete">();
	const [name, setName] = useState("");
	const [target, setTarget] = useState<Saved>();
	const queryKey = ["discover", scope, "saved"];
	const list = useQuery({
		queryKey,
		enabled: dialog === "saved",
		queryFn: () => unwrap(apiClient.GET(presets, { params: { path: scope } })),
	});
	const action = useMutation({
		mutationFn: async ({ type, id }: Action): Promise<Saved | undefined> => {
			if (type === "save" && query) {
				const body = { name: name.trim(), query };
				return id === undefined
					? unwrap(apiClient.POST(presets, { params: { path: scope }, body }))
					: unwrap(apiClient.PUT(preset, { params: { path: { ...scope, query_id: id } }, body }));
			}
			if (id === undefined) return;
			const params = { path: { ...scope, query_id: id } };
			if (type === "load") return unwrap(apiClient.GET(preset, { params }));
			if (type === "delete") await unwrap(apiClient.DELETE(preset, { params }));
		},
		onSuccess(item, { type, id }) {
			if (type !== "load") void client.invalidateQueries({ queryKey });
			if (item || active?.id === id) onSelect(item, type);
			setDialog(type === "delete" ? "saved" : undefined);
		},
	});
	function open(next?: typeof dialog) {
		if (action.isPending) return;
		action.reset();
		setDialog(next);
	}
	return <>
		<Button variant="outline" onClick={() => open("saved")}><BookmarkIcon />{t("discover.saved")}</Button>
		<Button variant="outline" disabled={!query} onClick={() => { setName(active?.name ?? ""); open("save"); }}>{t("discover.save")}</Button>
		<Dialog open={!!dialog} onOpenChange={(value) => { if (!value) open(); }}>
			<DialogContent className="max-h-[85dvh] overflow-y-auto">
				<DialogHeader>
					<DialogTitle>{t(`discover.${dialog ?? "saved"}`)}</DialogTitle>
					<DialogDescription className="wrap-anywhere">{dialog === "delete" ? t("discover.confirm", { name: target?.name }) : t("discover.private")}</DialogDescription>
				</DialogHeader>
				<ErrorAlert error={action.error} />
				{dialog === "saved" && (list.isPending ? <Skeleton className="h-24" /> : list.error ? <>
					<ErrorAlert error={list.error} /><Button onClick={() => void list.refetch()}>{t("discover.retry")}</Button>
				</> : list.data.length ? <div className="min-w-0 divide-y">
					{list.data.map((item) => <div key={item.id} className="flex items-center gap-1 py-1">
						<Button variant="ghost" className="h-auto min-w-0 flex-1 flex-col items-start gap-0.5 text-left" disabled={action.isPending} onClick={() => action.mutate({ type: "load", id: item.id })}>
							<span className="max-w-full truncate">{item.name}</span>
							<span className="text-xs text-muted-foreground">{t(`discover.${item.query.dataset}`)}</span>
						</Button>
						<Button variant="ghost" size="icon" aria-label={`${t("discover.delete")}: ${item.name}`} disabled={action.isPending} onClick={() => { setTarget(item); open("delete"); }}><TrashBinTrashIcon /></Button>
					</div>)}
				</div> : <EmptyState title={t("discover.noSaved")} />)}
				{dialog === "save" && <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); action.mutate({ type: "save", id: active?.id }); }}>
					<Label htmlFor="query-name">{t("discover.name")}</Label>
					<Input id="query-name" maxLength={100} required autoFocus value={name} disabled={action.isPending} onChange={(event) => setName(event.target.value)} />
					<DialogFooter>
						{active && <Button type="button" variant="outline" disabled={!name.trim() || action.isPending} onClick={() => action.mutate({ type: "save" })}>{t("discover.saveNew")}</Button>}
						<Button type="submit" disabled={!name.trim() || action.isPending}>{t(active ? "discover.update" : "discover.save")}</Button>
					</DialogFooter>
				</form>}
				{dialog === "delete" && target && <DialogFooter>
					<Button variant="outline" disabled={action.isPending} onClick={() => open("saved")}>{t("discover.cancel")}</Button>
					<Button variant="destructive" disabled={action.isPending} onClick={() => action.mutate({ type: "delete", id: target.id })}>{t("discover.delete")}</Button>
				</DialogFooter>}
			</DialogContent>
		</Dialog>
	</>;
}
