# Connect an application

Open **Projects**, select your application and choose **Connect SDK**. Copy the generated DSN. Use a separate project for each service whose errors, permissions or retention you want to manage independently.

## Choose a credential

| Value | Where it goes | What it does |
| --- | --- | --- |
| Project DSN | SDK initialization | Sends telemetry to a project |
| API token | Server or CI secret store | Reads or changes data within its scopes |
| Release identifier | SDK and artifact upload | Associates a build with its events |

Keep API tokens out of client bundles. Remove sensitive fields in the SDK before transmission. Review the first event in a test environment, including breadcrumbs and request data.

## Python

Use the [runnable Python example](index.md) to verify delivery. In a long-running application, initialize the SDK once at startup. Flush before a short-lived process exits.

## Browser

Install the SDK in the application package.

```bash
npm install @sentry/browser
```

Place this code in the browser entry point. Replace the DSN with the full project value. Build and reload the page, then remove the test exception after it appears in **Issues**.

```javascript
import * as Sentry from "@sentry/browser";

Sentry.init({
  dsn: "https://PUBLIC_KEY@errors.example.org/1",
  environment: "staging",
  release: "shop@1",
});
Sentry.captureException(new Error("Checkout failed"));
```

If a browser blocks the request, inspect the Network and Console panels. Check the DSN host, HTTPS and the application's `connect-src` policy. Rebuild when changing any variable embedded at build time.

## Restore original source locations

In CI, configure `SENTRY_URL` with the Erivo origin, `SENTRY_ORG` and `SENTRY_PROJECT` with slugs, and `SENTRY_AUTH_TOKEN` with a release token. Install `@sentry/cli` and build a bundle with source maps in `dist/`. Run these commands on the files you will deploy.

```bash
npx sentry-cli sourcemaps inject dist
npx sentry-cli sourcemaps upload --release shop@1 dist
```

Deploy the injected bundle. Confirm that a new exception points to the original source file and line. Keep the release string identical on both sides. Store source maps privately if they include source code.

## Correlate errors and traces

Enable tracing in your SDK with a sampling rate appropriate for your traffic. Trigger a failing request. Open its event and follow the trace ID to compare span durations. Both services must propagate the same trace context to appear in one trace.

![Trace waterfall showing a request and its child spans](screens/trace.webp)

See [tested SDK examples and exact versions](https://github.com/yaroslavlky/erivo/tree/main/examples) for framework-specific setup and coverage limits.
