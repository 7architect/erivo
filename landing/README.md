# Website and public guides

Use Node.js 22 or 24 and [uv](https://docs.astral.sh/uv/). Run these commands from `landing/`.

```sh
npm ci
npm run dev
```

Open [the landing page](http://localhost:4173/), [English guides](http://localhost:4173/docs/) or [Russian guides](http://localhost:4173/ru/docs/). After changing a guide, run `npm run docs` and refresh the page.

## Publish a guide

1. Edit the matching Markdown files under `content/en/` and `content/ru/`. The first heading becomes the page title. Use relative links such as `[Installation](installation.md)`.
2. For a new topic, add its filename without the extension to `sections` in `build_docs.py`. Keep both languages on the same path.
3. Run `npm run build`. This builds both MkDocs Material sites in strict mode, checks TypeScript and assembles the static site in `dist/`. The guides have independent search indexes and sitemaps.

Landing translations live in `src/shared/i18n/`. Use sanitized screenshots under `public/assets/screens/`. The product guides are separate from the [engineering reference](../docs/index.md) built by the repository's root MkDocs configuration.

GitHub Pages publishes `dist/` on changes to `landing/` on `main`. Set `LANDING_URL` to the full public site URL including any project prefix. The default is `https://yaroslavlky.github.io/erivo/`.
