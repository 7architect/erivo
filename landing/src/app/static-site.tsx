import { guides } from "./guides";
import type { RsbuildPlugin } from "@rsbuild/core";
import { renderToStaticMarkup, renderToString } from "react-dom/server";
import { createI18n, defaultLanguage, type Language } from "@/shared/i18n";
import { localeUrls } from "@/shared/lib/site";
import { App } from "./app";
import { DocumentHead } from "./document-head";

export { getSiteUrl, localeEntries } from "@/shared/lib/site";

export async function renderStaticPage(language: Language, site: URL) {
	const i18n = await createI18n(language);
	const t = i18n.getFixedT(language);
	return {
		language,
		title: "Erivo · " + t("title"),
		head: renderToStaticMarkup(<DocumentHead language={language} site={site} t={t} />),
		body: renderToString(<App i18n={i18n} />),
	};
}

function escapeXml(value: string) {
	return value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;");
}

export function pluginSitemap(site: URL): RsbuildPlugin {
	const urls = localeUrls(site);
	const docs = guides(site);
	const alternate = Object.entries({ ...urls, "x-default": urls[defaultLanguage] })
		.map(([language, url]) => `    <xhtml:link rel="alternate" hreflang="${language}" href="${escapeXml(url)}"/>`).join("\n");
	const locations = Object.values(urls)
		.map(url => `  <url>\n    <loc>${escapeXml(url)}</loc>\n${alternate}\n  </url>`).concat(docs.locations.map(url => `  <url><loc>${escapeXml(url)}</loc></url>`)).join("\n");

	return {
		name: "erivo:sitemap",
		setup(api) {
			api.processAssets({ stage: "additional" }, ({ compilation, sources }) => {
				for (const [file, body] of docs.files) compilation.emitAsset(file, new sources.RawSource(body));
				compilation.emitAsset("robots.txt", new sources.RawSource(
					`User-agent: *\nAllow: /\nSitemap: ${new URL("sitemap.xml", site).href}\n`,
				));
				compilation.emitAsset("sitemap.xml", new sources.RawSource(
					`<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">\n${locations}\n</urlset>\n`,
				));
			});
		},
	};
}
