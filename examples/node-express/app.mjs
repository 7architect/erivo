import * as Sentry from "@sentry/node";
import express from "express";
import { once } from "node:events";

Sentry.init({ dsn: process.env.SENTRY_DSN, environment: "testing" });
const app = express();
app.get("/test", (request, response) => {
  response.send(Sentry.captureException(new Error("Express example")));
});
const server = app.listen(0, "127.0.0.1");
try {
  await once(server, "listening");
  const response = await fetch(`http://127.0.0.1:${server.address().port}/test`);
  console.log(await response.text());
} finally {
  server.close();
  await Sentry.close(5000);
}
