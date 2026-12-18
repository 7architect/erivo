import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { MagnifierIcon } from "@solar-icons/react/linear/magnifier";
import { AppBreadcrumbs, type Crumb } from "@/components/app-breadcrumbs";
import { modifierKey } from "@/components/app-shared";
import { SidebarTrigger, useSidebar } from "@/shared/ui/sidebar";
import { ThemeSwitch } from "@/components/theme-switch";
import { LanguageSwitch } from "@/components/language-switch";
import { Button } from "@/shared/ui/button";
import { Kbd, KbdGroup } from "@/shared/ui/kbd";
import { Separator } from "@/shared/ui/separator";

export function AppHeader({ crumbs, account, onSearch }: { crumbs: Crumb[]; account: ReactNode; onSearch: () => void }) {
	const { t } = useTranslation();
	const { isMobile } = useSidebar();
	return (
		<header className="sticky top-0 z-20 flex h-(--header-height) shrink-0 items-center justify-between gap-1 border-b bg-background/90 px-2 backdrop-blur-md sm:px-4">
			<div className="flex min-w-0 items-center gap-2">
				<SidebarTrigger aria-label={t("nav.toggleSidebar")} title={`${t("nav.toggleSidebar")} (${modifierKey}+B)`} className="size-9 md:size-8" />
				<Separator className="hidden data-vertical:h-4 sm:block data-[orientation=vertical]:self-center" orientation="vertical" />
				<AppBreadcrumbs pages={crumbs} />
			</div>
			<div className="flex shrink-0 items-center gap-1.5">
				<Button variant="outline" size="sm" onClick={onSearch} className="h-8 gap-2 bg-transparent pr-1.5 pl-2.5 font-normal text-muted-foreground shadow-none hover:text-foreground max-lg:size-9 max-lg:p-0 lg:w-56 lg:justify-start xl:w-72" aria-haspopup="dialog" aria-keyshortcuts="Control+k Meta+k" aria-label={t("nav.search")}>
					<MagnifierIcon />
					<span className="hidden flex-1 text-left lg:inline">{t("nav.search")}</span>
					<KbdGroup className="hidden lg:inline-flex"><Kbd>{modifierKey}</Kbd><Kbd>K</Kbd></KbdGroup>
				</Button>
				{!isMobile && <><LanguageSwitch /><ThemeSwitch /></>}
				{account}
			</div>
		</header>
	);
}
