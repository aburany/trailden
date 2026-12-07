# trailden-ui

The pages of the Trailden web app: React + TypeScript (strict), Vite, Tailwind v4, React Router, TanStack Query,
Catalyst's components (`src/catalyst/`, under the Tailwind Plus licence: read `src/catalyst/NOTICE.md`), MapLibre
for maps and ECharts for charts. Built here on the dev box; **the build is committed** into
`web/src/trailden_web/frontend/`, and Django serves it (`web/README.md`, "The built pages"). The NAS has no Node
and builds nothing.

```
npm run dev            # Vite's dev server on 5173; /api and /status go to Django on 127.0.0.1:8102
npm run build          # the build, into web/src/trailden_web/frontend/ (commit all of it)
npm run typecheck      # tsc, the app and the Node side
npm test               # vitest (with TZ=Pacific/Kiritimati: a day read as a local Date would show)
npm run gen:types      # src/api/openapi.ts from web/openapi.json (a test fails while it is stale)
npm run check:build    # release gate: a fresh build equals the committed one, byte for byte
npm run check:browser -- --screens DIR   # the browser check (below)
```

No `npm install` without a reason: packages are pinned (`.npmrc`: two weeks old at least, exact versions).

## How it is put together

- `src/App.tsx`: the routes. `src/layout/Frame.tsx`: Catalyst's sidebar layout; `src/layout/nav.ts`: the pages
  and the step that brings each (7a: workouts and calendar; 7c: fitness, records, heatmap). The status page is a
  server page: a plain link (`src/serverPaths.ts`, the server's reserved paths, held to `views.RESERVED` by a
  test). `src/catalyst/link.tsx` is the kit's one file adapted: React Router's link for the app's paths, a plain
  link for server pages and other sites.
- `src/api/client.ts`: **the one fetch wrapper**. `credentials: "same-origin"`, `X-Requested-With:
  XMLHttpRequest` (Cloudflare Access then answers an expired login with 401, not a redirect), the CSRF token from
  `GET /api/v1/me` in `X-CSRFToken` on every unsafe call. A 401, a network error or an answer that isn't JSON
  reloads the page once (never twice in a minute; the guard is in `sessionStorage`); so does Vite's
  `vite:preloadError` (a chunk an update removed). Every other error is an `ApiError` with the API's `code`.
- `src/api/openapi.ts`: the API's types, generated from `web/openapi.json` (never edited by hand).
- `src/format/units.ts`: **the one place numbers and days become text**: km, metres, h:mm:ss, pace (min/km),
  speed. A day comes from the server as `YYYY-MM-DD` and is never parsed into a local `Date` (`dayToUtcMs` for a
  chart's axis, which runs in UTC: ECharts' `useUTC`).
- Fonts: the system's (no font host, no font files). Nothing in `localStorage`; no service worker.
- MapLibre and ECharts are loaded only by a page that draws (their own chunks; a Python test checks the entry
  chunk holds neither). ECharts is imported piece by piece (`echarts/core`, the chart and components used).

## The content policy, as the browser check found it (7 Dec)

The built pages run under the app policy of `web/src/trailden_web/headers.py` (`script-src 'self'`,
`style-src 'self'`, `worker-src 'self'`, `connect-src 'self' https://tiles.openfreemap.org` ...). What they need:

- **MapLibre's worker** is our own file: `setWorkerUrl` with Vite's `?url` import of
  `maplibre-gl/dist/maplibre-gl-worker.mjs` (`src/probe/MapProbe.tsx`). MapLibre starts it as a module worker
  from this site, so `worker-src 'self'` is enough (no `blob:`). The worker runs under **its own file's** policy:
  served with the strict default instead, every tile request of the worker was refused (`connect-src`), so the
  built files must keep the app policy (they do: by path, `/assets/`).
- **ECharts' tooltip**: `renderMode: 'richText'` (drawn in the canvas). The default HTML tooltip is refused by
  the policy (`style-src-attr`, it writes style attributes).
- Catalyst, Headless UI and motion (the sidebar's current-page indicator, the phone menu's dialog) needed
  nothing: their styles are set through the DOM, which the policy allows.
- `Permissions-Policy`: Chromium (Linux) warned about two feature names it doesn't know, `bluetooth` and
  `web-share`; they were left out of the header.
- OpenFreeMap's Liberty style is copied here (`src/probe/liberty.json`), so the repo fixes the hosts the map
  asks (tiles.openfreemap.org only); its sources stay remote (the tile version changes weekly).

## The browser check

`scripts/browser-check.mjs` (Node, `playwright-core`, the box's headless Chromium; it never downloads a browser)
runs the **built bundle served by Django with its real headers**: a throwaway PostgreSQL, the development
settings with the dev login, the made-up athlete up to today, Django's development server on a free port.
Every route at 1280×800 and 390×844: home, settings (saves a zone, tries a wrong one, puts it back), each
placeholder, a click through the navigation, a page that doesn't exist, the probe (`/probe`: a map and a chart,
linked from nowhere). It **fails** on any content-policy violation (the page's and the map worker's), any
console error, any failed request to the app or any 4xx/5xx it didn't ask for, and any request to a host other
than the app and `tiles.openfreemap.org`. The tile host is answered by the check itself (empty tiles, a 1×1
image) and every request to it is listed; `--real-tiles` lets those requests out, once, to confirm the host
list. Screenshots with `--screens DIR`. Everything it starts is stopped again, also on failure.
