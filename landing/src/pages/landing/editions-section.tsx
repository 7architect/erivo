import { useLanding } from "./use-landing";

export function EditionsSection() {
  const { t } = useLanding();
  const editions = [
    { name: "Lite", db: "SQLite", queue: t("liteQueue"), use: t("liteUse") },
    { name: "Pro", db: "PostgreSQL 17", queue: "Valkey Streams", use: t("proUse") },
    { name: "Pro + DuckDB", db: "PostgreSQL 17 + DuckDB", queue: "Valkey Streams", use: t("duckUse") },
  ];
  return (
    <section id="editions" className="content-section">
      <h2 className="h-sec">{t("editionsTitle")}</h2>
      <div className="editions-table mt-8 overflow-x-auto rounded-box border border-white/10">
        <table className="table">
          <thead>
            <tr>
              <th />
              {editions.map(edition => <th scope="col" key={edition.name}>{edition.name}</th>)}
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">{t("editionStorage")}</th>
              {editions.map(edition => <td key={edition.name}>{edition.db}</td>)}
            </tr>
            <tr>
              <th scope="row">{t("editionQueue")}</th>
              {editions.map(edition => <td key={edition.name}>{edition.queue}</td>)}
            </tr>
            <tr>
              <th scope="row">{t("editionUse")}</th>
              {editions.map(edition => <td key={edition.name}>{edition.use}</td>)}
            </tr>
          </tbody>
        </table>
      </div>
      <div className="editions-cards mt-8">
        {editions.map(edition => (
          <article className="edition-card" key={edition.name}>
            <h3>{edition.name}</h3>
            <p>{edition.use}</p>
            <dl>
              <dt>{t("editionStorage")}</dt><dd>{edition.db}</dd>
              <dt>{t("editionQueue")}</dt><dd>{edition.queue}</dd>
            </dl>
          </article>
        ))}
      </div>
    </section>
  );
}
