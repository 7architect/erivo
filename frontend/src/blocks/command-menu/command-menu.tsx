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
import { modifierKey, type SidebarNavGroup } from "@/components/app-shared";
import { EntityAvatar } from "@/components/entity-avatar";
import { ProjectAvatar } from "@/components/project-avatar";
import {
	Command,
	CommandEmpty,
	CommandGroup,
	CommandInput,
	CommandItem,
	CommandList,
	CommandShortcut,
} from "@/shared/ui/command";
import { Button } from "@/shared/ui/button";
import { Kbd, KbdGroup } from "@/shared/ui/kbd";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/shared/ui/dialog";

function isTyping(target: EventTarget | null) {
	const element = target as HTMLElement | null;
	return Boolean(element && (element.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(element.tagName)));
}

export function useCommandMenuHotkeys(navGroups: SidebarNavGroup[], onOpen: () => void, onHelp: () => void) {
	const navigate = useNavigate();
	useEffect(() => {
		let pendingG = 0;
		const items = navGroups.flatMap((group) => group.items);
		function onKeyDown(event: KeyboardEvent) {
			if (event.defaultPrevented || event.isComposing || event.repeat || event.altKey) return;
			const target = event.target instanceof Element ? event.target : null;
			if (target?.closest('[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]') && !target.closest("[data-command-menu]")) return;
			const key = event.code.startsWith("Key") ? event.code.slice(3).toLowerCase() : event.key;
			if ((event.metaKey || event.ctrlKey) && !event.shiftKey && key === "k") {
				event.preventDefault();
				onOpen();
				return;
			}
			if (event.metaKey || event.ctrlKey || target?.closest("[data-command-menu]") || isTyping(event.target)) return;
			if (event.key === "/") {
				const search = document.querySelector<HTMLElement>("[data-page-search] input, input[data-page-search]");
				event.preventDefault();
				if (search) search.focus();
				else onOpen();
				return;
			}
			if (event.key === "?") {
				event.preventDefault();
				onHelp();
				return;
			}
			if (key === "g") {
				pendingG = Date.now();
				return;
			}
			if (Date.now() - pendingG < 1200) {
				pendingG = 0;
				const path = items.find((item) => item.jump === key)?.path;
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
	const otherOrganizations = organizations.filter((item) => item.slug !== org);
	const term = search.trim();
	const traceId = /^[0-9a-f]{32}$/i.test(term.replaceAll("-", "")) ? term.replaceAll("-", "").toLowerCase() : undefined;
	const issueId = !traceId && /^#?\d+$/.test(term) ? term.replace("#", "") : undefined;

	useEffect(() => { if (!open) setSearch(""); }, [open]);

	function go(path: string) {
		onOpenChange(false);
		navigate(path);
	}

	return (
		<Dialog open={open} onOpenChange={onOpenChange}>
			<DialogContent data-command-menu showCloseButton={false} className="top-[5dvh] flex max-h-[90dvh] min-w-0 translate-y-0 flex-col gap-0 overflow-hidden p-0 sm:top-[12dvh] sm:max-h-[76dvh] sm:max-w-xl">
				<DialogHeader className="sr-only">
					<DialogTitle>{t("nav.search")}</DialogTitle>
					<DialogDescription>{t("nav.searchHint")}</DialogDescription>
				</DialogHeader>
				<Command loop label={t("nav.search")} className="h-auto min-h-0 [&_[data-slot=command-item]]:min-h-9 [&_[data-slot=input-group]]:h-10! [&_[cmdk-group-heading]]:truncate">
					<CommandInput className="min-w-0 max-sm:text-base" placeholder={t(org ? "nav.searchPlaceholder" : "shell.globalPlaceholder")} value={search} onValueChange={setSearch} />
					<CommandList className="mt-1 max-h-[min(28rem,55dvh)] overscroll-contain">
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
						{navGroups.map((group) => (
							<CommandGroup key={group.label} heading={group.project ? `${group.label} · ${group.project}` : group.label || t("nav.navigation")}>
								{group.items.map((item) => (
									<CommandItem key={item.title} value={item.title} keywords={[group.label, item.path.split("/").at(-1) ?? ""]} onSelect={() => go(item.path)}>
										{item.icon}{item.title}
										{item.jump && <CommandShortcut>G {item.jump.toUpperCase()}</CommandShortcut>}
									</CommandItem>
								))}
							</CommandGroup>
						))}
						{projects.length > 0 && (
							<CommandGroup heading={t("nav.projects")}>
								{projects.map((project) => (
									<CommandItem key={project.slug} value={`project ${project.name} ${project.slug}`} onSelect={() => go(`/o/${org}/p/${project.slug}`)}>
										<ProjectAvatar name={project.name} slug={project.slug} platform={project.platform} size="sm" /><span className="truncate">{project.name}</span>
										<span className="ml-auto max-w-[42%] truncate font-mono text-xs text-muted-foreground">{project.slug}</span>
									</CommandItem>
								))}
							</CommandGroup>
						)}
						{otherOrganizations.length > 0 && (
							<CommandGroup heading={t("orgs.title")}>
								{otherOrganizations.map((item) => (
									<CommandItem key={item.slug} value={`organization ${item.name} ${item.slug}`} onSelect={() => go(`/o/${item.slug}/overview`)}>
										<EntityAvatar name={item.name} seed={item.slug} size="sm" /><span className="truncate">{item.name}</span>
									</CommandItem>
								))}
							</CommandGroup>
						)}
						<CommandGroup heading={t("nav.preferences")}>
							<CommandItem value="theme toggle" keywords={[t("nav.theme"), t(resolvedTheme === "dark" ? "nav.themeLight" : "nav.themeDark")]} onSelect={() => { setTheme(resolvedTheme === "dark" ? "light" : "dark"); onOpenChange(false); }}>
								{resolvedTheme === "dark" ? <SunIcon /> : <MoonIcon />}
								{t(resolvedTheme === "dark" ? "nav.themeLight" : "nav.themeDark")}
							</CommandItem>
							{supportedLanguages.filter((code) => code !== i18n.resolvedLanguage).map((code) => (
								<CommandItem key={code} value={`language ${code} ${languageNames[code]}`} keywords={[t("account.language")]} onSelect={() => {
									void i18n.changeLanguage(code);
									onOpenChange(false);
								}}>
									<GlobalIcon /><span lang={code}>{languageNames[code]}</span>
								</CommandItem>
							))}
							<CommandItem value="shortcuts help" keywords={[t("nav.shortcuts")]} onSelect={() => { onOpenChange(false); onHelp(); }}>
								<KeyboardIcon />{t("nav.shortcuts")}<CommandShortcut>?</CommandShortcut>
							</CommandItem>
						</CommandGroup>
					</CommandList>
				</Command>
				<div className="flex shrink-0 items-center justify-between gap-2 border-t bg-muted/30 px-3 py-1.5 text-xs text-muted-foreground">
					<span className="hidden items-center gap-1.5 sm:flex"><Kbd>↑</Kbd><Kbd>↓</Kbd>{t("shell.move")}<Kbd className="ml-2">Enter</Kbd>{t("shell.select")}</span>
					<Button size="sm" variant="ghost" onClick={() => { onOpenChange(false); onHelp(); }}><KeyboardIcon />{t("nav.shortcuts")}<Kbd>?</Kbd></Button>
					<Button size="sm" variant="ghost" className="sm:hidden" onClick={() => onOpenChange(false)}>{t("common.close")}</Button>
				</div>
			</DialogContent>
		</Dialog>
	);
}

export function ShortcutsDialog({ navGroups, open, onOpenChange }: { navGroups: SidebarNavGroup[]; open: boolean; onOpenChange: (open: boolean) => void }) {
	const { t } = useTranslation();
	const rows: [string[], string][] = [
		[[modifierKey, "K"], t("nav.search")],
		[[modifierKey, "B"], t("nav.toggleSidebar")],
		[["/"], t("nav.shortcutSearch")],
		[["J"], t("nav.shortcutNext")],
		[["K"], t("nav.shortcutPrevious")],
		[["Enter"], t("nav.shortcutOpen")],
		[["Esc"], t("nav.shortcutClose")],
	];
	for (const item of navGroups.flatMap((group) => group.items)) {
		if (item.jump) rows.push([["G", item.jump.toUpperCase()], item.title]);
	}
	return (
		<Dialog open={open} onOpenChange={onOpenChange}>
			<DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-md">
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
