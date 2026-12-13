import { GlobalIcon } from "@solar-icons/react/linear/global";
import { useTranslation } from "react-i18next";
import { languageNames, supportedLanguages } from "@/shared/i18n";
import { Button } from "@/shared/ui/button";
import {
	DropdownMenu,
	DropdownMenuContent,
	DropdownMenuRadioGroup,
	DropdownMenuRadioItem,
	DropdownMenuTrigger,
} from "@/shared/ui/dropdown-menu";

export function LanguageSwitch() {
	const { t, i18n } = useTranslation();
	return (
		<DropdownMenu>
			<DropdownMenuTrigger asChild>
				<Button variant="ghost" size="icon-sm" className="text-muted-foreground" aria-label={t("account.language")}>
					<GlobalIcon />
				</Button>
			</DropdownMenuTrigger>
			<DropdownMenuContent align="end" className="w-48">
				<DropdownMenuRadioGroup value={i18n.resolvedLanguage} onValueChange={(language) => void i18n.changeLanguage(language)}>
					{supportedLanguages.map((code) => (
						<DropdownMenuRadioItem key={code} value={code} lang={code}>
							{languageNames[code]}
						</DropdownMenuRadioItem>
					))}
				</DropdownMenuRadioGroup>
			</DropdownMenuContent>
		</DropdownMenu>
	);
}
