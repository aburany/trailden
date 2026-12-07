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
npm run check:build    # a fresh build equals the committed one, byte for byte
npm run check:browser -- --screens DIR   # the browser check (below)
```

pytest runs `typecheck`, `test` and `check:build` too (`web/tests/test_frontend_build.py`, about 5 s), so a
stale build, stale API types or a stale list of server paths fails the Python tests as well. It needs the
packages installed (`npm ci` here): without them that test fails, it never skips.

No `npm install` without a reason: packages are pinned (`.npmrc`: two weeks old at least, exact versions).

## How it is put together

- `src/App.tsx`: the routes. `src/layout/Frame.tsx`: Catalyst's sidebar layout; `src/layout/nav.ts`: the pages
  and the step that brings each one not built yet (7c: fitness, records, heatmap).
- **The pages of step 7a** (each a lazy route: its own chunk, so the entry chunk stays small):
  - `src/pages/Workouts.tsx` (`/workouts`): the list, newest first, 25 a page; the page is in the address with
    absolute links (`/workouts?page=2`; anything that isn't a page number is page 1). Each row: the athlete's name
    (or the sport's default), the sport, the server's day and local time, and the cleaned distance, moving time,
    pace or speed (by sport), climb and load; a pending workout has a badge and no numbers. A row links to
    `/workouts/<id>`. Empty states: no workouts yet, and a page past the end.
  - `src/pages/Calendar.tsx` (`/calendar`, `/calendar?month=2026-11`): the server's six weeks (Monday first) with
    each day's workouts (the sport and its distance, else its time), today marked from `me`, the month before and
    after as links, and an eighth column with each week's totals as the server summed them. A cell shows three
    workouts, or two and "+ N more", which shows the day's list below the grid. On a phone, the block's small form:
    a dot per workout (at most four), a tap shows the day's list and its week's totals below.
  - `src/sport.ts`: **the one sport module**: each sport family's label, default name, badge colour, dot and
    whether it shows pace (per km, per 100 m for swimming, per 500 m for rowing), speed or neither. Typed
    `Record<Sport, ...>` by the API's `Sport` enum (`openapi.ts`): a family missing or extra is a compile error
    (checked by planting both), and a test holds its keys to `web/openapi.json`.
  - `src/layout/FreshnessNotice.tsx` with `src/api/freshness.ts`: a small notice at the top of every page while
    something waits for the worker: "Updating" (it refreshes the page's data by itself when it clears), or "Stuck"
    with why and the plain link to `/status`. `GET freshness` is asked every 5 s while something is pending, every
    30 s while it is stalled (nothing works on it: it changes when the worker starts again or a job is queued,
    minutes away; a stuck worker over an evening then costs a sixth of the calls, and a worker that came back
    still shows within half a minute), else at a page change or a window focus when the last answer is 30 s old.
  - `src/blocks/`: the Tailwind Plus Application UI blocks the pages use, adapted to TypeScript and to Catalyst's
    palette (month view, stacked list, empty state), under the same licence as Catalyst: read
    `src/blocks/NOTICE.md`. Catalyst comes first where it has the piece (heading, badge, button, pagination). The status page is a
  server page: a plain link (`src/serverPaths.ts`, the server's reserved paths, held to `views.RESERVED` by a
  test). `src/catalyst/link.tsx` is the kit's one file adapted: React Router's link for the app's paths (and for
  an href that starts with `?` or `#`: another query or place of the same page, a list's paging), a plain link
  for server pages and other sites.
