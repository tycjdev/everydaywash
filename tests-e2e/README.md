# Browser walk-throughs

`walk-public.mjs`, `walk-app.mjs` and `walk-v2.mjs` run the real web pages (bundled with esbuild) inside jsdom against a running
EverydayWash with the demo data loaded. Map tiles and place search are not fetched; place search answers from a
fixture.

```sh
cd tests-e2e
npm install jsdom@26 esbuild
npx esbuild ../frontend/js/public/main.js --bundle --format=iife --outfile=public.bundle.js
npx esbuild ../frontend/js/app/main.js --bundle --format=iife --outfile=app.bundle.js
BASE=http://localhost:8080 node walk-public.mjs
BASE=http://localhost:8080 node walk-app.mjs
BASE=http://localhost:8080 node walk-v2.mjs
```

Each run adds test shops, customers, orders, people and campaigns, so run them against a demo database. The
public page allows 6 pickup bookings per hour from one address, so restart the server between more runs than
that.
