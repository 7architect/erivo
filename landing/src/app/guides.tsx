import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { Marked } from "marked";
import hljs from "highlight.js/lib/common";
import { localePath, repositoryUrl } from "@/shared/lib/site";

const labels = {
  en: { docs: "Documentation", search: "Search the guides", headings: "On this page", copy: "Copy", done: "Copied", theme: "Toggle theme", next: "Next", empty: "No matches" },
  ru: { docs: "Документация", search: "Поиск по документации", headings: "На этой странице", copy: "Копировать", done: "Готово", theme: "Сменить тему", next: "Далее", empty: "Нет совпадений" },
};

type Locale = keyof typeof labels;
const pages = ["docs", "installation", "production", "configuration", "platforms", "features", "migration", "api", "troubleshooting", "comparisons", "benchmarks", "changelog"];

function readArticle(slug: string, language: Locale) {
  const source = readFileSync(`content/${language}/${slug}.md`, "utf8");
  const [heading, ...lines] = source.trim().split("\n");
  const title = heading.replace(/^# /, "");
  const path = ["docs", "benchmarks", "comparisons", "changelog"].includes(slug) ? slug + "/" : "docs/" + slug + "/";
  const toc: { text: string; id: string }[] = [];
  const parser = new Marked({
    renderer: {
      heading({ text, depth }) {
        const id = text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "-").replace(/-$/, "");
        if (depth === 2) toc.push({ id, text });
        return `<h${depth} id="${id}"><a href="#${id}">${text}</a></h${depth}>`;
      },
      code({ text, lang }) {
        const language = lang && hljs.getLanguage(lang) ? lang : "plaintext";
        return `<pre><code>${hljs.highlight(text, { language }).value}</code></pre>`;
      },
    },
  });
  const html = parser.parse(lines.join("\n"), { async: false });
  return { title, path, toc, html, source };
}

export function guides(site: URL) {
  const files = new Map<string, string>();
  const locations: string[] = [];
  for (const language of ["en", "ru"] as const) {
    const t = labels[language];
    const articles = pages.map(slug => readArticle(slug, language));
    const base = localePath(language);
    files.set(base + "search.json", JSON.stringify(articles.map(({ title, path, source }) => ({ title, path, source }))));
    articles.forEach(({ title, path, toc, html }, index) => {
      const prefix = "../".repeat(path.split("/").length - 1);
      const root = language === "ru" ? prefix + "../" : prefix;
      const canonical = new URL(base + path, site).href;
      locations.push(canonical);
      const next = articles[index + 1];
      const nav = <nav>{articles.map(item => (
        <a key={item.path} href={prefix + item.path} aria-current={path === item.path ? "page" : undefined}>{item.title}</a>
      ))}</nav>;
      const document = (
        <html lang={language}>
          <head>
            <meta charSet="utf-8" />
            <meta name="viewport" content="width=device-width, initial-scale=1" />
            <title>{title + " · Erivo"}</title>
            <link rel="canonical" href={canonical} />
            <link rel="alternate" hrefLang="ru" href={new URL("ru/" + path, site).href} />
            <link rel="alternate" hrefLang="en" href={new URL(path, site).href} />
            <link rel="stylesheet" href={root + "assets/guides.css"} />
            <link rel="icon" href={root + "assets/img/favicon.ico"} />
            <script defer src={root + "assets/guides.js"} />
          </head>
          <body data-prefix={prefix} data-copy={t.copy} data-done={t.done} data-empty={t.empty}>
            <header><div>
              <a className="brand" href={prefix}><img src={root + "assets/img/logo.svg"} alt="Erivo" width="104" /></a>
              <a className="section" href={prefix + "docs/"}>{t.docs}</a>
              <a href={repositoryUrl}>GitHub ↗</a>
              <a href={root + (language === "en" ? "ru/" : "") + path}>{language === "en" ? "RU" : "EN"}</a>
              <button id="theme" aria-label={t.theme}>◐</button>
            </div></header>
            <div className="frame">
              <aside>
                <input type="search" placeholder={t.search} aria-label={t.search} />
                <div id="matches" aria-live="polite" />
                <details><summary>{t.docs}</summary>{nav}</details>
                {nav}
              </aside>
              <main>
                <div className="eyebrow">Erivo / {t.docs}</div>
                <h1>{title}</h1>
                <article dangerouslySetInnerHTML={{ __html: html }} />
                {next && <a className="next" href={prefix + next.path}>{t.next} · {next.title} →</a>}
              </main>
              <nav className="outline"><strong>{t.headings}</strong>{toc.map(item => <a key={item.id} href={"#" + item.id}>{item.text}</a>)}</nav>
            </div>
          </body>
        </html>
      );
      files.set(base + path + "index.html", "<!doctype html>" + renderToStaticMarkup(document));
    });
  }
  return { files, locations };
}
