import * as Sentry from "@sentry/node";
import express from "express";
import { once } from "node:events";

const dsn = new URL(process.env.SENTRY_DSN);
if (dsn.hostname !== "127.0.0.1") throw new Error("The SDK example requires a loopback DSN");
let transactionId;
Sentry.init({
  dsn: dsn.href,
  environment: "testing",
  tracesSampleRate: 1.0,
  // Exercise transaction envelopes; the Python example exercises streamed spans.
  traceLifecycle: "static",
  beforeSendTransaction(event) {
    if (event.transaction === "express.checkout") transactionId = event.event_id;
    return event;
  },
});
const app = express();
app.get("/test", (request, response) => {
  const telemetry = Sentry.startNewTrace(() =>
    Sentry.startSpan({ name: "express.checkout", op: "checkout" }, root =>
      Sentry.startSpan({ name: "submit order", op: "checkout.submit" }, child => {
        Sentry.logger.info("Express checkout started", { attempt: 1 });
        Sentry.logger.warn("Express checkout failed", { attempt: 2 });
        return {
          event_id: Sentry.captureException(new Error("Express example")),
          trace_id: root.spanContext().traceId,
          root_span_id: root.spanContext().spanId,
          child_span_id: child.spanContext().spanId,
        };
      }),
    ),
  );
  response.json(telemetry);
});
const server = app.listen(0, "127.0.0.1");
let telemetry;
let checkInId;
try {
  await once(server, "listening");
  const response = await fetch(`http://127.0.0.1:${server.address().port}/test`);
  if (!response.ok) throw new Error(`Express example failed: ${response.status}`);
  telemetry = await response.json();
  checkInId = Sentry.captureCheckIn({ monitorSlug: "express-checkout", status: "ok", duration: 1.25 });
} finally {
  server.close();
  if (!(await Sentry.close(5000))) throw new Error("SDK did not flush");
}
if (!transactionId) throw new Error("SDK did not queue the checkout transaction");
console.log(JSON.stringify({ ...telemetry, check_in_id: checkInId, transaction_id: transactionId }));
