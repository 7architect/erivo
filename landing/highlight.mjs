import { writeFile } from "node:fs/promises";
import { createHighlighter } from "shiki";

const samples = {
  bash: `docker run -d --name erivo \\
  --restart unless-stopped \\
  -p 127.0.0.1:8000:8000 \\
  -v erivo-data:/data \\
  ghcr.io/yaroslavlky/erivo:latest`,
  python: `import sentry_sdk

sentry_sdk.init(dsn="http://PUBLIC_KEY@localhost:8000/1")
sentry_sdk.capture_exception(ValueError("Hello Erivo"))
sentry_sdk.flush(timeout=5)`,
  javascript: `import * as Sentry from "@sentry/browser";

Sentry.init({ dsn: "http://PUBLIC_KEY@localhost:8000/1" });
Sentry.captureException(new Error("Hello Erivo"));`,
};

const theme = "github-dark";
const shiki = await createHighlighter({ themes: [theme], langs: Object.keys(samples) });
const snippets = {};
for (const [lang, source] of Object.entries(samples)) {
  const { tokens } = shiki.codeToTokens(source, { theme, lang });
  snippets[lang] = tokens.map(line => line.map(({ content, color }) => ({ content, color })));
}
await writeFile("src/snippets.json", JSON.stringify(snippets));
