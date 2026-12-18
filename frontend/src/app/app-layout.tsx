import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useMatch, useLocation, useMatches, Outlet } from "react-router";
import { AccountMenu } from "@/blocks/account-menu";
import { CommandMenu, ShortcutsDialog, useCommandMenuHotkeys } from "@/blocks/command-menu";
import { useActiveProject } from "@/blocks/project-context";
import { ProjectSwitcher } from "@/blocks/project-switcher";
import type { Crumb } from "@/components/app-breadcrumbs";
import { AppHeader } from "@/components/app-header";
import { AppShell } from "@/components/app-shell";
import { isNavItemActive, useNavGroups } from "@/components/app-shared";

export type RouteHandle = { layout?: React.ComponentProps<typeof AppShell>["layout"] };

const projectSections: Record<string, string> = { "debug-files": "debugFiles", traces: "transactions" };

export function AppLayout() {
	const { t } = useTranslation();
	const { pathname, search } = useLocation();
	const matches = useMatches();
	const match = useMatch("/o/:org/*");
	const org = match?.params.org;
	const { project, inProject } = useActiveProject(org, pathname, search);
	const navGroups = useNavGroups(org, project);
	const [commandOpen, setCommandOpen] = useState(false);
	const [helpOpen, setHelpOpen] = useState(false);
	const openCommand = useCallback(() => setCommandOpen((open) => !open), []);
	const openHelp = useCallback(() => setHelpOpen(true), []);
	useCommandMenuHotkeys(navGroups, openCommand, openHelp);
	useEffect(() => { if (org) localStorage.setItem("erivo.recentOrg", org); }, [org]);

	const layout = [...matches].reverse().map((item) => (item.handle as RouteHandle | undefined)?.layout).find(Boolean) ?? "page";
	const active = navGroups.flatMap((group) => group.items).find((item) => isNavItemActive(item, pathname));
	const crumbs: Crumb[] = [];
	const projectSwitcher = org && project && <ProjectSwitcher org={org} project={project.slug} pathname={inProject ? pathname : `/o/${org}/projects`} />;
	if (org && inProject && project) {
		const [, , , , , section] = pathname.split("/");
		crumbs.push({ node: projectSwitcher, title: project.name, path: section ? `/o/${org}/p/${project.slug}` : undefined });
		if (section) {
			const sectionPath = `/o/${org}/p/${project.slug}/${section === "traces" ? "transactions" : section}`;
			crumbs.push({ title: t(`projects.tabs.${projectSections[section] ?? section}`), path: pathname === sectionPath ? undefined : sectionPath });
		}
	} else if (active) {
		const path = active.path;
		crumbs.push({ title: active.title, icon: active.icon, path: pathname === path ? undefined : path });
		const params = matches.at(-1)?.params;
		if (params?.issueId) crumbs.push({ title: `#${params.issueId}` });
		if (params?.version) crumbs.push({ title: params.version });
	}

	return (
		<AppShell
			org={org}
			pathname={pathname}
			navGroups={navGroups}
			projectSwitcher={projectSwitcher}
			layout={layout}
			header={<AppHeader crumbs={crumbs} account={<AccountMenu />} onSearch={openCommand} />}
		>
			<Outlet />
			<CommandMenu org={org} navGroups={navGroups} open={commandOpen} onOpenChange={setCommandOpen} onHelp={openHelp} />
			<ShortcutsDialog navGroups={navGroups} open={helpOpen} onOpenChange={setHelpOpen} />
		</AppShell>
	);
}
