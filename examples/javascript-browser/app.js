import * as Sentry from "@sentry/browser";

Sentry.init({ dsn: window.ERIVO_DSN, environment: "testing" });

const button = document.createElement("button");
button.textContent = "Report error";
button.onclick = async () => {
  const id = Sentry.captureException(new Error("Browser example"));
  await Sentry.flush(5000);
  window.eventId = id;
};
document.body.append(button);
