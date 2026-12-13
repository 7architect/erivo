import * as Sentry from "@sentry/react";
import { createRoot } from "react-dom/client";

declare global {
  interface Window { ERIVO_DSN: string; eventId: string }
}

Sentry.init({ dsn: window.ERIVO_DSN, release: "checkout@1", environment: "testing" });

async function checkout() {
  Sentry.addBreadcrumb({ category: "checkout", message: "Submitting order" });
  Sentry.setTag("component", "checkout");
  const id = Sentry.captureException(new Error("Order failed"));
  await Sentry.flush(5000);
  window.eventId = id;
}

createRoot(document.getElementById("root")!).render(
  <button onClick={checkout}>Report error</button>
);
