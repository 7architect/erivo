import { liteCommand } from "./lite-command";
import { CopyButton } from "@/components/copy-button";
import { useLanding } from "./use-landing";

const examples = {
  Python: `import sentry_sdk

sentry_sdk.init(dsn="http://PUBLIC_KEY@localhost:8000/1")
sentry_sdk.capture_exception(ValueError("Hello Erivo"))
sentry_sdk.flush(timeout=5)`,
  JavaScript: `import * as Sentry from "@sentry/browser";

Sentry.init({ dsn: "http://PUBLIC_KEY@localhost:8000/1" });
Sentry.captureException(new Error("Hello Erivo"));`,
};

export function QuickstartSection() {
  const { t, guides } = useLanding();
  return (
    <section id="quickstart" className="content-section split-section">
      <div>
        <h2 className="h-sec">{t("quickstartTitle")}</h2>
        <p className="mt-4">{t("quickstartBody")}</p>
        <a className="more-link" href={guides + "docs/"}>{t("docs")} →</a>
      </div>
      <div className="space-y-5 min-w-0">
        <div className="code-sample">
          <div className="sample-head">
            <h3>01 &nbsp; Docker · Lite</h3>
            <CopyButton code={liteCommand} />
          </div>
          <pre><code>{liteCommand}</code></pre>
        </div>
        <div className="code-sample">
          <div className="tabs tabs-border">
            <span className="tab" aria-hidden="true">02</span>
            {Object.entries(examples).map(([name, code], index) => (
              <Example key={name} name={name} code={code} initial={index === 0} />
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}

function Example({ name, code, initial }: { name: string; code: string; initial: boolean }) {
  return (
    <>
      <input type="radio" name="sdk" className="tab" aria-label={name} defaultChecked={initial} />
      <div className="tab-content">
        <pre><code>{code}</code></pre>
        <div className="flex justify-end px-3 pb-3"><CopyButton code={code} /></div>
      </div>
    </>
  );
}
