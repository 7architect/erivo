import type { ReactNode } from "react";
import { cn } from "@/shared/lib/utils";

/**
 * Compact page title: the heading and the page actions share one row, the
 * description is a single quiet line. `meta` holds inline facts (ids, badges).
 */
export function PageHeader({
  eyebrow,
  title,
  description,
  meta,
  actions,
  className,
}: {
  eyebrow?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <header
      data-slot="page-header"
      className={cn("flex flex-wrap items-start justify-between gap-x-6 gap-y-3", className)}
    >
      <div data-slot="page-header-heading" className="min-w-0 flex-1">
        {eyebrow && (
          <div data-slot="page-header-eyebrow" className="mb-2 flex items-center gap-2 text-xs font-medium text-muted-foreground">
            {eyebrow}
          </div>
        )}
        <h1 className="m-0 text-[1.375rem] leading-7 font-semibold tracking-tight text-pretty md:text-[1.625rem] md:leading-8 wrap-anywhere text-foreground">
          {title}
        </h1>
        {description && (
          <p className="m-0 mt-1 max-w-3xl text-sm leading-5 text-pretty text-muted-foreground">
            {description}
          </p>
        )}
        {meta && <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-muted-foreground">{meta}</div>}
      </div>
      {actions && (
        <div data-slot="page-header-actions" className="flex flex-wrap items-center gap-2">
          {actions}
        </div>
      )}
    </header>
  );
}
