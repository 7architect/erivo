import { createRoot } from "react-dom/client";
import "@fontsource-variable/geist/wght.css";
import "@fontsource-variable/geist-mono/wght.css";
import { App } from "@/app/app";
import { translationsReady } from "@/shared/i18n";
import "@/app/styles/globals.css";

void translationsReady.then(() => {
	createRoot(document.getElementById("root")!).render(<App />);
});
