import { Fragment, type ReactNode } from "react";
import { Link } from "react-router";
import { useSidebar } from "@/shared/ui/sidebar";
import { Breadcrumb, BreadcrumbItem, BreadcrumbLink, BreadcrumbList, BreadcrumbPage, BreadcrumbSeparator } from "@/shared/ui/breadcrumb";

export type Crumb = { title?: string; icon?: ReactNode; path?: string; node?: ReactNode };

export function AppBreadcrumbs({ pages }: { pages: Crumb[] }) {
	const { isMobile, open } = useSidebar();
	if (!pages.length) return null;
	return (
		<Breadcrumb className="min-w-0">
			<BreadcrumbList className="flex-nowrap gap-1 text-[13px] sm:gap-1">
				{pages.map(({ title, icon, path, node }, index) => (
					<Fragment key={path ?? title}>
						{index > 0 && <BreadcrumbSeparator className="shrink-0 text-muted-foreground/50" />}
						<BreadcrumbItem className={index < pages.length - 1 ? "min-w-0 max-w-56" : "min-w-0"}>
							{node && (isMobile || !open) ? node : (path
								? <BreadcrumbLink asChild><Link className="flex min-w-0 items-center gap-1.5 [&>svg]:size-4" to={path}>{icon}<span className="truncate">{title}</span></Link></BreadcrumbLink>
								: <BreadcrumbPage className="flex min-w-0 items-center gap-1.5 font-medium [&>svg]:size-4 [&>svg]:text-muted-foreground">{icon}<span className="truncate">{title}</span></BreadcrumbPage>)}
						</BreadcrumbItem>
					</Fragment>
				))}
			</BreadcrumbList>
		</Breadcrumb>
	);
}
