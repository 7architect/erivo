import * as Sentry from "@sentry/browser";

const replay = Sentry.replayIntegration({ minReplayDuration: 0 });
Sentry.init({
  dsn: window.ERIVO_DSN,
  environment: "testing",
  integrations: [replay],
});
replay.start();

const button = document.createElement("button");
button.textContent = "Report error";
button.onclick = async () => {
  const id = Sentry.captureException(new Error("Browser example"));
  const replayId = replay.getReplayId();
  await replay.stop(); // Flush the recording, including the initial rrweb snapshot.
  if (!replayId || !(await Sentry.flush(5000))) throw new Error("SDK did not flush replay");
  window.eventId = id;
  window.replayId = replayId;
};
document.body.append(button);
