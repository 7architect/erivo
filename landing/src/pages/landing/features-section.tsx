import { useLanding } from "./use-landing";

const chapters = [
  ["search", "alerts", "uptime"],
  ["stack", "releases", "replay", "data"],
  ["trace", "logs", "dashboards", "mcp"],
] as const;

export function FeaturesSection() {
  const { t } = useLanding();
  return (
    <section id="features" className="content-section">
      <h2 className="h-sec">{t("featuresTitle")} <span>{t("featuresSubtitle")}</span></h2>
      {chapters.map(([topic, ...related]) => (
        <article className="chapter" key={topic}>
          <div className="chapter-copy">
            <h3>{t(`${topic}Title`)}</h3>
            <p>{topic === "search"
              ? <>{t("searchLead")} <code>is:unresolved level:error</code>{t("searchBody")}</>
              : t(`${topic}Body`)}</p>
            {related.map(feature => (
              <details key={feature}>
                <summary>{t(`${feature}Title`)}</summary>
                <p>{t(`${feature}Body`)}</p>
              </details>
            ))}
          </div>
          <div className="scene" aria-hidden="true">
            {topic === "search" && <div className="instrument">
              <div className="instrument-head"><span>POST /checkout</span> <b>500</b></div>
              <strong>TypeError</strong>
              <p>Cannot read properties of undefined</p>
              <div className="histogram">
                {[4, 8, 6, 8, 12, 4, 2, 4, 4, 6, 8, 4, 16, 10, 4, 18, 7, 10, 21, 12, 19, 26, 22, 38, 21, 27, 35, 29, 48, 70, 56, 73, 92, 63, 85, 100].map((height, i) => (
                  <i key={i} style={{ height: height + "%" }} />
                ))}
              </div>
              <div className="instrument-head"><span>09:00</span><span>09:30</span><span>10:00</span></div>
            </div>}
            {topic === "stack" && <div className="instrument">
              <div className="instrument-head"><span>checkout.ts</span> <span>shop@1.2.0</span></div>
              <pre><code><span>82</span> <em>function</em> checkout(cart) {"{"}{"\n"}
                <span>83</span>   <em>const</em> order = cart.order{"\n"}
                <mark><span>84</span>   <em>return</em> pay(order.total)</mark>
                <span>85</span> {"}"}</code></pre>
              <div className="instrument-head"><span>order</span><b>undefined</b></div>
            </div>}
            {topic === "trace" && <div className="instrument">
              <div className="instrument-head"><span>POST /checkout</span><span>744 ms</span></div>
              <div className="span-track">
                <span>checkout</span><i />
                <span>SELECT cart</span><i />
                <span>GET /order</span><i />
                <span>TypeError</span><i />
              </div>
            </div>}
          </div>
        </article>
      ))}
    </section>
  );
}
