import { useTranslation } from "react-i18next";
import type { Language } from "@/shared/i18n";
import { localeAssetPrefix, localePath, repositoryUrl } from "@/shared/lib/site";

export function useLanding() {
  const { t, i18n } = useTranslation();
  const language = i18n.language as Language;
  const root = localeAssetPrefix(language);
  const assets = root + "assets/";
  const guideLanguage = language === "ru" ? "ru" : "en";
  const guides = root + localePath(guideLanguage);
  return { t, language, assets, root, guides, repo: repositoryUrl };
}
