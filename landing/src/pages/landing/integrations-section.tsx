import { useLanding } from "./use-landing";

const integrations = [
  ["sentry", "Sentry SDKs"], ["python", "Python"], ["javascript", "JavaScript"],
  ["go", "Go"], ["openjdk", "Java"], ["docker", "Docker"], ["postgresql", "PostgreSQL"],
] as const;

export function IntegrationsSection() {
  const { assets, t } = useLanding();
  return (
    <section className="integrations" aria-label={t("integrations")}>
      <ul>
        {integrations.map(([icon, label]) => (
          <li key={icon}>
            <img src={assets + "logos/" + icon + ".svg"} alt="" loading="lazy" />
            {label}
          </li>
        ))}
      </ul>
    </section>
  );
}
