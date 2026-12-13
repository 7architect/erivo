import { CopyButton } from "@/components/copy-button";
import { liteCommand } from "./lite-command";
import { useState } from "react";
import { useLanding } from "./use-landing";

export function HeroSection() {
  const { assets, screenshot, guides, t } = useLanding();
  const [selected, select] = useState(0);
  const views = [
    { file: "overview-" + screenshot, label: t("overviewAlt") },
    { file: "stack", label: t("stackAlt") },
    { file: "dashboard-" + screenshot, label: t("dashboardsAlt") },
  ];

  return (
    <section className="hero pt-32 md:pt-40 text-center">
      <div className="beam" aria-hidden="true" />
      <div className="relative z-10 mx-auto max-w-[1200px] px-5 md:px-8">
        <h1 className="h-hero metal mx-auto max-w-[760px] text-balance">{t("heroTitle")}</h1>
        <p className="mx-auto mt-5 max-w-[560px] text-balance text-lg text-blue-100/85">{t("heroBody")}</p>
        <div className="lite-install">
          <code>{liteCommand}</code>
          <CopyButton code={liteCommand} />
        </div>
        <div className="mx-auto mt-5 flex flex-wrap items-center justify-center gap-3">
          <a className="btn btn-glow rounded-full min-h-12 px-6" href={guides + "docs/"}>{t("install")} →</a>
          <a className="btn glass rounded-full min-h-12 px-6" href={guides + "docs/migration/"}>{t("migration")}</a>
        </div>
        <div className="mt-12 mb-4 flex flex-wrap justify-center gap-1">
          {views.map(({ file, label }, index) => (
            <button type="button" className="preview-tab" key={file} aria-pressed={selected === index}
              onClick={() => select(index)}>{label}</button>
          ))}
        </div>
        <div className="relative mx-auto max-w-[1100px]">
          <div className="tilt" id="tilt">
            <img className="shot w-full" src={assets + "img/" + views[selected].file + ".webp"}
              width="1440" height="1040" alt={views[selected].label} />
          </div>
        </div>
      </div>
    </section>
  );
}
