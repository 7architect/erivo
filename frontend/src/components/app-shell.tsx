import type { CSSProperties, ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { AppSidebar } from "@/components/app-sidebar";
import type { SidebarNavGroup } from "@/components/app-shared";
import { cn } from "@/shared/lib/utils";
import { SidebarInset, SidebarProvider } from "@/shared/ui/sidebar";

/**
 * `layout="explorer"` gives the page the whole content area below the header
 * (no gutters, no max width). Wide pages retain their gutters while allowing
 * their tables to reach the edges of the content area.
 */
export function AppShell({
	org,
	pathname,
	navGroups,
	projectSwitcher,
	header,
	layout = "page",
	children,
}: {
	org?: string;
	pathname?: string;
	navGroups: SidebarNavGroup[];
	projectSwitcher?: ReactNode;
	header: ReactNode;
	layout?: "page" | "wide" | "explorer";
	children: ReactNode;
}) {
	const { t } = useTranslation();
	return (
		<SidebarProvider style={{ "--sidebar-width": "clamp(14rem, 17vw, 16rem)" } as CSSProperties}>
			<a href="#page-content" className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-primary focus:px-4 focus:py-2 focus:text-primary-foreground">{t("shell.skip")}</a>
			<AppSidebar projectSwitcher={projectSwitcher} org={org} pathname={pathname} navGroups={navGroups} />
			<SidebarInset className={cn("min-w-0 bg-background", layout === "explorer" && "h-dvh overflow-clip")}>
				{header}
				<div
					id="page-content"
					tabIndex={-1}
					data-layout={layout}
					className={cn(
						"flex w-full min-w-0 flex-1 flex-col scroll-mt-(--header-height) outline-none",
						layout !== "explorer" && "gap-5 px-(--gutter) pt-4 pb-10 sm:pt-6",
						layout === "page" && "mx-auto max-w-[110rem]",
						layout === "explorer" && "min-h-0 overflow-clip",
					)}
				>
					{children}
				</div>
			</SidebarInset>
		</SidebarProvider>
	);
}
