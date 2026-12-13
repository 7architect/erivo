import { defaultLanguage, supportedLanguages, type Language } from "@/shared/i18n";

export const repositoryUrl = "https://github.com/yaroslavlky/erivo";

export function localePath(language: Language) {
  return language === defaultLanguage ? "" : language.toLowerCase() + "/";
}

export const localeEntries = Object.fromEntries(
  supportedLanguages.map(language => [localePath(language) + "index", language]),
);

export function localeUrls(base: URL) {
  return Object.fromEntries(
    supportedLanguages.map(language => [language, new URL(localePath(language), base).href]),
  );
}

export function localeAssetPrefix(language: Language) {
	return language === defaultLanguage ? "./" : "../";
}

export function getSiteUrl(value = "https://yaroslavlky.github.io/erivo/") {
	const url = new URL(value);
	if (!["https:", "http:"].includes(url.protocol) || url.search || url.hash || url.username || url.password) {
		throw new Error("LANDING_URL must be an HTTP(S) base URL without credentials, query, or fragment.");
	}
	if (!url.pathname.endsWith("/")) url.pathname += "/";
	return url;
}
