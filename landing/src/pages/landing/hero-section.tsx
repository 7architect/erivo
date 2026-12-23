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
        <h1>{t("heroTitle")}</h1>
        <div>
          <p>{t("heroBody")}</p>
          <div className="mt-6 flex flex-wrap items-center gap-3">
            <a className="btn btn-glow" href="#quickstart">{t("install")} <span aria-hidden="true">↓</span></a>
            <a className="btn btn-outline" href={guides + "docs/migration/"}>{t("migration")} <span aria-hidden="true">→</span></a>
          </div>
        </div>
      </div>
      <div className="product-preview">
        <div className="preview-controls">
          {views.map(({ file, label }, index) => (
            <button type="button" className="preview-tab" key={file} aria-pressed={selected === index}
              onClick={() => select(index)}>
              <span aria-hidden="true">0{index + 1}</span> {label}
            </button>
          ))}
        </div>
        <a className="preview-shot" href={image}>
          <img src={image} width="1440" height="900" alt={views[selected].label} fetchPriority="high" />
        </a>
      </div>
    </section>
  );
}
