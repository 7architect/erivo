import { useQuery } from "@tanstack/react-query";
import { languageNames, supportedLanguages } from "@/shared/i18n";
import { useTheme } from "next-themes";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";
import { BugIcon } from "@solar-icons/react/linear/bug";
import { DocumentTextIcon } from "@solar-icons/react/linear/document-text";
import { GlobalIcon } from "@solar-icons/react/linear/global";
import { KeyboardIcon } from "@solar-icons/react/linear/keyboard";
import { MoonIcon } from "@solar-icons/react/linear/moon";
import { SunIcon } from "@solar-icons/react/linear/sun";
import { MapPointWaveIcon } from "@solar-icons/react/linear/map-point-wave";
import { organizationsQuery } from "@/entities/organization";
import { projectsQuery } from "@/entities/project";
import type { SidebarNavGroup } from "@/components/app-shared";
import { EntityAvatar } from "@/components/entity-avatar";
import { ProjectAvatar } from "@/components/project-avatar";
import {
	Command,
	CommandDialog,
	CommandEmpty,
	CommandGroup,
	CommandInput,
	CommandItem,
	CommandList,
	CommandShortcut,
} from "@/shared/ui/command";
import { Kbd, KbdGroup } from "@/shared/ui/kbd";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/shared/ui/dialog";

/** Two-key "g x" jumps; the target is the nav item whose path ends with the segment. */
export const jumpKeys: { key: string; segment: string; label: string }[] = [
	{ key: "o", segment: "overview", label: "nav.overview" },
	{ key: "i", segment: "issues", label: "nav.issues" },
	{ key: "l", segment: "logs", label: "nav.logs" },
	{ key: "d", segment: "dashboards", label: "nav.dashboards" },
	{ key: "p", segment: "transactions", label: "nav.performance" },
	{ key: "r", segment: "releases", label: "nav.releases" },
	{ key: "s", segment: "settings", label: "nav.settings" },
];

function isTyping(target: EventTarget | null) {
	const element = target as HTMLElement | null;
	return Boolean(element && (element.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(element.tagName)));
}

export function useCommandMenuHotkeys(navGroups: SidebarNavGroup[], onOpen: () => void, onHelp: () => void) {
	const navigate = useNavigate();
	useEffect(() => {
		let pendingG = 0;
		const paths = navGroups.flatMap((group) => group.items.map((item) => item.path ?? ""));
		function onKeyDown(event: KeyboardEvent) {
			if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
				event.preventDefault();
				onOpen();
				return;
			}
			if (event.metaKey || event.ctrlKey || event.altKey || isTyping(event.target)) return;
			if (event.key === "/") {
				const search = document.querySelector<HTMLElement>("[data-page-search] input, input[data-page-search]");
				if (search) {
					event.preventDefault();
					search.focus();
				}
				return;
			}
			if (event.key === "?") {
				event.preventDefault();
				onHelp();
				return;
			}
			if (event.key === "g") {
				pendingG = Date.now();
				return;
			}
			if (Date.now() - pendingG < 1200) {
				pendingG = 0;
				const jump = jumpKeys.find((item) => item.key === event.key);
				const path = jump && paths.find((candidate) => candidate.split("?")[0].endsWith(`/${jump.segment}`));
				if (path) {
					event.preventDefault();
					navigate(path);
				}
			}
		}
		window.addEventListener("keydown", onKeyDown);
		return () => window.removeEventListener("keydown", onKeyDown);
	}, [navGroups, navigate, onOpen, onHelp]);
}

