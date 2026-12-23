import { useState } from "react";
import { useLanding } from "./use-landing";

export function HeroSection() {
  const { assets, guides, t } = useLanding();
  const [selected, select] = useState(0);
  const views = [
    { file: "queue", label: t("searchAlt") },
    { file: "stack", label: t("stackAlt") },
    { file: "trace", label: t("traceAlt") },
    { file: "overview", label: t("overviewAlt") },
  ];
  const image = assets + "screens/" + views[selected].file + ".webp";

  return (
    <section className="product-intro">
      <div className="intro-copy">
        <div className="hero-message">
          <h1>{t("heroTitle")} <span>{t("heroAccent")}</span></h1>
          <p>{t("heroBody")}</p>
          <div className="hero-actions">
            <a className="btn btn-install" href="#quickstart">{t("install")}</a>
            <a className="btn btn-outline" href={guides + "docs/migration/"}>{t("migration")}</a>
          </div>
        </div>
        <div className="hero-orbit" aria-hidden="true">
          <img src={assets + "img/orbit.webp"} width="1280" height="1280" alt="" fetchPriority="high" />
        </div>
      </div>
      <div className="product-preview">
        <div className="preview-controls">
          {views.map(({ file, label }, index) => (
            <button type="button" className="preview-tab" key={file} aria-pressed={selected === index}
              onClick={() => select(index)}>
              {label}
            </button>
          ))}
        </div>
        <a className="preview-shot" href={image}>
          <img key={image} src={image} width="1440" height="900" alt={views[selected].label} />
        </a>
      </div>
    </section>
  );
}
