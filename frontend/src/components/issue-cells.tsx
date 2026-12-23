import { useMemo } from "react";
import { UserCircleIcon } from "@solar-icons/react/linear/user-circle";
import { UsersGroupRoundedIcon } from "@solar-icons/react/linear/users-group-rounded";
import { useTranslation } from "react-i18next";
import { ProjectAvatar } from "@/components/project-avatar";
import { StatusBadge } from "@/components/status-badge";
import { UserAvatar } from "@/components/user-avatar";
import { hourlyActivity, type Issue } from "@/entities/issue";

export function IssueSource({ issue }: { issue: Issue }) {
	const { project, platform, shortId, culprit } = issue;
	return (
		<div className="mt-1 flex items-center gap-2 text-xs text-muted-foreground">
			<ProjectAvatar name={project.name} slug={project.slug} platform={platform} size="xs" />
			<span className="max-w-2/3 shrink-0 truncate font-mono" title={project.name}>{shortId}</span>
			{culprit && <span className="truncate border-l pl-2" title={culprit}>{culprit}</span>}
		</div>
	);
}

const priorityColors = { high: "text-destructive", medium: "text-warning", low: "text-info" };

export function IssuePriority({ priority }: Pick<Issue, "priority">) {
	const { t } = useTranslation();
	return (
		<span className="inline-flex items-center gap-1.5 text-xs">
			<span aria-hidden="true" className={`inline-flex items-end gap-0.5 *:w-0.75 *:rounded-xs *:bg-current ${priorityColors[priority]}`}>
				<span className="h-1" />
				<span className={priority === "low" ? "h-2 text-muted-foreground/30" : "h-2"} />
				<span className={priority === "high" ? "h-3" : "h-3 text-muted-foreground/30"} />
			</span>
			{t(`triage.${priority}`)}
		</span>
	);
}

export function IssueStatusBadge({ status }: Pick<Issue, "status">) {
	const { t } = useTranslation();
	return (
		<StatusBadge tone={status === "resolved" ? "success" : status === "unresolved" ? "info" : "neutral"}>
			{t(`issues.inbox.status.${status}`, { defaultValue: status })}
		</StatusBadge>
	);
}

export function IssueAssignee({ assignedTo, label }: Pick<Issue, "assignedTo"> & { label: string }) {
	return (
		<div className="flex items-center gap-1.5 text-xs" title={label}>
			{!assignedTo ? <UserCircleIcon aria-hidden="true" className="size-5 shrink-0 text-muted-foreground" />
				: assignedTo.type === "team" ? <UsersGroupRoundedIcon aria-hidden="true" className="size-5 shrink-0" />
				: <UserAvatar email={label} size="sm" />}
			<span className={assignedTo ? "truncate" : "truncate text-muted-foreground"}>{label}</span>
		</div>
	);
}

export function IssueActivity({ issue, now }: { issue: Issue; now: number }) {
	const { t, i18n } = useTranslation();
	const format = useMemo(() => ({
		time: new Intl.DateTimeFormat(i18n.language, { hour: "2-digit", minute: "2-digit" }),
		number: new Intl.NumberFormat(i18n.language).format,
	}), [i18n.language]);
	const hours = hourlyActivity(issue.stats["24h"], now);
	const total = hours.reduce((sum, hour) => sum + hour.value, 0);
	const peak = Math.max(1, ...hours.map(hour => hour.value));
	const label = t("issues.activityTotal", { total: format.number(total) });
	return (
		<div role="img" aria-label={label} title={label} className="flex items-center gap-2">
			<div className="flex h-6 w-18 shrink-0 items-end gap-px">
				{hours.map(({ at, value }) => (
					<span key={at} className="min-h-0.5 flex-1 rounded-t-xs bg-chart-2 hover:bg-primary data-[empty=true]:bg-muted-foreground/30"
						data-empty={value === 0} style={{ height: `${value / peak * 100}%` }}
						title={value ? `${format.time.format(at)} · ${format.number(value)}` : undefined} />
				))}
			</div>
			<span className="truncate text-xs tabular-nums text-muted-foreground">{format.number(total)}</span>
		</div>
	);
}
