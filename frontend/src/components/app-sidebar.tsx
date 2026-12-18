import { useEffect, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { AltArrowDownIcon } from "@solar-icons/react/linear/alt-arrow-down";
import { CloseCircleIcon } from "@solar-icons/react/linear/close-circle";
import { OrgSwitcher } from "@/blocks/org-switcher";
import { LanguageSwitch } from "@/components/language-switch";
import { ThemeSwitch } from "@/components/theme-switch";
import { Logo } from "@/components/logo";
import { NavGroup } from "@/components/nav-group";
import { isNavItemActive, type SidebarNavGroup } from "@/components/app-shared";
import { Button } from "@/shared/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/shared/ui/collapsible";
import { Sidebar, SidebarContent, SidebarHeader, useSidebar } from "@/shared/ui/sidebar";

export function AppSidebar({ org, pathname, navGroups, projectSwitcher }: {
	org?: string;
	pathname?: string;
	navGroups: SidebarNavGroup[];
	projectSwitcher?: ReactNode;
}) {
	const { t } = useTranslation();
	const { isMobile, setOpenMobile } = useSidebar();
	useEffect(() => { setOpenMobile(false); }, [pathname, setOpenMobile]);

	return (
		<Sidebar collapsible="icon" variant="sidebar">
			<SidebarHeader className="gap-0 px-2 pt-0 pb-2">
				<div className="flex h-(--header-height) items-center justify-between px-2 group-data-[collapsible=icon]:justify-center">
					<Link to={org ? `/o/${org}/overview` : "/"} onClick={() => setOpenMobile(false)}>
						<Logo className="h-4 w-auto group-data-[collapsible=icon]:hidden" />
						<img src="/brand/erivo-icon-white.svg" width={26} height={26} alt="Erivo" className="hidden invert group-data-[collapsible=icon]:block dark:invert-0" />
					</Link>
					{isMobile && <Button variant="ghost" size="icon" aria-label={t("common.close")} onClick={() => setOpenMobile(false)}><CloseCircleIcon /></Button>}
				</div>
				{org && <div className="rounded-lg border border-sidebar-border bg-background group-data-[collapsible=icon]:border-transparent group-data-[collapsible=icon]:bg-transparent"><OrgSwitcher org={org} pathname={pathname} /></div>}
			</SidebarHeader>
			<SidebarContent className="overscroll-contain pb-3 [scrollbar-width:thin]">
				<nav aria-label={t("nav.navigation")}>
					{navGroups.map((group) => {
						const switcher = group.project ? projectSwitcher : null;
						if (!isMobile || !group.label || navGroups.length === 1) {
							return <NavGroup key={group.label} {...group} pathname={pathname} switcher={switcher} />;
						}
						const active = group.items.some((item) => isNavItemActive(item, pathname));
						return (
							<Collapsible key={group.label} defaultOpen={active} className="border-t border-sidebar-border py-1">
								<CollapsibleTrigger asChild>
									<Button variant="ghost" className="group/section h-11 w-full justify-start gap-2 px-4 text-sidebar-foreground">
										{group.label}
										{group.project && <span className="truncate text-xs text-muted-foreground">{group.project}</span>}
										<AltArrowDownIcon className="ml-auto text-muted-foreground transition-transform group-aria-expanded/section:rotate-180" />
									</Button>
								</CollapsibleTrigger>
								<CollapsibleContent>
									<NavGroup {...group} label="" pathname={pathname} switcher={switcher} />
								</CollapsibleContent>
							</Collapsible>
						);
					})}
				</nav>
				{isMobile && <div className="mt-auto flex items-center gap-1 border-t px-4 pt-2 text-xs text-muted-foreground">
					<span className="mr-auto">{t("nav.preferences")}</span>
					<LanguageSwitch />
					<ThemeSwitch />
				</div>}
			</SidebarContent>
		</Sidebar>
	);
}
