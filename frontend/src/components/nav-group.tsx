import type { ReactNode } from "react";
import { Link } from "react-router";
import { isNavItemActive, type SidebarNavGroup } from "@/components/app-shared";
import {
	SidebarGroup,
	SidebarGroupLabel,
	SidebarMenu,
	SidebarMenuButton,
	SidebarMenuItem,
	useSidebar,
} from "@/shared/ui/sidebar";

export function NavGroup({
	label,
	project,
	switcher,
	items,
	pathname,
}: SidebarNavGroup & { pathname?: string; switcher?: ReactNode }) {
	const { isMobile, setOpenMobile } = useSidebar();
	const closeMobile = () => { if (isMobile) setOpenMobile(false); };
	return (
		<SidebarGroup role="group" aria-label={label || undefined} className="py-1 not-first:mt-2 not-first:border-t not-first:border-sidebar-border not-first:pt-2">
			{label && <SidebarGroupLabel className="h-6 text-[11px] font-semibold tracking-wider text-sidebar-foreground/75 uppercase">{label}</SidebarGroupLabel>}
			{switcher && <div className="mb-1 flex min-w-0 group-data-[collapsible=icon]:hidden [&>button]:h-8 [&>button]:w-full [&>button]:justify-start [&>button]:bg-sidebar-accent/60 [&>button>svg:last-child]:ml-auto">{switcher}</div>}
			<SidebarMenu className="gap-px">
				{items.map((item) => {
					const active = isNavItemActive(item, pathname);
					return (
						<SidebarMenuItem key={item.title}>
							<SidebarMenuButton
								asChild
								isActive={active}
								tooltip={project ? `${project} · ${item.title}` : item.title}
								className="h-10 gap-2.5 text-sidebar-foreground md:h-8 md:text-[13px] data-active:bg-sidebar-primary/12 data-active:font-semibold data-active:text-sidebar-accent-foreground data-active:inset-ring data-active:inset-ring-sidebar-primary/20 [&_svg]:text-sidebar-foreground/75 data-active:[&_svg]:text-sidebar-primary"
							>
								<Link to={item.path} onClick={closeMobile} aria-label={item.title} aria-current={active ? "page" : undefined}>
									{item.icon}
									<span className="group-data-[collapsible=icon]:hidden">{item.title}</span>
								</Link>
							</SidebarMenuButton>
						</SidebarMenuItem>
					);
				})}
			</SidebarMenu>
		</SidebarGroup>
	);
}
