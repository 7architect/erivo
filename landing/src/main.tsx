import "@fontsource-variable/geist/wght.css";
import { hydrateRoot } from "react-dom/client";
import { App } from "@/app/app";
import "@/app/styles/globals.css";
import { createI18n, type Language } from "@/shared/i18n";
import "@/pages/landing/landing.css";

const language = document.documentElement.lang as Language;
const root = document.getElementById("root");
if (root) {
  void createI18n(language).then(i18n => hydrateRoot(root, <App i18n={i18n} />));
}
