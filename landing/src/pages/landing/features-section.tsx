import { useLanding } from "./use-landing";

export function FeaturesSection() {
  const { assets, screenshot, t } = useLanding();
  return (
    <section id="features" className="mx-auto max-w-[1200px] px-5 md:px-8 py-20 md:py-[120px]">
      <h2 className="h-sec text-center">{t("featuresTitle")}<br /><span className="metal">{t("featuresSubtitle")}</span></h2>
      <div className="mt-14 grid gap-4 md:grid-cols-12">
        <article className="bento md:col-span-7 min-h-[420px]">
          <h3 className="text-lg font-medium tracking-tight text-base-content">{t("searchTitle")}</h3>
          <p className="mt-2 max-w-md text-sm">{t("searchLead")}{" "}<code className="text-accent">{"is:unresolved level:error release:app@1.2"}</code>{t("searchBody")}</p>
          <img className="ui absolute left-6 right-6 bottom-0 !w-[calc(100%-3rem)] h-[240px]" src={`${assets}img/search.webp`} alt={t("searchAlt")} loading="lazy" />
        </article>
        <article className="bento md:col-span-5 min-h-[420px]">
          <h3 className="text-lg font-medium tracking-tight text-base-content">{t("stackTitle")}</h3>
          <p className="mt-2 text-sm">{t("stackBody")}</p>
          <img className="ui absolute left-6 right-6 bottom-0 !w-[calc(100%-3rem)] h-[240px]" src={`${assets}img/stack.webp`} alt={t("stackAlt")} loading="lazy" />
        </article>
        <article className="bento md:col-span-5 min-h-[420px]">
          <h3 className="text-lg font-medium tracking-tight text-base-content">{t("traceTitle")}</h3>
          <p className="mt-2 text-sm">{t("traceBody")}</p>
          <img className="ui absolute left-6 right-6 bottom-0 !w-[calc(100%-3rem)] h-[240px]" src={`${assets}img/trace.webp`} alt={t("traceAlt")} loading="lazy" />
        </article>
        <article className="bento md:col-span-7 min-h-[420px]">
          <h3 className="text-lg font-medium tracking-tight text-base-content">{t("replayTitle")}</h3>
          <p className="mt-2 max-w-md text-sm">{t("replayBody")}</p>
          <div className="absolute left-6 right-6 bottom-0 grid grid-cols-2 gap-3">
            <img className="ui h-[240px]" src={`${assets}img/replay.webp`} alt={t("replayAlt")} loading="lazy" />
            <img className="ui h-[240px]" src={`${assets}img/flamegraph.webp`} alt={t("flamegraphAlt")} loading="lazy" />
          </div>
        </article>
      </div>
      <article className="bento dashboard-feature">
        <div className="dashboard-feature-copy">
          <h3 className="text-lg font-medium tracking-tight text-base-content">{t("dashboardsTitle")}</h3>
          <p className="mt-2 text-sm">{t("dashboardsBody")}</p>
        </div>
        <img className="dashboard-feature-shot" src={`${assets}img/dashboard-${screenshot}.webp`} width="1200" height="820" alt={t("dashboardsAlt")} loading="lazy" />
      </article>
      <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <div className="bento !p-6">
          <h3 className="text-lg font-medium tracking-tight text-base-content">{t("logsTitle")}</h3>
          <p className="mt-2 text-sm">{t("logsBody")}</p>
          <div className="mt-4 flex gap-3 relative z-10" />
        </div>
        <div className="bento !p-6">
          <h3 className="text-lg font-medium tracking-tight text-base-content">{t("alertsTitle")}</h3>
          <p className="mt-2 text-sm">{t("alertsBody")}</p>
          <div className="mt-4 flex gap-3 relative z-10">
            <img className="lg" src={`${assets}logos/telegram.svg`} alt="telegram" />
          </div>
        </div>
        <div className="bento !p-6">
          <h3 className="text-lg font-medium tracking-tight text-base-content">{t("uptimeTitle")}</h3>
          <p className="mt-2 text-sm">{t("uptimeBody")}</p>
          <div className="mt-4 flex gap-3 relative z-10" />
        </div>
        <div className="bento !p-6">
          <h3 className="text-lg font-medium tracking-tight text-base-content">{t("releasesTitle")}</h3>
          <p className="mt-2 text-sm">{t("releasesBody")}</p>
          <div className="mt-4 flex gap-3 relative z-10">
            <img className="lg" src={`${assets}logos/github.svg`} alt="github" />
            <img className="lg" src={`${assets}logos/gitlab.svg`} alt="gitlab" />
          </div>
        </div>
        <div className="bento !p-6">
          <h3 className="text-lg font-medium tracking-tight text-base-content">{t("mcpTitle")}</h3>
          <p className="mt-2 text-sm">{t("mcpBody")}</p>
          <div className="mt-4 flex gap-3 relative z-10">
            <img className="lg" src={`${assets}logos/cursor.svg`} alt="cursor" />
            <img className="lg" src={`${assets}logos/anthropic.svg`} alt="anthropic" />
          </div>
        </div>
        <div className="bento !p-6">
          <h3 className="text-lg font-medium tracking-tight text-base-content">{t("dataTitle")}</h3>
          <p className="mt-2 text-sm">{t("dataBody")}</p>
          <div className="mt-4 flex gap-3 relative z-10" />
        </div>
      </div>
    </section>
  );
}