export function CommandMenu({ org, navGroups, open, onOpenChange, onHelp }: {
	org?: string;
	navGroups: SidebarNavGroup[];
	open: boolean;
	onOpenChange: (open: boolean) => void;
	onHelp: () => void;
}) {
	const { t, i18n } = useTranslation();
	const navigate = useNavigate();
	const { resolvedTheme, setTheme } = useTheme();
	const [search, setSearch] = useState("");
	const { data: projects = [] } = useQuery({ ...projectsQuery(org ?? ""), enabled: Boolean(org && open) });
	const { data: organizations = [] } = useQuery({ ...organizationsQuery(), enabled: open });
	const term = search.trim();
	const traceId = /^[0-9a-f]{32}$/i.test(term.replaceAll("-", "")) ? term.replaceAll("-", "").toLowerCase() : undefined;
	const issueId = /^#?\d+$/.test(term) ? term.replace("#", "") : undefined;

	useEffect(() => { if (!open) setSearch(""); }, [open]);

	function go(path: string) {
		onOpenChange(false);
		navigate(path);
	}

	return (
		<CommandDialog open={open} onOpenChange={onOpenChange} title={t("nav.search")} description={t("nav.searchHint")} className="sm:max-w-xl">
			<Command loop>
				<CommandInput placeholder={t("nav.searchPlaceholder")} value={search} onValueChange={setSearch} />
				<CommandList className="max-h-[min(28rem,60vh)]">
					<CommandEmpty>{t("common.noResults")}</CommandEmpty>
					{org && term && (
						<CommandGroup heading={t("nav.searchFor", { term })}>
							{issueId && (
								<CommandItem value={`issue ${term}`} onSelect={() => go(`/o/${org}/issues/${issueId}`)}>
									<BugIcon />{t("nav.openIssue", { id: issueId })}
								</CommandItem>
							)}
							{traceId && (
								<CommandItem value={`trace ${term}`} onSelect={() => go(`/o/${org}/logs?trace=${traceId}`)}>
									<MapPointWaveIcon />{t("nav.traceLogs")}
								</CommandItem>
							)}
							<CommandItem value={`issues ${term}`} onSelect={() => go(`/o/${org}/issues?query=${encodeURIComponent(term)}`)}>
								<BugIcon />{t("nav.searchIssues")}
							</CommandItem>
							<CommandItem value={`logs ${term}`} onSelect={() => go(`/o/${org}/logs?query=${encodeURIComponent(term)}`)}>
								<DocumentTextIcon />{t("nav.searchLogs")}
							</CommandItem>
						</CommandGroup>
					)}
					{navGroups.map((group, index) => (
						<CommandGroup key={group.label || index} heading={group.label || t("nav.navigation")}>
							{group.items.map((item) => {
								const jump = jumpKeys.find((candidate) => item.path?.split("?")[0].endsWith(`/${candidate.segment}`));
								return (
									<CommandItem key={item.title} value={`${group.label} ${item.title}`} onSelect={() => go(item.path ?? "/")}>
										{item.icon}{item.title}
										{jump && <CommandShortcut>G {jump.key.toUpperCase()}</CommandShortcut>}
									</CommandItem>
								);
							})}
						</CommandGroup>
					))}
					{projects.length > 0 && (
						<CommandGroup heading={t("nav.projects")}>
							{projects.map((project) => (
								<CommandItem key={project.slug} value={`project ${project.name} ${project.slug}`} onSelect={() => go(`/o/${org}/p/${project.slug}`)}>
									<ProjectAvatar name={project.name} slug={project.slug} platform={project.platform} size="sm" />{project.name}
									<span className="ml-auto font-mono text-xs text-muted-foreground">{project.slug}</span>
								</CommandItem>
							))}
						</CommandGroup>
					)}
					{organizations.length > 1 && (
						<CommandGroup heading={t("orgs.title")}>
							{organizations.filter((item) => item.slug !== org).map((item) => (
								<CommandItem key={item.slug} value={`organization ${item.name} ${item.slug}`} onSelect={() => go(`/o/${item.slug}/overview`)}>
									<EntityAvatar name={item.name} seed={item.slug} size="sm" />{item.name}
								</CommandItem>
							))}
						</CommandGroup>
					)}
					<CommandGroup heading={t("nav.preferences")}>
						<CommandItem value="theme toggle" onSelect={() => { setTheme(resolvedTheme === "dark" ? "light" : "dark"); onOpenChange(false); }}>
							{resolvedTheme === "dark" ? <SunIcon /> : <MoonIcon />}
							{t(resolvedTheme === "dark" ? "nav.themeLight" : "nav.themeDark")}
						</CommandItem>
						{supportedLanguages.filter((code) => code !== i18n.resolvedLanguage).map((code) => (
							<CommandItem key={code} value={`language ${code} ${languageNames[code]}`} onSelect={() => {
								void i18n.changeLanguage(code);
								onOpenChange(false);
							}}>
								<GlobalIcon /><span lang={code}>{languageNames[code]}</span>
							</CommandItem>
						))}
						<CommandItem value="shortcuts help" onSelect={() => { onOpenChange(false); onHelp(); }}>
							<KeyboardIcon />{t("nav.shortcuts")}<CommandShortcut>?</CommandShortcut>
						</CommandItem>
					</CommandGroup>
				</CommandList>
			</Command>
		</CommandDialog>
	);
}

export function ShortcutsDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
	const { t } = useTranslation();
	const rows: [string[], string][] = [
		[["⌘", "K"], t("nav.search")],
		[["/"], t("nav.shortcutSearch")],
		[["J"], t("nav.shortcutNext")],
		[["K"], t("nav.shortcutPrevious")],
		[["Enter"], t("nav.shortcutOpen")],
		[["Esc"], t("nav.shortcutClose")],
		...jumpKeys.map((item): [string[], string] => [["G", item.key.toUpperCase()], t(item.label)]),
	];
	return (
		<Dialog open={open} onOpenChange={onOpenChange}>
			<DialogContent className="sm:max-w-md">
				<DialogHeader>
					<DialogTitle>{t("nav.shortcuts")}</DialogTitle>
					<DialogDescription>{t("nav.shortcutsHint")}</DialogDescription>
				</DialogHeader>
				<dl className="divide-y text-sm">
					{rows.map(([keys, label]) => (
						<div key={label} className="flex items-center justify-between gap-4 py-2">
							<dt className="text-muted-foreground">{label}</dt>
							<dd><KbdGroup>{keys.map((key) => <Kbd key={key}>{key}</Kbd>)}</KbdGroup></dd>
						</div>
					))}
				</dl>
			</DialogContent>
		</Dialog>
	);
}
