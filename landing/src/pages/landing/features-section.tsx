import { useLanding } from "./use-landing";

const features = ["search", "stack", "trace", "logs", "replay", "dashboards", "releases", "alerts", "uptime", "mcp", "data"] as const;

export function FeaturesSection() {
  const { guides, t } = useLanding();
  return (
    <section id="features" className="content-section split-section">
      <div>
        <h2 className="h-sec">{t("featuresTitle")} {t("featuresSubtitle")}</h2>
        <a className="more-link" href={guides + "docs/"}>{t("docs")} →</a>
      </div>
      <dl className="feature-list">
        {features.map(feature => (
          <div key={feature}>
            <dt>{t(`${feature}Title`)}</dt>
            <dd>{feature === "search"
              ? <>{t("searchLead")} <code>is:unresolved level:error</code>{t("searchBody")}</>
              : t(`${feature}Body`)}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
