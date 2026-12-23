import { Fragment } from "react";
import snippets from "@/snippets.json";
import { CopyButton } from "@/components/copy-button";
import { useLanding } from "./use-landing";

function Sample({ language }: { language: keyof typeof snippets }) {
  const lines = snippets[language];
  const code = lines.map(line => line.map(token => token.content).join("")).join("\n");
  return (
    <>
      <pre className="shiki"><code>{lines.map((line, i) => (
        <span key={i}>{line.map(({ content, color }, j) =>
          <span key={j} style={{ color }}>{content}</span>
        )}{i < lines.length - 1 && "\n"}</span>
      ))}</code></pre>
      <CopyButton code={code} />
    </>
  );
}

export function QuickstartSection() {
  const { t, guides } = useLanding();
  return (
    <section id="quickstart" className="content-section split-section">
      <div>
        <h2 className="h-sec">{t("quickstartTitle")}</h2>
        <p className="mt-4">{t("quickstartBody")}</p>
        <a className="more-link" href={guides + "docs/"}>{t("docs")}</a>
      </div>
      <div className="space-y-5 min-w-0">
        <div className="code-sample">
          <div className="sample-head">
            <h3>Docker · Lite</h3>
          </div>
          <Sample language="bash" />
        </div>
        <div className="code-sample">
          <div className="tabs tabs-border">
            {(["python", "javascript"] as const).map(language => (
              <Fragment key={language}>
                <input type="radio" name="sdk" className="tab" aria-label={language === "python" ? "Python" : "JavaScript"} defaultChecked={language === "python"} />
                <div className="tab-content"><Sample language={language} /></div>
              </Fragment>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
