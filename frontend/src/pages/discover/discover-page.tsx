import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router";
import { PlayIcon } from "@solar-icons/react/linear/play";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardFooter } from "@/shared/ui/card";
import { Label } from "@/shared/ui/label";
import type { Query, Saved, Scope } from "./api";
import { Builder } from "./builder";
import { Choice } from "./controls";
import { Presets } from "./presets";
import { initial, validation } from "./query";
import { QueryResults } from "./results";

export function DiscoverPage() {
	const { org = "", project = "" } = useParams();
	return <Workspace key={`${org}/${project}`} scope={{ org, project }} />;
}

function Workspace({ scope }: { scope: Scope }) {
	const { t } = useTranslation();
	const [active, setActive] = useState<Saved>();
	const [draft, setDraft] = useState(() => initial("events"));
	const [parent, setParent] = useState<Query>();
	const [run, setRun] = useState(0);
	const [dirty, setDirty] = useState(false);
	const problem = validation(draft);
	const limit = String(draft.limit ?? 50);

	function edit(next: Query) {
		setDraft(next);
		setDirty(true);
	}
	function execute(next: Query) {
		setDraft(next);
		setRun((value) => value + 1);
		setDirty(false);
	}
	return <div className="min-w-0 space-y-5">
		<PageHeader className="max-sm:flex-col" title={t("discover.title")} description={t("discover.description")} actions={
			<Presets scope={scope} active={active} query={problem ? undefined : draft} onSelect={(item, action) => {
				setActive(item);
				if (item && action === "load") {
					setParent(undefined);
					edit(item.query);
				}
			}} />
		} />
		<Card>
			<CardContent className="min-w-0 space-y-4">
				{active && <h2 className="wrap-anywhere font-semibold">{active.name}</h2>}
				{parent && <Button variant="outline" onClick={() => { execute(parent); setParent(undefined); }}>{t("discover.back")}</Button>}
				<Builder query={draft} onChange={edit} />
				{problem && <p role="alert" className="text-sm text-destructive">{t(problem)}</p>}
			</CardContent>
			<CardFooter className="flex-wrap justify-between gap-3">
				<div className="flex items-center gap-2">
					<Label className="shrink-0 text-muted-foreground">{t("discover.limit")}</Label>
					<Choice literal label={t("discover.limit")} value={limit} options={Array.from(new Set(["10", "25", "50", "100", limit]))} onChange={(size) => edit({ ...draft, limit: Number(size), offset: 0 })} />
				</div>
				<div className="flex flex-wrap gap-2">
					<Button variant="ghost" onClick={() => { setActive(undefined); setParent(undefined); edit(initial("events")); }}>{t("discover.reset")}</Button>
					<Button disabled={!!problem} onClick={() => execute(draft)}><PlayIcon />{t("discover.run")}</Button>
				</div>
			</CardFooter>
		</Card>
		{dirty ? <p role="status" className="text-sm text-muted-foreground">{t("discover.pending")}</p> :
			<QueryResults key={run} scope={scope} query={draft} onDrill={(next) => { setParent(draft); execute(next); }} />}
	</div>;
}
