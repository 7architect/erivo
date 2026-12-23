import { useLanding } from "./use-landing";

export function SiteFooter() {
  const { assets, guides, repo, t } = useLanding();
  return (
    <footer className="site-footer">
      <div className="footer-links">
        <div>
          <a href="#top"><img src={assets + "img/logo.svg"} width="122" alt="Erivo" /></a>
          <p>{t("footer")}</p>
          <a className="btn btn-install" href="#quickstart">{t("install")}</a>
        </div>
        <div>
          <h3>Erivo</h3>
          <a href="#features">{t("featuresNav")}</a>
          <a href="#editions">Lite &amp; Pro</a>
          <a href="#how">{t("architectureTitle")}</a>
          <a href="#faq">FAQ</a>
        </div>
        <div>
          <h3>{t("docs")}</h3>
          <a href={guides + "docs/"}>{t("quickstartNav")}</a>
          <a href={guides + "docs/migration/"}>{t("migration")}</a>
          <a href={guides + "docs/production/"}>{t("production")}</a>
          <a href={guides + "docs/api/"}>API</a>
        </div>
        <div>
          <h3>GitHub</h3>
          <a href={repo}>{t("sourceCode")}</a>
          <a href={repo + "/releases"}>{t("releases")}</a>
          <a href={repo + "/issues"}>{t("reportIssue")}</a>
        </div>
      </div>
      <div className="footer-meta">
        <a href={repo + "/blob/main/LICENSE"}>Apache License 2.0</a>
        <a href="#top">{t("backTop")}</a>
      </div>
    </footer>
  );
}
