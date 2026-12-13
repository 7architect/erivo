# Connect an SDK

## Browser and React

Open Projects, select your project and choose Connect SDK. Copy the generated snippet with your DSN. For an existing integration, keep your SDK and change the DSN in the client build environment. Rebuild and reload. For a new browser integration install `@sentry/browser` and run

```js
import * as Sentry from "@sentry/browser";
Sentry.init({ dsn: "https://PUBLIC_KEY@errors.example.org/1" });
Sentry.captureException(new Error("Checkout failed"));
```

## Source maps

Keep your CI token private. Point SENTRY_URL at Erivo, set SENTRY_ORG and SENTRY_PROJECT to slugs, and supply SENTRY_AUTH_TOKEN from your CI secret store. Run the following before publishing the instrumented bundle. Keep the release identifier identical in the SDK and CLI. Verify an original file and line in Issues.

See [tested integrations](https://github.com/yaroslavlky/erivo/tree/main/examples) for Node, React and FastAPI.

```bash
sentry-cli sourcemaps inject dist
sentry-cli sourcemaps upload --release app@1 dist
```
