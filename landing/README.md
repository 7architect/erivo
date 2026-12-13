# Erivo website

Run `npm ci` and `npm run build` in this directory. Preview the generated static pages with `npm run preview`. Set LANDING_URL to the final HTTPS base including the project path when using a custom domain.

Edit the translated landing copy in `src/shared/i18n` and the guides in `content/en` and `content/ru`. Keep both guide sets in sync. The first line is the page title. Add page slugs to `src/app/guides.tsx`. Search indexes, metadata and the sitemap are generated at build time.

The Pages workflow publishes one artifact from `dist` on changes to this directory on main. Choose GitHub Actions as the repository's Pages source.
