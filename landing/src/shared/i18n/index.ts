import { createInstance } from "i18next";
import { initReactI18next } from "react-i18next";
import en from "./en.json";
import ru from "./ru.json";
import de from "./de.json";
import fr from "./fr.json";
import es from "./es.json";
import pt from "./pt-BR.json";
import zh from "./zh-CN.json";

export const languages = {
  en: "English", ru: "Русский", es: "Español", "pt-BR": "Português (Brasil)",
  "zh-CN": "简体中文", fr: "Français", de: "Deutsch",
};
export type Language = keyof typeof languages;
export const supportedLanguages = Object.keys(languages) as Language[];
export const defaultLanguage: Language = "en";
const dictionaries = { en, ru, de, fr, es, "pt-BR": pt, "zh-CN": zh } satisfies Record<Language, typeof en>;

declare module "i18next" {
  interface CustomTypeOptions {
    resources: { translation: typeof en };
  }
}

export async function createI18n(language: Language) {
  const instance = createInstance();
  await instance.use(initReactI18next).init({
    resources: { [language]: { translation: dictionaries[language] } },
    lng: language,
    fallbackLng: false,
    load: "currentOnly",
    interpolation: { escapeValue: false },
  });
  return instance;
}
