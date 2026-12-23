import { defineConfig } from "@rsbuild/core";
import { createJiti } from "@rsbuild/core/jiti";
import { pluginReact } from "@rsbuild/plugin-react";

const load = createJiti(import.meta.url, { jsx: { runtime: "automatic" }, tsconfigPaths: true });
const { renderStaticPage, pluginSitemap, getSiteUrl, localeEntries } =
	await load.import<typeof import("./src/app/static-site")>("./src/app/static-site.tsx");
const site = getSiteUrl(process.env.LANDING_URL);

export default defineConfig({
	plugins: [pluginReact(), pluginSitemap(site)],
	source: {
		entry: Object.fromEntries(Object.keys(localeEntries).map(name => [name, "./src/main.tsx"])),
	},
	html: {
		template: "./index.html",
		templateParameters: async (parameters, { entryName }) => {
			const language = localeEntries[entryName as keyof typeof localeEntries];
			return { ...parameters, ...await renderStaticPage(language, site) };
		},
	},
	output: {
		assetPrefix: "auto",
	},
	dev: {
		watchFiles: { paths: ["src/**/*.tsx", "src/shared/i18n/*.json"], type: "restart" },
	},
	server: {
		port: 4173,
		publicDir: [{ name: "public" }, { name: ".guides" }],
		htmlFallback: false,
	},
});