- **A workout's page** (step 7b, phase A; a lazy route), `src/pages/Workout.tsx` (`/workouts/<id>`): a back link to
  the list; the name (or the sport's default), the sport, indoors, the server's day and local time; the cleaned
  numbers as stats (`src/blocks/stats.tsx`: distance, moving time, pace or speed by sport, climb, load points,
  average heart rate and power where there are; which method gave the load points); a notice when the numbers
  are missing (pending) or out of date (another version of the maths, or worked out for the sport it had before:
  "being worked out again" while the worker runs, from `freshness`); the records badges ("2nd best 5 km at the
  time", `src/records.ts`: the words for the engine's effort codes, ranks and years, and each value in its unit);
  the map; the charts; the edit form; and, apart and named as such, **as recorded**: what the file itself said
  (a car drive is in it). An address that isn't a workout's id asks nothing (`api/workout.ts`, `workoutId`); a
  404 says "No such workout".
- **The charts: one shared module, `src/chart/`** (7c's fitness and records charts use it too). `setup.ts`
  imports ECharts piece by piece (`echarts/core`, the line chart, grid, tooltip, axis pointer, zoom, canvas
  renderer), and every chart starts from it: `useUTC`, no animation, and **the tooltip drawn in the canvas**
  (`renderMode: 'richText'`, `tooltip()`). `WorkoutCharts.tsx` (loaded through `lazyPage`, only with the
  workout's numbers: ECharts is in its own chunk, `WorkoutCharts-*.js`, about 540 kB, 182 kB gzipped) draws one
  chart per channel, stacked on one x axis: **speed or pace by sport** (`series.ts`: pace is the distance per km,
  500 m or 100 m over the bucket's mean speed, never a mean of paces; its band is that over the highest and the
  lowest speed; a bucket too slow to read as a pace is a gap; the pace axis is capped at 1.6 times the median, so
  a standstill doesn't flatten the rest), **heart rate, power, altitude, cadence**, each with the band from its
  buckets' lowest to their highest value. **A channel with no real values is hidden** (every mean missing or 0:
  a strength file's speed of zeros). **Time or distance on the x axis** (a switch; distance only when the
  workout has one). **A zoom** (the wheel, a pinch, the slider) asks the server for the window shown
  (`first_s`/`last_s`, at most 2000 buckets, the window's width a pixel each): its finer buckets are drawn in
  place of the whole workout's there (`merged`), down to the seconds; "Whole workout" goes back. The tooltip
  lists every channel at the pointer. When drawn it marks its container (`data-chart="ready"`,
  `data-channels`, `data-axis`, `data-window`, `data-window-drawn`, `data-bucket-s`).
- **The pointer's place on the map.** The second under a chart's pointer (`secondAt`: on the distance axis, the
  nearest bucket's) goes to the page, which hands it to the map: `RouteMap` marks where the route was then (a
  blue dot; `route.ts`, `pointAt`: between the two nearest points of the segment that holds that second, or the
  nearer end of a pause), and takes it away when the pointer leaves the chart. It says what it drew
  (`data-hover`, `data-hover-at`: where on its canvas, in pixels, never a place, and `data-hover-on-line`: whether
  the route's line is drawn under the mark, from MapLibre's rendered features). No position is printed anywhere.
- **The edit form** (`src/pages/WorkoutEdit.tsx`, in the workout page's chunk; its rules in
  `src/pages/editFields.ts`, tested): an Edit button opens a Catalyst dialog with the name, the sport ("As the
  file says", or one of the sport module's) and the RPE (a decimal comma, "7,5", is 7.5); Save sends `PUT
  .../edit` with the CSRF token (the fetch wrapper). The server checks every field (the form is `noValidate`: the
  browser's own checks would hide the server's codes); a refusal shows under its field with its code, and one
  that names no field (`busy`, streams gone, a 422 on no field of the form) as a problem of the form, above the
  buttons. **The dialog closes as soon as the save answers** (review of 7b, S6: the save's callbacks return
  nothing, so TanStack waits for none of the calls they start). The answer replaces the page's at once (the new
  numbers); when it says the records wait (a new sport or RPE), the freshness answer the frame holds is set to
  pending first (S2), so the frame always sees pending turn into done and asks the page again, also when the
  worker finished before the next freshness answer ("the records are being worked out" never sticks); a new name
  alone queues nothing and says nothing of the kind. Then the page, its route, its chart, the list, the calendar
  and the freshness answer are asked again, also after a save that failed but may have stored the edit (a 500,
  no answer): the page shows what is stored. Not after a refusal (a 4xx: nothing stored). The name is shown as
  text everywhere (React makes no markup of it). No delete button (design review, S12).
- **The map: one shared module, `src/map/`** (7c's heatmap uses it too). `setup.ts` sets MapLibre's worker URL
  once (the module's first load) and holds the style (`liberty.json`, OpenFreeMap's Liberty copied here) and
  `newMap` (cooperative gestures: a page scrolls past the map; no full-screen button). `RouteMap.tsx` draws a
  workout's line: the training segments solid (rose), the stretches cut out of the training time (a car drive, a
  lift) dimmed (grey, dashed, 60 % opacity), the start (green) and the finish (dark) as circles, fitted to the
  route's box (`route.ts`, pure, tested). Loaded only through `lazyPage`, only for a workout with a line: MapLibre
  is in its own chunk (`RouteMap-*.js`, about 1.1 MB, 300 kB gzipped). No map at all without a line (an indoor
  ride without positions, a pool swim, strength); a virtual ride with positions shows its route, said to be
  indoors. While the line is `pending` (a recompute of the athlete waits or runs: after an update every workout
  waits for minutes) the page asks for it every 5 s (every 30 s while the freshness answer says stalled), so the
  map appears by itself; `missing` (no line, and nothing will make it before the next update: the engine refused
  it, or a recompute failed) says "The map is made at the next update" and is never asked for again (review of
  7b, M1). When the map has drawn it marks its container from what MapLibre rendered (`data-map="ready"`,
  `data-route-drawn`, `data-cut-drawn`, `data-cut-opacity`): the browser check reads them. A new route (another
  workout, a line made again) resets them to "loading" first. The altitude band is stacked whatever the signs
  (`stackStrategy: 'all'`), so it is right below sea level too.
- `src/api/client.ts`: **the one fetch wrapper**. `credentials: "same-origin"`, `X-Requested-With:
  XMLHttpRequest` (Cloudflare Access then answers an expired login with 401, not a redirect), the CSRF token from
  `GET /api/v1/me` in `X-CSRFToken` on every unsafe call; a `csrf_failed` forgets the token, asks `me` again and
  sends the call once more (once). A 204 is success with no body (`undefined`); every other answer of the API is
  JSON (a contract test in `web/tests`). A 401, a network error or an answer that isn't JSON reloads the page
  once (never twice in a minute; the guard is in `sessionStorage`, or, where a private window refuses it, in the
  address: `?reloaded=1`, taken out of the address as the page starts and kept in memory until a good answer);
  so does Vite's `vite:preloadError` (a chunk an update removed). Never while `navigator.onLine` is false (the
  reload would show the browser's "no internet" page: the page shows `Problem` with a "Try again" instead), and
  never once the page is leaving (`pagehide`; a page shown again from the back/forward cache, `pageshow`,
  reloads as usual): a plain error then. **Never for a background call** (`request(..., { background: true })`,
  review of 7b, M2): a poll, an answer the page already shows asked again (`asPoll` in `api/freshness.ts`: the
  freshness answer and the route while pending; a query's first answer is the page's own call). One tunnel
  error page during a poll must not reload the tab and lose what is typed in a dialog: the poll fails with a
  plain `ServerUnreachable`, TanStack keeps the last answer (the page shows no problem over it), and the next
  tick asks again. Every other error is an `ApiError` with the API's `code`.
- `src/boot.ts`: the first module `main.tsx` imports, so the reload guards are installed before the router reads
  the address and before any page file is asked for.
- `src/lazyPage.ts`: **the one way to load a page (or part of one) from a chunk of its own** (a vitest test holds
  every `lazy(` in `src/` to it). While the page reloads for a chunk an update removed, Vite's import resolves to
  nothing: the load then just waits for the reload, so no error screen flashes.
- `src/pages/RouteError.tsx`: the root route's `errorElement`: our own screen (`Problem`, a plain "Reload the
  page" link and the plain link to `/status`) for a page that throws or a page file that can't be loaded, never
  React Router's.
- TanStack Query: `networkMode: 'always'` (the wrapper decides what a failed call means, offline included; the
  default would hold a query back offline and show "Loading…"); `me` has a `staleTime` of 30 s (a page change
  within it asks nothing; it carries the server's `today`, so it stays short).
- `src/api/openapi.ts`: the API's types, generated from `web/openapi.json` (never edited by hand).
- `src/format/units.ts`: **the one place numbers and days become text**: km, metres, h:mm:ss, pace (min/km),
  speed. A day comes from the server as `YYYY-MM-DD` and is never parsed into a local `Date` (`dayToUtcMs` for a
  chart's axis, which runs in UTC: ECharts' `useUTC`). A vitest test holds `new Date(` to this file (test files
  aside).
- Fonts: the system's (no font host, no font files). Nothing in `localStorage`; no service worker.
- MapLibre and ECharts are loaded only by a page that draws (their own chunks; a Python test checks the entry
  chunk holds neither). ECharts is imported piece by piece (`src/chart/setup.ts`).

## The content policy, as the browser check found it (7 Dec)

The built pages run under the app policy of `web/src/trailden_web/headers.py` (`script-src 'self'`,
`style-src 'self'`, `worker-src 'self'`, `connect-src 'self' https://tiles.openfreemap.org` ...). What they need:

- **MapLibre's worker** is our own file: `setWorkerUrl` with Vite's `?url` import of
  `maplibre-gl/dist/maplibre-gl-worker.mjs` (`src/map/setup.ts`, once for every map). MapLibre starts it as a module worker
  from this site, so `worker-src 'self'` is enough (no `blob:`). The worker runs under **its own file's** policy:
  served with the strict default instead, every tile request of the worker was refused (`connect-src`), so the
  built files must keep the app policy (they do: by path, `/assets/`).
- **ECharts' tooltip**: `renderMode: 'richText'` (drawn in the canvas, `src/chart/setup.ts`). ECharts' own
  HTML tooltip is refused by the policy (`style-src-attr`: its markers are spans with style attributes; planted,
  the browser check failed with 1184 violations). An HTML tooltip whose text is plain (no markers) passed: the
  policy refuses style attributes in markup, not styles set through the DOM, which is also how the charts' box
  gets its height. The canvas tooltip is the rule anyway: one way, nothing to keep in mind.
- Catalyst, Headless UI and motion (the sidebar's current-page indicator, the phone menu's dialog) needed
  nothing: their styles are set through the DOM, which the policy allows.
- `Permissions-Policy`: Chromium (Linux) warned about two feature names it doesn't know, `bluetooth` and
  `web-share`; they were left out of the header.
- OpenFreeMap's Liberty style is copied here (`src/map/liberty.json`), so the repo fixes the hosts the map
  asks (tiles.openfreemap.org only); its sources stay remote (the tile version changes weekly).

## The browser check

`scripts/browser-check.mjs` (Node, `playwright-core`, the box's headless Chromium; it never downloads a browser)
runs the **built bundle served by Django with its real headers**: a throwaway PostgreSQL, the development
settings with the dev login, the made-up athlete up to today, Django's development server on a free port.
Every route at 1280×800 and 390×844: home, the workouts and the calendar (below), a workout's page (below),
settings (saves a zone, tries a wrong one, puts it back), each placeholder, a click through the navigation, a
page that doesn't exist. (7.0's probe, `/probe`, is gone: the workout page carries the map, and the checks it
held moved there.) It **fails** on any content-policy violation (the page's and the map worker's), any
console error, any failed request to the app or any 4xx/5xx it didn't ask for, and any request to a host other
than the app and `tiles.openfreemap.org`. The tile host is answered by the check itself (empty tiles, a 1×1
image) and every request to it is listed; `--real-tiles` lets those requests out, once, to confirm the host
list. Screenshots with `--screens DIR`. Everything it starts is stopped again, also on failure; a run killed
with SIGKILL can't, and the next run names the `tdcheck*` folder it left (it never deletes it).

Step 7a's pages, at both sizes (screenshots `workouts`, `workouts-page-2`, `calendar`,
`calendar-previous-month`, `calendar-crowded-day`, `freshness-updating`, `freshness-stuck`, `workouts-empty`,
`calendar-empty`). `scripts/browser_fixture.py` (run through the same Django wrapper, `status.SYSTEMCTL` pointed
nowhere) adds to the made-up athlete five workouts two days before today (six on one day), names one with markup
(`<img src=x onerror=...><b>bold</b>`) and one of about 290 characters with a 204-letter word, through the real edit path,
and takes the newest workout's best efforts away (a pending row); it also sets the freshness states (a mark with
its job and a worker that answers: "updating"; a mark and no job: "stuck"; and clear). The check fails when:

- the list isn't 25 rows, the pending row shows numbers, the paging links aren't absolute, a page past the end or
  `?page=abc` isn't handled, or a row doesn't lead to its workout's page;
- today isn't marked, the month links don't move the address, the cells of the grid differ in height or spill
  (the day with six workouts), or the day's list doesn't hold them all;
- the name with markup shows as anything but text (an element in `main`, its handler's flag, a request for its
  image `/x`), or a long name makes the page scroll sideways or a row too tall;
- the "updating" notice doesn't show, or doesn't go when the state clears, or the page doesn't ask for its data
  again by itself; or the "stuck" notice doesn't link to `/status`;
- the problem's text on our error screen isn't red (7.0 fix round: Catalyst's `Text` made it grey).

Step 7b's workout page, at both sizes (screenshots `workout-run`, `workout-car`, `workout-virtual`,
`workout-swim`, `workout-strength`, `workout-pending`, `workout-markup`, `workout-missing`,
`workout-route-missing`, `workout-route-pending`). The car drive and the virtual ride are the made-up plan's own (`madeup.car_drive_day`
and `virtual_ride_day`, with the start and the days the check made the athlete with: the fixture's `setup` takes
them); the fixture adds a strength session. It fails when:

- a run with a route has no map, or its map drew no line or a cut one; the car drive's map drew no cut stretch,
  or drew it at full opacity (read from what MapLibre rendered, not from what the page gave it); the virtual ride
  has no map or isn't said to be indoors;
- a pool swim or a strength session shows a map (or a "map comes soon"), or has no numbers;
- the pending workout shows numbers; the name with markup shows as anything but text; the long name makes the page
  scroll sideways;
- an id with no workout (the API's 404) or an address that isn't an id doesn't say "No such workout";
- the run's charts don't show pace and heart rate, or the strength session's show more than heart rate (its file's
  speed of zeros must be hidden); hovering a quarter and a half of the way along a chart doesn't mark the map on
  the route's line both times, at places at least 10 px apart (review of 7b: not only on and off; 30 % and 70 %
  would be the same spot on an out-and-back), or leaving the chart doesn't take the mark away (read from what
  MapLibre drew); the wheel over a chart doesn't ask the
  server for a chart of a window and draw finer buckets, or "Whole workout" doesn't go back; distance on the x
  axis isn't drawn; any policy violation while the tooltip shows fails the step (screenshots
  `workout-charts-hover`, `-zoomed`, `-distance`);
- the edit form, on the strength session: an RPE of 11 doesn't come back as the server's `less_than_equal` under
  its field; a save of a name with markup, the sport Other and an RPE doesn't read back as text, or the page
  doesn't say "updating" and "the records are being worked out" while the records and fitness jobs wait, or
  both don't go once a worker has run them, **with every freshness answer held back by the check until the
  worker has run** (review of 7b, S2: the worker done before the first freshness answer after the save, the case
  that stuck); then all back as the file says (`work`: the fixture's worker) (screenshots `workout-edit-refused`,
  `-edit-form`, `-edited-updating`);
- with the edit dialog open and a name typed in it, two freshness polls answered with an HTML 502 (a tunnel's
  error page) load the page again, lose the typed text, or take the "updating" notice away; or the next poll,
  answered again, doesn't clear it (review of 7b, M2; screenshot `workout-edit-poll-failed`);
- a route not worked out and nothing waiting to make it (`noroute`: its row taken away, no job) doesn't say "The
  map is made at the next update", says "updating", or is asked for again within 7 s (review of 7b, M1:
  `pending` forever, asked every 5 s);
- a route not worked out yet (`unroute`: its row taken away, a recompute of the athlete waiting) doesn't show
  "updating" and the "map comes soon" box, or the map doesn't appear by itself, with no page load, once the
  recompute's work is done for it (`reroute`: the file read again through `processing.process_raw_file`, the call
  the recompute makes; only that workout, so the pending one stays pending).

