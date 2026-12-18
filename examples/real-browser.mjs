import { once } from "node:events";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { chromium } from "playwright";

const dsn = new URL(process.env.SENTRY_DSN);
if (dsn.hostname !== "127.0.0.1") throw new Error("The SDK example requires a loopback DSN");
const app = await readFile(process.argv[2]);
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH });
const server = createServer((request, response) => {
  if (request.url === "/assets/app.js") {
    response.setHeader("Content-Type", "text/javascript");
    response.end(app);
  } else {
    response.setHeader("Content-Type", "text/html");
    response.end('<div id="root"></div><script src="/assets/app.js"></script>');
  }
});
try {
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const appOrigin = `http://127.0.0.1:${server.address().port}`;
  const page = await browser.newPage({ serviceWorkers: "block" });
  await page.route("**/*", route => {
    const origin = new URL(route.request().url()).origin;
    return origin === appOrigin || origin === dsn.origin ? route.continue() : route.abort();
  });
  await page.addInitScript(dsn => { window.ERIVO_DSN = dsn; }, process.env.SENTRY_DSN);
  await page.goto(appOrigin);
  await page.getByRole("button", { name: "Report error" }).click({ timeout: 5000 });
  await page.waitForFunction(() => window.eventId, null, { timeout: 8000 });
  console.log(JSON.stringify(await page.evaluate(() => ({
    event_id: window.eventId,
    replay_id: window.replayId,
  }))));
} finally {
  server.close();
  await browser.close();
}
