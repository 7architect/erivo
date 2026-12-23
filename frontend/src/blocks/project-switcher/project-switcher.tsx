import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";
import { AltArrowDownIcon } from "@solar-icons/react/linear/alt-arrow-down";
import { CheckReadIcon } from "@solar-icons/react/linear/check-read";
import { FolderIcon } from "@solar-icons/react/linear/folder";
import { projectsQuery } from "@/entities/project";
import { ProjectAvatar } from "@/components/project-avatar";
import { Button } from "@/shared/ui/button";
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, CommandSeparator } from "@/shared/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/shared/ui/popover";

/** Detail routes (a trace, a replay) belong to one project, so switching opens the section list instead. */
const listSections: Record<string, string> = { traces: "transactions", transactions: "transactions", replays: "replays", profiles: "profiles" };

export function ProjectSwitcher({ org, project, pathname }: { org: string; project?: string; pathname?: string }) {
	const { t } = useTranslation();
	const navigate = useNavigate();
	const [open, setOpen] = useState(false);
	const { data: projects = [] } = useQuery(projectsQuery(org));
	const current = projects.find((item) => item.slug === project);
	const name = current?.name ?? project ?? t("projects.select");

	function choose(slug: string) {
		setOpen(false);
		const [, , , , , section, detail] = pathname?.split("/") ?? [];
		const target = section ? (detail ? listSections[section] ?? section : section) : "";
		navigate(`/o/${org}/p/${slug}${target ? `/${target}` : ""}`);
	}

	return (
		<Popover open={open} onOpenChange={setOpen}>
			<PopoverTrigger asChild>
				<Button variant="ghost" size="sm" className="h-7 min-w-0 gap-2 px-1.5 font-medium" aria-label={`${t("nav.switchProject")}: ${name}`}>
					{project ? <ProjectAvatar name={name} slug={project} platform={current?.platform} size="xs" /> : <FolderIcon />}
					<span className="truncate">{name}</span>
					<AltArrowDownIcon className="size-3 text-muted-foreground" />
				</Button>
			</PopoverTrigger>
			<PopoverContent className="w-64 p-0" align="start">
				<Command label={t("nav.switchProject")}>
					<CommandInput placeholder={t("projects.search")} />
					<CommandList>
						<CommandEmpty>{t("common.noResults")}</CommandEmpty>
						<CommandGroup>
							{projects.map((item) => (
								<CommandItem key={item.slug} value={`${item.name} ${item.slug}`} onSelect={() => choose(item.slug)} className="gap-2.5">
									<ProjectAvatar name={item.name} slug={item.slug} platform={item.platform} size="sm" />
									<span className="min-w-0 flex-1 truncate">{item.name}</span>
									{item.slug === project && <CheckReadIcon className="text-primary" />}
								</CommandItem>
							))}
						</CommandGroup>
						<CommandSeparator />
						<CommandGroup>
							<CommandItem onSelect={() => { setOpen(false); navigate(`/o/${org}/projects`); }} className="gap-2.5">
								<FolderIcon />{t("nav.projects")}
							</CommandItem>
						</CommandGroup>
					</CommandList>
				</Command>
			</PopoverContent>
		</Popover>
	);
}
