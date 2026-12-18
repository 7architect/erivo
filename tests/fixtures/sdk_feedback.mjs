// From the repo root, with the example dependencies and Playwright Chromium installed:
// node tests/fixtures/sdk_feedback.mjs > tests/fixtures/envelopes/browser-feedback.json
import { createRequire } from 'node:module';

const require = createRequire(new URL('../../examples/package.json', import.meta.url));
const { build } = require('esbuild');
const { chromium } = require('playwright');
const { outputFiles } = await build({
  bundle: true,
  write: false,
  stdin: {
    resolveDir: new URL('../../examples/', import.meta.url).pathname,
    contents: `
      import * as Sentry from '@sentry/browser';
      Sentry.init({ dsn: 'http://fixture@127.0.0.1:8080/1', defaultIntegrations: false });
      const eventId = Sentry.captureMessage('Checkout failed', 'error');
      const feedbackId = Sentry.captureFeedback({
        associatedEventId: eventId,
        name: 'Checkout user',
        email: 'user@example.test',
        message: 'Please reply to user@example.test',
        url: 'https://private.example.test/checkout',
      });
      window.capture = async () => ({ flushed: await Sentry.flush(4000), eventId, feedbackId });
    `,
  },
});
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH });
try {
  const page = await browser.newPage({ serviceWorkers: 'block' });
  const envelopes = [];
  await page.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== 'http://127.0.0.1:8080') return route.abort();
    if (url.pathname === '/' && request.method() === 'GET') return route.fulfill({ contentType: 'text/html', body: '<!doctype html>' });
    if (url.pathname !== '/api/1/envelope/' || request.method() !== 'POST') return route.abort();
    envelopes.push(request.postData());
    await route.fulfill({ status: 200 });
  });
  await page.goto('http://127.0.0.1:8080/');
  await page.addScriptTag({ content: outputFiles[0].text });
  const { flushed, eventId, feedbackId } = await page.evaluate(() => window.capture());
  if (!flushed || !eventId || !feedbackId || envelopes.length !== 2) throw new Error('SDK did not send both envelopes');
  console.log(JSON.stringify({ eventId, feedbackId, envelopes }, null, 2));
} finally {
  await browser.close();
}
