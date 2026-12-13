import { useLanding } from "./use-landing";

// Sentry, FastAPI, PostgreSQL and MCP use their brand marks. Valkey is from
// https://valkey.io/img/valkey-horizontal.svg with its wordmark set in light ink.
const flowNodes = [
  { icon: "logos/sentry.svg", width: 28, caption: "flowSdk", monochrome: true },
  { icon: "logos/fastapi-color.svg", width: 29, caption: "flowIngest" },
  { icon: "logos/valkey.svg", width: 80, caption: "flowQueue" },
  { icon: "img/icon.svg", width: 45, caption: "flowProcessing" },
  { icon: "logos/postgresql-color.svg", width: 31, caption: "flowStorage" },
  { icon: "logos/mcp.svg", width: 26, caption: "flowApi", monochrome: true },
] as const;

export function ArchitectureSection() {
  const { assets, t } = useLanding();
  return (
    <section id="how" className="mx-auto max-w-[1200px] px-5 md:px-8 py-20">
      <h2 className="h-sec metal text-center">{t("architectureTitle")}</h2>
      <ol className="flow-list mt-10">
        {flowNodes.map(node => (
          <li key={node.caption} className="flow-node">
            <div className="flow-box">
              <img src={assets + node.icon} alt={node.icon.split("/")[1].split(".")[0].replace("-color", "").replace("icon","Erivo")}
                className={"monochrome" in node ? "flow-logo-light" : undefined} />
            </div>
            <span className="flow-caption">{t(node.caption)}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}
