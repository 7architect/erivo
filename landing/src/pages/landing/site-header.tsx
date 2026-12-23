import { languages, supportedLanguages } from "@/shared/i18n";
import { localePath } from "@/shared/lib/site";
import { useRef } from "react";
import { useLanding } from "./use-landing";

export function SiteHeader() {
  const { assets, repo, t, language, root, guides } = useLanding();
  const mobileMenu = useRef<HTMLDetailsElement>(null);
  const links = [
    { href: "#features", label: t("featuresNav") },
    { href: "#quickstart", label: t("quickstartNav") },
    { href: "#editions", label: "Lite & Pro" },
    { href: guides + "docs/", label: t("docs") },
    { href: guides + "docs/benchmarks/", label: t("performanceNav") },
    { href: "#faq", label: "FAQ" },
  ];

  function closeMenu() {
    mobileMenu.current?.removeAttribute("open");
  }

  return (
    <header className="site-header">
      <a className="site-header-brand" href="#top" aria-label="Erivo">
        <img src={`${assets}img/logo.svg`} alt="" />
      </a>

      <nav className="site-header-nav">
        <ul className="menu menu-horizontal menu-sm">
          {links.map(({ href, label }) => <li key={href}><a href={href}>{label}</a></li>)}
        </ul>
      </nav>

      <div className="site-header-actions">
        <details className="language-picker" onKeyDown={event => {
          if (event.key === "Escape") {
            event.currentTarget.open = false;
            event.currentTarget.querySelector("summary")?.focus();
          }
        }} onBlur={event => {
          if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false;
        }}>
          <summary className="btn btn-sm btn-ghost" aria-label={t("switchLanguage")}>
            {language.slice(0, 2).toUpperCase()}
          </summary>
          <div>
            {supportedLanguages.map(lang => (
              <a key={lang} href={root + localePath(lang)} lang={lang} hrefLang={lang}
                aria-current={lang === language ? "page" : undefined}>{languages[lang]}</a>
            ))}
          </div>
        </details>
        <a className="btn btn-sm btn-outline" href={repo} aria-label="GitHub">
          <img className="size-4 brightness-0 invert" src={`${assets}logos/github.svg`} alt="" />
          <span className="site-header-github-label">GitHub</span>
        </a>
        <details
          className="site-header-menu dropdown dropdown-end"
          ref={mobileMenu}
          onBlur={event => {
            if (!event.currentTarget.contains(event.relatedTarget)) closeMenu();
          }}
          onKeyDown={event => {
            if (event.key !== "Escape" || !event.currentTarget.open) return;
            closeMenu();
            event.currentTarget.querySelector("summary")?.focus();
          }}
        >
          <summary className="btn btn-sm btn-ghost">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden="true">
              <path d="M4 8h16M4 16h16" />
            </svg>
            <span className="site-header-menu-label">{t("menu")}</span>
          </summary>
          <ul className="dropdown-content menu rounded-box z-10 mt-2 w-48 p-2">
            {links.map(({ href, label }) => <li key={href}><a href={href} onClick={closeMenu}>{label}</a></li>)}
          </ul>
        </details>
      </div>
    </header>
  );
}
