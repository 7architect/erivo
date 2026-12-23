import type { ReactNode } from "react";
import { matchPath } from "react-router";
import { useTranslation } from "react-i18next";
import { BugIcon } from "@solar-icons/react/linear/bug";
import { ChartIcon } from "@solar-icons/react/linear/chart";
import { ClipboardListIcon } from "@solar-icons/react/linear/clipboard-list";
import { CompassIcon } from "@solar-icons/react/linear/compass";
import { DocumentTextIcon } from "@solar-icons/react/linear/document-text";
import { FolderIcon } from "@solar-icons/react/linear/folder";
import { Home2Icon } from "@solar-icons/react/linear/home-2";
import { PulseIcon } from "@solar-icons/react/linear/pulse";
import { RocketIcon } from "@solar-icons/react/linear/rocket";
import { SettingsIcon } from "@solar-icons/react/linear/settings";
import { UserCircleIcon } from "@solar-icons/react/linear/user-circle";
import { UsersGroupRoundedIcon } from "@solar-icons/react/linear/users-group-rounded";
import { UsersGroupTwoRoundedIcon } from "@solar-icons/react/linear/users-group-two-rounded";
import { BellIcon } from "@solar-icons/react/linear/bell";
import { VideoLibraryIcon } from "@solar-icons/react/linear/video-library";
import { WidgetIcon } from "@solar-icons/react/linear/widget";
import { StopwatchIcon } from "@solar-icons/react/linear/stopwatch";
import { GraphUpIcon } from "@solar-icons/react/linear/graph-up";
import { FireIcon } from "@solar-icons/react/linear/fire";
import { ClockCircleIcon } from "@solar-icons/react/linear/clock-circle";
import { HeartPulseIcon } from "@solar-icons/react/linear/heart-pulse";
import { CodeScanIcon } from "@solar-icons/react/linear/code-scan";

export type SidebarNavItem = {
	title: string;
	path: string;
	icon: ReactNode;
	related?: string[];
	jump?: string;
};

export type SidebarNavGroup = {
	label: string;
	project?: string | null;
	items: SidebarNavItem[];
};

export function isNavItemActive(item: SidebarNavItem, pathname?: string) {
	if (!pathname) return false;
	const current = pathname.replace(/\/$/, "") || "/";
	return current === item.path || current.startsWith(`${item.path}/`) || Boolean(item.related?.some((pattern) => matchPath(pattern, current)));
}

export const modifierKey = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl";

export function useNavGroups(org?: string, project?: { slug: string; name: string }): SidebarNavGroup[] {
	const { t } = useTranslation();

	if (!org) {
		return [
			{
				label: t("nav.workspace"),
				items: [
					{ title: t("nav.organizations"), path: "/", icon: <FolderIcon /> },
					{ title: t("nav.account"), path: "/account", icon: <UserCircleIcon /> },
				],
			},
		];
	}
	const base = `/o/${org}`;
	const groups: SidebarNavGroup[] = [
		{
			label: "",
			items: [
				{ title: t("nav.overview"), path: `${base}/overview`, icon: <Home2Icon />, jump: "o" },
				{ title: t("nav.issues"), path: `${base}/issues`, icon: <BugIcon />, jump: "i" },
				{ title: t("nav.logs"), path: `${base}/logs`, icon: <DocumentTextIcon />, jump: "l" },
				{ title: t("nav.live"), path: `${base}/live`, icon: <PulseIcon /> },
				{ title: t("nav.dashboards"), path: `${base}/dashboards`, icon: <WidgetIcon />, jump: "d" },
				{ title: t("nav.releases"), path: `${base}/releases`, icon: <RocketIcon />, jump: "r" },
				{ title: t("nav.crons"), path: `${base}/monitors`, icon: <ClockCircleIcon /> },
			],
		},
	];
	if (project) {
		const root = `${base}/p/${project.slug}`;
		groups.push({
			label: t("nav.groups.projectExplore"),
			project: project.name,
			items: [
				{ title: t("projects.tabs.discover"), path: `${root}/discover`, icon: <CompassIcon /> },
				{
					title: t("nav.performance"), path: `${root}/transactions`, icon: <StopwatchIcon />, jump: "p",
					related: [`${root}/traces/:traceId`],
				},
				{ title: t("nav.metrics"), path: `${root}/metrics`, icon: <GraphUpIcon /> },
				{ title: t("nav.profiles"), path: `${root}/profiles`, icon: <FireIcon /> },
				{ title: t("nav.replays"), path: `${root}/replays`, icon: <VideoLibraryIcon /> },
				{ title: t("nav.uptime"), path: `${root}/uptime`, icon: <HeartPulseIcon /> },
				{ title: t("nav.alerts"), path: `${root}/alerts`, icon: <BellIcon /> },
				{
					title: t("nav.projectSettings"), path: `${root}/settings`, icon: <CodeScanIcon />,
					related: [`${root}/keys`, `${root}/ownership`, `${root}/debug-files`],
				},
			],
		});
	} else {
		groups.push({ label: t("nav.groups.projectExplore"), project: null, items: [] });
	}
	groups.push({
		label: t("nav.groups.organization"),
		items: [
			{ title: t("nav.projects"), path: `${base}/projects`, icon: <FolderIcon />, related: [`${base}/p/:project`] },
			{ title: t("nav.stats"), path: `${base}/stats`, icon: <ChartIcon /> },
			{ title: t("nav.members"), path: `${base}/members`, icon: <UsersGroupRoundedIcon /> },
			{ title: t("nav.teams"), path: `${base}/teams`, icon: <UsersGroupTwoRoundedIcon /> },
			{ title: t("nav.audit"), path: `${base}/audit`, icon: <ClipboardListIcon /> },
			{ title: t("nav.settings"), path: `${base}/settings`, icon: <SettingsIcon />, jump: "s", related: [`${base}/sso`] },
		],
	});
	return groups;
}
