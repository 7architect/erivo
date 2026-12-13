import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { MagnifierIcon } from "@solar-icons/react/linear/magnifier";
import { AppBreadcrumbs, type Crumb } from "@/components/app-breadcrumbs";
import { CustomSidebarTrigger } from "@/components/custom-sidebar-trigger";
import { ThemeSwitch } from "@/components/theme-switch";
import { LanguageSwitch } from "@/components/language-switch";
import { Button } from "@/shared/ui/button";
import { Kbd, KbdGroup } from "@/shared/ui/kbd";
import { Separator } from "@/shared/ui/separator";

export function AppHeader({ crumbs, account, onSearch }: { crumbs: Crumb[]; account: ReactNode; onSearch: () => void }) {
	const { t } = useTranslation();
	return (
		<header className="sticky top-0 z-20 flex h-(--header-height) shrink-0 items-center justify-between gap-3 border-b bg-background/90 px-3 backdrop-blur-md sm:px-4">
			<div className="flex min-w-0 items-center gap-2">
				<CustomSidebarTrigger />
				<Separator className="h-4 data-[orientation=vertical]:self-center" orientation="vertical" />
				<AppBreadcrumbs pages={crumbs} />
			</div>
			<div className="flex shrink-0 items-center gap-1.5">
				<Button variant="outline" size="sm" onClick={onSearch} className="h-8 gap-2 bg-transparent pr-1.5 pl-2.5 font-normal text-muted-foreground shadow-none hover:text-foreground max-sm:size-8 max-sm:p-0 sm:w-56 sm:justify-start" aria-label={t("nav.search")}>
					<MagnifierIcon />
					<span className="hidden flex-1 text-left sm:inline">{t("nav.searchShort")}</span>
					<KbdGroup className="hidden sm:inline-flex"><Kbd>⌘</Kbd><Kbd>K</Kbd></KbdGroup>
				</Button>
				<LanguageSwitch />
				<ThemeSwitch />
				{account}
			</div>
		</header>
	);
}
