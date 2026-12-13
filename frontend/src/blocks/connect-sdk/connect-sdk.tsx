import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { CheckCircleIcon } from "@solar-icons/react/linear/check-circle";
import { issuesQuery } from "@/entities/issue";
import { projectKeysQuery } from "@/entities/project";
import { CopyButton } from "@/components/copy-button";
import { ErrorAlert } from "@/components/error-alert";
import { HighlightedCode } from "@/components/highlighted-code";
import { Button } from "@/shared/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/shared/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/shared/ui/select";
import { Skeleton } from "@/shared/ui/skeleton";
import { platforms, sdkExample, type Platform } from "./examples";

type Props = {
	org: string;
	project: string;
	initialPlatform?: string | null;
	onClose: () => void;
};

export function ConnectSdk({ org, project, initialPlatform, onClose }: Props) {
	const { t } = useTranslation();
	const [platform, setPlatform] = useState<Platform>(
		initialPlatform && Object.hasOwn(platforms, initialPlatform) ? initialPlatform as Platform : "javascript"
	);
	const keys = useQuery(projectKeysQuery(org, project));
	const dsn = keys.data?.find((key) => key.isActive)?.dsn.public;

	return (
		<Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
			<DialogContent className="max-h-[90dvh] grid-cols-[minmax(0,1fr)] overflow-y-auto sm:max-w-2xl sm:p-6">
				<DialogHeader className="pr-8">
					<DialogTitle className="break-all">{t("guide.connect")} · {project}</DialogTitle>
					<DialogDescription>{t("guide.intro")}</DialogDescription>
				</DialogHeader>
				{keys.isPending ? <Skeleton className="h-52" /> : keys.error ? <ErrorAlert error={keys.error} /> : !dsn ? (
					<div className="space-y-3">
						<p>{t("guide.noKey")}</p>
						<Button asChild><Link to={`/o/${org}/p/${project}/keys`}>{t("projects.tabs.keys")}</Link></Button>
					</div>
				) : (
					<>
						<div className="flex flex-wrap items-center justify-between gap-2">
							<span className="font-medium">{t("guide.sdk")}</span>
							<Select value={platform} onValueChange={(value) => setPlatform(value as Platform)}>
								<SelectTrigger className="w-44" aria-label={t("guide.sdk")}><SelectValue /></SelectTrigger>
								<SelectContent>
									{Object.entries(platforms).map(([code, label]) => <SelectItem key={code} value={code}>{label}</SelectItem>)}
								</SelectContent>
							</Select>
						</div>
						<Instructions key={platform + dsn} org={org} project={project} dsn={dsn} platform={platform} />
					</>
				)}
			</DialogContent>
		</Dialog>
	);
}

function testMarker() {
	const id = crypto.getRandomValues(new Uint32Array(2));
	return `ErivoTest${id[0].toString(36)}${id[1].toString(36)}`;
}

function Instructions({ org, project, dsn, platform }: { org: string; project: string; dsn: string; platform: Platform }) {
	const { t } = useTranslation();
	const [marker] = useState(testMarker);
	const [expired, setExpired] = useState(false);
	const sample = sdkExample(platform, dsn, marker);
	const result = useQuery({
		...issuesQuery(org, { projects: [project], query: marker, limit: 1 }),
		refetchInterval: ({ state }) => expired || state.data?.items.length || state.error ? false : 3000,
		retry: 1,
	});
	const issue = result.data?.items.find((item) => item.project.slug === project && item.title.includes(marker));

	useEffect(() => {
		if (expired || issue) return;
		const timer = window.setTimeout(() => setExpired(true), 120_000);
		return () => window.clearTimeout(timer);
	}, [expired, issue]);

	return (
		<>
			<div className="space-y-2">
				<h3 className="font-medium">1. {t("guide.install")}</h3>
				<div className="flex items-center justify-between gap-2 rounded-lg border bg-background px-3 py-1.5">
					<code className="break-all text-xs">{sample.install}</code>
					<CopyButton value={sample.install} size="sm" />
				</div>
			</div>
			<div className="space-y-2">
				<h3 className="font-medium">2. {t("guide.send")}</h3>
				<HighlightedCode code={sample.code} language={sample.language} />
				{/\b(localhost|127\.0\.0\.1|\[::1\])/.test(dsn) && <p className="text-xs text-muted-foreground">{t("guide.local")}</p>}
			</div>
			<ErrorAlert error={result.error} />
			<div role="status" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/40 p-3">
				{issue ? (
					<>
						<span className="flex items-center gap-2 font-medium"><CheckCircleIcon className="size-5 text-chart-2" />{t("guide.received")}</span>
						<Button asChild><Link to={`/o/${org}/issues/${issue.id}`}>{t("guide.open")}</Link></Button>
					</>
				) : (
					<>
						{!expired && !result.error && <span className="flex items-center gap-2 text-sm"><span className="size-2 rounded-full bg-chart-3 motion-safe:animate-pulse" />{t("guide.waiting")}</span>}
						{(expired || result.error) && <Button variant="outline" size="sm" onClick={() => {
							setExpired(false);
							void result.refetch();
						}}>{t("guide.check")}</Button>}
						<p className="text-xs text-muted-foreground">{t("guide.help")}</p>
					</>
				)}
			</div>
		</>
	);
}