Planted to check the check (step 7b): the car's stretch drawn solid with the run (2 failures: no dimmed stretch,
at both sizes); a map that ignores the pointer (the hover step failed at both sizes); a zoom that asks the server
for nothing (failed at both sizes); ECharts' own HTML tooltip (1184 policy violations). The zoom is driven with the
mouse wheel; the chart's place is read again before each move (a screenshot scrolls the page to the top).

A second Django server on the same database signs in an athlete without workouts (another made-up email) for the
two empty states. A page is loaded only once the current page's calls are done (`go`): a load cancels the calls
under way, which the check would count as failed requests (Playwright's `networkidle` is reached once per
document, and the pages poll). Planted to check the check: a name rendered as HTML and cells that show eight
workouts made it fail (15 failures: the markup shown as markup, the policy refusing its handler, `GET /x`, cells
of 174 and 112 px).

It also checks (review of 7.0):

- **the exact app policy** on the shell's answer and on the map worker's (`.mjs`) answer, read once from
  `headers.py` by Python itself; it fails when it saw neither (the worker starts on the workout pages' maps);
- **a page file an update removed**: on the home page, the workout page's chunk answers 404 and the app's own
  navigation goes to a run with a route. Gone once: the page must reload exactly once and then show the workout
  with its map drawn, with no error screen in between. Gone for good: one reload, then the reload guard holds
  back a second one and our error screen shows (both links checked), never React Router's.
