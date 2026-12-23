import { useLanding } from "./use-landing";

const questions = [
  ["faqSdk", "platforms"],
  ["faqMigration", "migration"],
  ["faqLite", "installation"],
  ["faqPrivacy", "configuration"],
  ["faqPrice", "production"],
] as const;

export function ClosingSection() {
  const { guides, t } = useLanding();
  return (
    <section id="faq" className="content-section split-section">
      <div>
        <h2 className="h-sec">{t("faq")}</h2>
        <a className="more-link" href={guides + "docs/"}>{t("docs")}</a>
      </div>
      <div>
        {questions.map(([question, guide]) => (
          <details key={question} className="answer">
            <summary>{t(question)}</summary>
            <p>{t(`${question}Answer`)} <a href={`${guides}docs/${guide}/`}>{t("learnMore")}</a></p>
          </details>
        ))}
      </div>
    </section>
  );
}
