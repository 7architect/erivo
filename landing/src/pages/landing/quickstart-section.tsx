import { liteCommand } from "./lite-command";
import { CopyButton } from "@/components/copy-button";
import { useLanding } from "./use-landing";

export function QuickstartSection() {
  const { t, guides } = useLanding();
  return (
    <section id="quickstart" className="mx-auto max-w-[1000px] px-5 md:px-8 py-20">
      <h2 className="h-sec text-center metal">{t("quickstartTitle")}</h2>
      <p className="mx-auto mt-4 max-w-[560px] text-center">{t("quickstartBody")}</p>
      <div className="mt-12 grid gap-6 md:grid-cols-2">
        <div className="tabs tabs-border">
          <input type="radio" name="s" className="tab" aria-label="Lite" defaultChecked />
          <div className="tab-content pt-4">
            <div className="mockup-code w-full bg-base-300 text-sm">
              <pre data-prefix="$"><code className="whitespace-pre-wrap break-words">{liteCommand}</code></pre>
              <pre data-prefix=">" className="text-success"><code>{"http://localhost:8000"}</code></pre>
              <div className="ml-5 mt-3"><CopyButton code={liteCommand} /></div>
            </div>
          </div>
          <input type="radio" name="s" className="tab" aria-label="Pro" />
          <div className="tab-content pt-4">
            <div className="mockup-code w-full bg-base-300 text-sm">
              <a className="ml-5 text-accent underline" href={guides + "docs/production/"}>{t("production")} →</a>
            </div>
          </div>
        </div>
        <div className="tabs tabs-border">
          <input type="radio" name="d" className="tab" aria-label="Python" defaultChecked />
          <div className="tab-content pt-4">
            <div className="mockup-code w-full bg-base-300 text-sm">
              <pre><code>{"import sentry_sdk"}</code></pre>
              <pre><code>{"sentry_sdk.init("}</code></pre>
              <pre className="bg-warning/10 text-warning"><code>{"  dsn=\"http://PUBLIC_KEY@localhost:8000/1\","}</code></pre>
              <pre><code>{"  release=\"app@1\")"}</code></pre>
              <pre><code>{'sentry_sdk.capture_message("Hello Erivo")'}</code></pre>
              <pre><code>sentry_sdk.flush(timeout=5)</code></pre>
            </div>
          </div>
          <input type="radio" name="d" className="tab" aria-label="JavaScript" />
          <div className="tab-content pt-4">
            <div className="mockup-code w-full bg-base-300 text-sm">
              <pre><code>{"import * as Sentry from \"@sentry/browser\";"}</code></pre>
              <pre className="bg-warning/10 text-warning"><code>{"Sentry.init({ dsn: \"http://PUBLIC_KEY@localhost:8000/1\" });"}</code></pre>
              <pre><code>{'Sentry.captureException(new Error("Hello Erivo"));'}</code></pre>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
