import { useLanding } from "./use-landing";

export function ClosingSection() {
  const { guides, t } = useLanding();
  return (
    <section className="mx-auto max-w-[760px] px-5 py-20">
      <h2 className="h-sec metal mb-10">{t("faq")}</h2>
      {(["faqSdk", "faqPrice"] as const).map(question => (
        <details key={question} className="border-t border-white/15 py-5">
          <summary className="cursor-pointer text-lg text-base-content">{t(question)}</summary>
          <p className="mt-4">{t(`${question}Answer`)}</p>
        </details>
      ))}
      <div className="mt-10 flex flex-wrap gap-6 text-accent">
        <a href={guides + "docs/migration/"}>{t("migration")} →</a>
        <a href={guides + "benchmarks/"}>{t("performanceNav")} →</a>
        <a href={guides + "docs/production/"}>{t("production")} →</a>
      </div>
    </section>
  );
}
