import i18next, { type BackendModule } from "i18next";
import { initReactI18next } from "react-i18next";
import en from "@/shared/i18n/en.json";

export const languageNames = {
	en: "English",
	ru: "Русский",
	es: "Español",
	"pt-BR": "Português (Brasil)",
	fr: "Français",
	de: "Deutsch",
	"zh-CN": "简体中文",
} as const;

export type Language = keyof typeof languageNames;
export const supportedLanguages = Object.keys(languageNames) as Language[];

const dictionaries: BackendModule = {
	type: "backend",
	init() {},
	async read(language, _namespace, callback) {
		try {
			const dictionary = await import(`./${language}.json`);
			callback(null, dictionary.default);
		} catch (error) {
			callback(error instanceof Error ? error : String(error), false);
		}
	},
};

const preferred = localStorage.getItem("erivo.language");
i18next.on("languageChanged", () => {
	const current = i18next.resolvedLanguage ?? "en";
	document.documentElement.lang = current;
	localStorage.setItem("erivo.language", current);
});

export const translationsReady = i18next.use(dictionaries).use(initReactI18next).init({
	resources: { en: { translation: en } },
	partialBundledLanguages: true,
	load: "currentOnly",
	lng: preferred && Object.hasOwn(languageNames, preferred) ? preferred : "en",
	fallbackLng: "en",
	supportedLngs: supportedLanguages,
	interpolation: { escapeValue: false },
});

export { i18next };
