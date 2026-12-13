import { once } from "node:events";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { chromium } from "playwright";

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
  const page = await browser.newPage();
  await page.addInitScript(dsn => { window.ERIVO_DSN = dsn; }, process.env.SENTRY_DSN);
  await page.goto(`http://127.0.0.1:${server.address().port}`);
  await page.getByRole("button", { name: "Report error" }).click({ timeout: 5000 });
  await page.waitForFunction(() => window.eventId, null, { timeout: 8000 });
  console.log(await page.evaluate(() => window.eventId));
} finally {
  server.close();
  await browser.close();
}
