import { useLanding } from "./use-landing";

export function EditionsSection() {
  const { t } = useLanding();
  return (
    <section id="editions" className="mx-auto max-w-[1000px] px-5 md:px-8 py-20">
      <h2 className="h-sec text-center metal">{t("editionsTitle")}</h2>
      <div className="mt-12 overflow-x-auto rounded-box border border-white/10">
        <table className="table">
          <thead>
            <tr>
              <th />
              <th>{"Lite"}</th>
              <th>{"Pro"}</th>
              <th>{"Pro + DuckDB"}</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th>{t("editionStorage")}</th>
              <td>{"SQLite"}</td>
              <td>{"PostgreSQL 17"}</td>
              <td>{"PostgreSQL 17 + DuckDB"}</td>
            </tr>
            <tr>
              <th>{t("editionQueue")}</th>
              <td>{t("liteQueue")}</td>
              <td>{"Valkey Streams"}</td>
              <td>{"Valkey Streams"}</td>
            </tr>
            <tr>
              <th>{t("editionUse")}</th>
              <td>{t("liteUse")}</td>
              <td>{t("proUse")}</td>
              <td>{t("duckUse")}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  );
}
