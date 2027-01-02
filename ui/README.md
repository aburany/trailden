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
  and the step that brings each one not built yet (none left since 7c's heatmap; the placeholder stays for the
  next).
- **Home** (`src/pages/Home.tsx`, the first dashboard: a fixed page, with the cards he chose below it). One question, `GET home`
  (`api/home.ts`), asked again when the window comes back, so a tab left open overnight doesn't show yesterday. Top to
  bottom: the notes that need him (nothing when there are none), this week next to the usual one (`HomeWeek.tsx`),
  fitness, fatigue and form with a small line of six weeks that leads to the Fitness page (`HomeFitness.tsx`), the
  milestones of the last 30 days (only when a round number was reached; the words are `src/milestones.ts`'s), the
  latest workouts, the records of the last 30 days (a row per workout) and the streak with four weeks of days (all in
  `HomeLists.tsx`, the notes too). Its words are pure functions in `homeText.ts`, tested. No word and no colour says that more is better (a source test refuses the words of risk).
  - **The entry chunk holds it**, so it loads no chart library: the small line is plain SVG (`chart/smallLine.ts`), in the
    Fitness page's two colours, faint and dashed while the numbers are still building up. The browser check fails when
    Home loads ECharts or MapLibre.
  - **A day's fitness numbers get their names and digits in one place** (`src/fitnessNumbers.ts`), for Home and the
    Fitness page's day panel.
  - **A note is one more entry** in `homeNotes` (`homeText.ts`): a link of a few words (one line on a phone), null when
    there is nothing to say. What it needs must come in `GET home`.
  - **The page never moves for the one late note** (the threshold suggestions): the gap above "This week" is always a
    line and its space high, and the note comes into it (`HomeNotes`). The browser check holds the suggestions back and
    compares where every part stands before and after. The suggestions are asked beside the page (`useOpenOffersBeside`, `askBeside`): a server that can't be
    reached for them never reloads Home; there is just no note.
  - **The cards** (`HomeCards.tsx`, words and numbers in `homeCardsText.ts`, tested): in the order he added them, half the width
    each on a large screen. A sport's bars are plain HTML with a sentence each for a screen reader. **Cards on Home** at
    the end opens a dialog with a switch for each (a dialog: a list folded open would move under the finger).
  - **The app suggests, he decides, and nothing moves.** The one suggestion stands where the next card would, with the
    button that does it and "Not now". It shows only when it is there as Home opens: one that comes later, and the next one
    after an answer, wait until Home is opened again (or the next day). Its place keeps its height once answered; a card shown
    comes into that very place; a card hidden so leaves its own place empty until Home is left. No longer true (the numbers
    wait, answered on another device): it goes out of sight, and its place stays. After an answer Home is asked again
    (`cardOptions` in `api/home.ts`); the browser check compares where every part stands before and after.
  - The account's facts that were here (who is signed in, the counts, the release) are a section of Settings
    (`AccountFacts.tsx`).
- **The pages of step 7a** (each a lazy route: its own chunk, so the entry chunk stays small):
  - `src/pages/Workouts.tsx` (`/workouts`): the list, newest first, 25 a page; the page is in the address with
    absolute links (`/workouts?page=2`; anything that isn't a page number is page 1), links to the first and the
    last page (icons with a spoken name on a phone), and **a choice of any page** between them. **A year and a sport
    picker** (each year and sport the server lists as having workouts) **and a search in the names** (sent with Enter or the
    button, never at a key; the server's rules: `web/README.md`), all in the address
    (`/workouts?year=2025&sport=run&name=park&page=2`); a new choice starts at the first page. Above the list, how many there
    are ("Only Run, 2025: 41 of 1,143, newest first.", `filterText.ts`): **a count behind a filter names it, says how many there
    are in all and has the link to them**, here, on the heatmap and on Records (a filtered count was read as all there is). The page, the count
    and the links are the answer's own, never the new choice over the old rows (`api/workouts.ts`, `listView`,
    `listHref`, `lastPage`, tested). Each row: the athlete's name
    (or the sport's default), the sport, the server's day and local time, and the cleaned distance, moving time,
    pace or speed (by sport), climb and load; a pending workout has a badge and no numbers. A row links to
    `/workouts/<id>`. Empty states: no workouts yet, no such workouts, and a page past the end.
  - `src/pages/Calendar.tsx` (`/calendar`, `/calendar?month=2026-11`): the server's six weeks (Monday first) with
    each day's workouts (**the workout's name**, his own or the sport's, with its distance or else its time under it),
    today marked from `me`, the month before and
    after as links, next to them **a choice of the month and of the year** (page fixes, S5: every month of every
    year from the first workout's to today's, months without workouts too; `api/workouts.ts`, `calendarYears`), and an
    eighth column with each week's totals as the server summed them. A cell shows three
    workouts, or two and "+ N more", which shows the day's list below the grid. On a phone, the block's small form:
    a mark per workout (at most four), a tap shows the day's list and its week's totals below. **Each sport's mark has
    a shape of its own** beside its colour (`blocks/sport-mark.tsx`: a square, a circle, a triangle, ...; hollow when entered by
    hand), and the line under the grid says which is which: the sports of this month only.
  - `src/sport.ts`: **the one sport module**: each sport family's label, default name, badge colour, mark (its shape and colour) and
    whether it shows pace (per km, per 100 m for swimming, per 500 m for rowing), speed or neither. Typed
    `Record<Sport, ...>` by the API's `Sport` enum (`openapi.ts`): a family missing or extra is a compile error
    (checked by planting both), and a test holds its keys to `web/openapi.json`.
  - `src/layout/FreshnessNotice.tsx` with `src/api/freshness.ts`: a small notice at the top of every page while
    something waits for the worker: "Updating" (it refreshes the page's data by itself when it clears), or "Stuck"
    with why and the plain link to `/status`.
    **An open page follows what changes** (review report B, B1): the answer's `changed` is a word that differs once anything he
    sees has changed (`web/README.md`, "Freshness"). When it differs, every question the pages hold is asked again, in
    place: no reload, no jump, a chart and a map stay, an open form keeps its text (`mustAsk`, tested). So a workout the hourly
    sync brings shows by itself. `GET freshness` is asked each time the window comes back, once a minute while the page is
    visible, never while it is hidden, every 5 s while something is pending (the data then at most every half minute, "All
    years" of the heatmap not at all, and everything once more at its end), every
    30 s while it is stalled (nothing works on it: it changes when the worker starts again or a job is queued,
    minutes away; a stuck worker over an evening then costs a sixth of the calls, and a worker that came back
    still shows within half a minute), and at a page change when the last answer is 30 s old.
    **Only the frame polls it**: a page that reads the answer (the form chart, the records page, the workout page
    and its route's poll) uses `useFreshnessAnswer` (`freshnessReadQuery`: the same query with
    `refetchInterval: false`), never the frame's options, which carry a timer for every observer (review of 7c,
    C1; a vitest test counts the calls with TanStack's own observers and fake timers, a source test holds the
    frame's options to `api/freshness.ts`). Measured there: in TanStack Query 5.108.3 a query's every update
    restarts all its observers' timers, so two polling observers fire together and share one call; a page alone
    with the frame's options would still poll by itself.
  - `src/blocks/`: the Tailwind Plus Application UI blocks the pages use, adapted to TypeScript and to Catalyst's
    palette (month view, stacked list, empty state), under the same licence as Catalyst: read
    `src/blocks/NOTICE.md`. Catalyst comes first where it has the piece (heading, badge, button, pagination). The status page is a
  server page: a plain link (`src/serverPaths.ts`, the server's reserved paths, held to `views.RESERVED` by a
  test). `src/catalyst/link.tsx` is the kit's one file adapted: React Router's link for the app's paths (and for
  an href that starts with `?` or `#`: another query or place of the same page, a list's paging), a plain link
  for server pages and other sites.
- **Back to where he was** (review report B, B6; `src/layout/trail.ts`, tested, and `BackLink.tsx`): a workout's back link leads to
  the page it was opened from, as it was (its filters, its month, its sport), and says its name: "Workouts", "Calendar",
  "Records". Opened directly: the list. The address of the page before is in the browser's history entry, so it lasts
  over a reload. **The scroll:** back (or forward) puts a page where it was, once it is tall enough again; another page,
  and another page of the list, starts at its top; a choice on the same page moves nothing. The answers of a page he left are
  kept for half an hour, so it is there at once. **The browser tab's title** says the page (`titles.ts`: "Calendar - Trailden"; a
  workout's its name).
- **A workout's page** (step 7b, phase A; a lazy route), `src/pages/Workout.tsx` (`/workouts/<id>`): the back
  link; the name (or the sport's default), the sport, indoors, the server's day and local time; the cleaned
  numbers as stats (`src/blocks/stats.tsx`: distance, moving time, pace or speed by sport, climb, load points,
  average heart rate and power where there are; which method gave the load points); a notice when the numbers
  are missing (pending) or out of date (another version of the maths, or worked out for the sport it had before:
  "being worked out again" while the worker runs, from `freshness`); the records badges ("2nd best 5 km", with "As they
  stood when you did it." said once over them, `src/records.ts`: the words for the engine's effort codes, ranks and years, and each value in its unit);
  the map; the charts; the edit form; and, apart, named as such and folded shut, **as recorded**: what the file itself said
  (a car drive is in it). An address that isn't a workout's id asks nothing (`api/workout.ts`, `workoutId`); a
  404 says "No such workout".
- **"Leave out of records"** (swim records fix, part 2), on a workout's page under its records: a Catalyst
  `Switch` for any workout from a file, any sport (none on one entered by hand: it has no records). On, the page
  says the workout is left out; "It's fine" (set on the records page) shows as a note with **Take back**. The
  answer is small (the word, and whether the records job waits), never the page: `afterChoice` sets the held
  page's word at once. **While it saves, the switch says so (`aria-disabled`) and ignores a second press; it is never
  `disabled`**, which would take the keyboard's focus away (B11; the settings' Save and the records page's buttons too).
- **"Not training"**, above it, for any workout: a boat trip or a drive counts for nothing and stays in the lists. Its load
  then reads "not counted", "Leave out of records" goes away (it is part of it), and a quiet badge (`NOT_TRAINING` in
  `src/sport.ts`) marks it on the list, in the calendar's day list and on Home. The week's sums there say how many they
  leave out. The switch shows what was pressed while it is saved and is never disabled, so the keyboard's place stays; the
  state after it is said in a `role="status"`. Every page's numbers are asked again after it, but not its own line and
  charts (`afterNotTrainingSettled`).
- **A workout entered by hand** (no file, `has_file` false in the API: importer part 2): one short phrase marks it,
  `ENTERED_BY_HAND` in `src/sport.ts` ("Entered by hand"), as a badge in the list, in the calendar's day list and
  on its page, and as a hollow mark in the calendar's cells and on a phone. Its page shows its numbers, no map (its route is "none"), no charts (none asked for), no records,
  and **as entered** in place of "as recorded": the list's type, times, distance, climb and rating, each that read.
  The edit form's sport says "As entered" for it. The browser check opens two (with a rating and without).
- **The charts: one shared module, `src/chart/`** (7c's fitness and records charts use it too). `setup.ts`
  imports ECharts piece by piece (`echarts/core`, the line chart, grid, tooltip, axis pointer, zoom, the mark
  line (step 7c), canvas renderer), and every chart starts from it: `useUTC`, no animation, and **the tooltip
  drawn in the canvas** (`renderMode: 'richText'`, `tooltip()`). **ECharts is one chunk both charts load**
  (step 7c): with a second chart page importing `setup.ts`, Vite puts it and ECharts into a chunk of their own,
  `setup-*.js` (547 kB, 184 kB gzipped), which the workout page's charts (`WorkoutCharts-*.js`, 8.5 kB) and the
  form chart (`FitnessChart-*.js`, 4 kB) both import; no page and nothing the entry loads holds it (a Python test
  reads the build for ECharts' `_echarts_instance_`; its old mark, "zrender", is in no built file, so that half
  of the test could never fail). `WorkoutCharts.tsx` (loaded through `lazyPage`, only with the workout's
  numbers) draws one
  chart per channel, stacked on one x axis: **speed or pace by sport** (`series.ts`: pace is the distance per km,
  500 m or 100 m over the bucket's mean speed, never a mean of paces; its band is that over the highest and the
  lowest speed; a bucket too slow to read as a pace is a gap; the pace axis is capped at 1.6 times the median, so
  a standstill doesn't flatten the rest), **heart rate, power, altitude, cadence**, each with the band from its
  buckets' lowest to their highest value. **Cadence is in steps a minute on a run, a walk and a hike** (page fixes,
  S4; `src/sport.ts`, `cadenceOf`): most files count one leg, some both. One decision for the whole workout, from its
  average as recorded, by the engine's own number (`hr_cadence_lock`: a cadence over 125 already counts both feet; a
  test reads it from the engine's code), used by "as recorded" and by the chart alike, also when zoomed. Rides stay
  as they are. **A channel with no real values is hidden** (every mean missing or 0:
  a strength file's speed of zeros). **Time or distance on the x axis** (a switch; distance only when the
  workout has one that grows: `hasDistanceAxis`, page fixes, C3: never for a ride on a trainer with 0 m). **A zoom** (the wheel, a pinch, the slider) asks the server for the window shown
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
  file says", or one of the sport module's) and the RPE (a decimal comma, "7,5", is 7.5). **What an empty field gives
  is said under it** (page fixes, S2 and S3; `nameHint`, `ratingHint`, tested): the title the workout came with
  (shown in the empty field), or the sport's own name when it has none; the list's rating (and which), or none. Save sends `PUT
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
- **The form chart** (step 7c, phase A; a lazy route), `src/pages/Fitness.tsx` (`/fitness`): fitness and
  fatigue above form, for the classic number or one sport at a time (a Catalyst `Select`: the classic number and
  the sports the server says the athlete has numbers of), over "3 months", "Year" (the default) or "All"
  (`blocks/button-group.tsx`, links). The address says both (`/fitness?sport=run&range=3m`, absolute links; a
  sport the sport module doesn't name, or a range that isn't one, reads as the default). The range's days are
  the server's today and first and last workout days (`me`) with calendar arithmetic (`api/fitness.ts`,
  `rangeOf`; at most the server's 7320 days: "everything" over a longer history says it shows the last 20 years).
  **A range ends on the later of today and the last workout's day** (review of 7c, C2): on a trip east a
  workout's local day can be home's tomorrow already, and it was off the chart until home's midnight. (The
  records page's totals: the server lists the period after today's too when a workout is dated there.)
  `src/chart/FitnessChart.tsx` (ECharts' chunk, through `lazyPage`) draws the two plots on one time axis: a
  sport's form in percent with its **usual level** dashed (amber), the classic number's form in points with a
  dashed zero line (its usual level is always 0). **Days before the numbers settle** (the history's first 126
  days) are drawn faint and dashed and said "still building up" with the day they settle (`chart/fitnessSeries.ts`,
  tested): not hidden, not numbers to trust.
  **When there are more days than pixels, a point is a week's average** (B9; `pointsOf`, `isWeekly`, tested; `data-points` says
  `days` or `weeks`): five years of days were a filled block of red and purple. The line under the chart says so, and that zooming in
  shows the days: from a day a pixel on, every day is drawn. A week is Monday to Sunday; the
  point stands in its middle; the week with the day the numbers settle is cut there, so no average mixes days to trust with
  days not to; a day without a number counts in none. A click still explains a day. Fitness is drawn over fatigue. **The form axis runs over the settled values** (review of 7c, S3:
  over "All" a sport's first weeks, down to about -600 %, left every settled day a thin stripe):
  `fitnessSeries.formAxis` (tested) takes the form, its usual level and, for the classic number, 0, on and after
  the day the model settles, a tenth of their spread to spare, out to round lines; the start-up beyond is cut off
  at the plot's edge and the page says so ("cut off at its edge"); when every day shown is still building up the
  axis follows the values shown. The chart reads back from ECharts what it drew (`data-form-axis`, the values at
  the form plot's edges) and its zoom window (`data-zoom`) for the browser check. The plots' heights follow the
  screen (`matchMedia`, a phone turned too). No shaded zone, no band, no word of risk (Ákos, 7c; a vitest test
  reads the chart's files, their code and text, for the words). Zoom with the wheel, a pinch or the slider: on the
  days loaded, no call. **A click or a tap on a day** (zrender's click and `convertFromPixel`; `utcMsToDay` in
  `format/units.ts`) marks it on both plots and explains it below (`src/pages/FitnessDayPanel.tsx`, `GET
  fitness/day`): its numbers (Catalyst-palette stats), each of fitness and fatigue with the workouts that make
  it (a Catalyst table: each a link to its page by its sport and day, its load, the weight it counts at, what it
  adds; the rest "earlier or smaller workouts, together"), form with the day before's fitness and fatigue it is
  made from, and the usual level with what it is made from. Buttons step to the day before and after; "Explain
  <the last day>" without a click. The page says when the numbers may change (`pending`: new workouts being
  worked out) and when they come from older maths (`outdated`: "being worked out again" while the worker runs,
  and no usual level until then). **The day's explanation says both itself** (review of 7c, S2: on a phone the
  page's notice is far above it), and the workouts are the loads as they are now while the numbers are stored:
  when they don't add up (`by.adds_up` false: a new or edited workout waiting for the worker, or rows of older
  maths) it says so next to the list ("These workouts add up to X, not the Y shown: ..."). The fitness under
  which a sport has no form is the server's (`form_floor`), never a number of the page's own. The colours are in `chart/colours.ts`, apart, so the page's legend doesn't load
  ECharts. On a phone the picker takes the width, the range links wrap, the plots are lower, and the table
  scrolls in its own box.
- **The records page** (step 7c, phase B; a lazy route), `src/pages/Records.tsx` (`/records`), the records first (B5): the
  line "6 workouts to check" (below) when there are some, what is new in the last 7 days (each with a link to its
  workout), each sport's
  records (each effort's best three, all-time or in one year, each with its value, its day as a link to its
  workout, "New", and "was 1st", its place when he did it, when that differs), the streaks of days and of weeks
  (stats), the milestones (below) and the totals of the last 12 weeks, the last 12
  months or every year from the first workout's (a Catalyst table, newest first; climbing hidden on a phone).
  **Weeks and months can be paged back**, 12 at a time, to the first workout's (page fixes, S5: `back` in the
  address, `totalsPages`, tested; another sport or period starts at the newest again). "How this works" says what
  runs on the clock and what counts moving time (S1). When the athlete's own answer (`GET me`) fails, the totals can't be asked
  for, and their section says so.
  One sport picker for the page (a Catalyst `Select`: "All sports", or a sport the server says has records)
  counts for the records and the totals; a year picker (the years the server lists) for the records; the
  period's links (`blocks/button-group.tsx`) for the totals. The address holds all three
  (`/records?sport=run&year=2026&period=week`, absolute links; anything the page doesn't know reads as the
  default: `api/records.ts`, `viewOf`, tested). The words for an effort and a place are `src/records.ts`'s
  (`effortName`, `placeText`; the workout page's badges unchanged). **A pool swim's distance record has two
  clocks** (the swim records fix): the server sends its race clock next to the value (`race_clock_s`), and
  the page says "swim time 20:00; race clock 21:00" (`clocksValue`, tested; only the time when there is no
  race clock), in a sport's list, under "New" and on the workout page's badges, with a few words above a
  sport's list that say what the two are (shown only when an entry there has both; they speak of those entries
  only, as the same list can hold swims with one time). The headings name the answer shown, never
  the new choice over the previous answer while it loads ("Loading..." beside them; review of 7c, C6). The
  page says when the records may change
  (`pending`) and when some aren't up to date (`outdated`: older maths, or a workout without its best efforts
  yet, `records_read`'s rule), from any of its answers; both can show at once (the made-up athlete's
  pending workout keeps the records outdated, so the check's "pending" step shows both). No chart: the totals are a
  table, so the page loads no ECharts (a Python test reads the build).
  **"Milestones"** (`GET records/milestones`, `useMilestones`; `src/pages/RecordsMilestones.tsx`, its words in
  `src/milestones.ts`, tested), after the streaks: all sports together, then each sport, or the picker's alone. A row for each
  of workouts, distance, climb and moving time that has reached a step: the last round number, its day as a link to
  the workout that reached it, and the next one with what is missing ("Next: 5,000 km, 312.4 km to go"); every earlier step is
  folded shut. Then the Eddington number with the sentence that says what it is, and the best month and year next to
  this one. **A sport with few workouts shows little** (`shownOf`): a measure without a step isn't there, an Eddington
  number of 0 or 1 neither, and without any step it is one line ("3 workouts so far; the first step is 10."). A
  sport without workouts has nothing. No forecast, no praise, no badge. "Explored squares" is a row of all sports
  together, from 100 on, without a next step.
  **"6 workouts to check"** (swim records fix, part 2; `GET records/check`, `useRecordsCheck`), over the records, shut:
  a line that opens to the
  all-time swim record holders that look wrong, a line each: a link to its workout, its reasons as badges in his
  fixed words (`CHECK_REASONS` in `src/records.ts`, typed by the contract's enum), its two buttons, and "5 records", which
  opens to the records it holds with the
  next best (`checkedRecordText`, "100 m, record: 1:02; your next best 1:20", or "100 m, 2nd: 1:04" for a place;
  both clocks of a pool swim's next best when it has them; only for a workout with both reasons, which record has which,
  `CHECK_REASONS_SHORT`; a record without one greyed). The buttons are **Leave out** and **It's fine**; under the line another
  one, "2 workouts left out of the records", with **Put back**. Home's note opens the page with the list open
  (`/records#check`). The list to check is shown for all sports and for the sports the server checks
  (swimming), whatever the year; the workouts left out for all sports and for their own sport, swimming or not
  (`checkShown`, tested; page fixes, C1); nothing at all when there is neither. While the records are being worked
  out it says so (`checkNotice`), never "Nothing left to check" then. The buttons are the switch's call
  (`api/workout.ts`, `useSetRecordsChoice`): its answer sets the frame's freshness to pending when the records job
  waits (as an edit's save), and the check, the records, what is new and the workout are asked for again; when
  the job is done, the frame asks every page's data again, and the next holder shows.
- **The heatmap's two views**, "Lines" (next entry) and **"Explored"**: the squares of the map the outdoor training went
  through (`GET explored`, `api/explored.ts`; the numbers are the server's, the words `src/explored.ts`'s, tested). The switch is in
  the address (`&show=explored`) beside the year and the sport, which stay when it is used; only the view shown is asked for.
  - **The map** (`src/map/ExploredMap.tsx`, lazy; the grid's sums in `src/map/squares.ts`, pure, tested): one light violet with
    a thin edge over the app's own map, names above it, light and dark alike, since the map itself is light in both. It
    starts where most passes are, by the rule of the lines; the line over it says how many squares are far from there.
  - **A square clicked, tapped, or picked with Enter** says its first and newest visit, each a link, and how many workouts
    passed; with a sport chosen it says "Only Ride" first, since all of it is that sport's. The answer holds all of it: a tap
    asks for nothing. **The keyboard:** the map takes the focus and shows a cross in its
    middle; the arrow keys move the map, Enter picks the square under the cross, Escape or "Close" shuts the words.
  - **While squares are being worked out** (`pending`) the line says "so far" and calls none new, and the page asks again by
    itself: every half minute with a year, every five minutes with all years, and as soon as the job is done (the frame's
    freshness). A square tapped then, or while some workouts can't be counted (`missing`), says "so far" too.
  - A workout's page says "5 new squares on your explored map.", over its route, only when there are any.
- **The heatmap** (step 7c, phase C; a lazy route), `src/pages/Heatmap.tsx` (`/heatmap`): one year's (or every year's) light lines
  of the outdoor workouts on a map (`src/map/HeatmapMap.tsx`, lazy too: MapLibre's chunk), a place's colour saying
  how many workouts pass there (heatmap round 3, below). Only training segments of outdoor workouts are drawn: never a car
  drive or a lift cut out of a workout, never an indoor workout (the server sends no others). A year and a sport
  from two pickers; **the address holds the year, the sport and which of the two views, and nothing else** (`/heatmap?year=2026&sport=run`;
  no map hash, no view, no box: `api/heatmap.ts`, `viewOf`, tested), nothing goes into browser storage, and the
  page asks the server for a year only (`GET /api/v1/heatmap?year=`: the whole world, never a box; the sport is a
  filter of the year's lines in the page). Without a year in the address, that of the last workout with a line (`last_line_day` of `me`: after New Year the last workout is often an indoor one). **The
  first view** (`map/heatmap.ts`, `firstView`, pure, tested; our choice) fits the lines whose middle is within
  300 km of the median of all the lines' middles, when those are most of them: where most workouts are, so a
  trip abroad doesn't shrink home to a dot; the page says how many are far from there ("zoom out to see them").
  The longitudes are taken where no group of lines is cut (in the middle of the widest gap between them), so a
  place across the date line stays one place and its view runs past 180. When no place holds most of them (two
  places far apart, as many lines in each) the view fits every line and the page says they are in places far
  apart: never the whole world while there are lines, never "where most of them are" when no place is (review
  of 7c, C5; vitest cases for both). The map fits again only when the
  year or the sport changes: a line that arrives later is added where the athlete is looking. A click or a tap on
  a line opens its workout. The page says when some lines of the year are `pending` (a recompute waits or runs:
  it asks again every 30 s, "All years" every five minutes, as a poll, a background call; review of 7c, S4: a year is a few hundred kilobytes, so
  not every 5 s through a whole first recompute; the line still comes as soon as it is made, since the frame's
  freshness answer, asked every 5 s, is pending too and asks every page's data again when it clears) or
  `missing` (nothing will make them before the next update: never asked again), when some are `outdated` (all
  three of the year shown, the server's), and when a year held more than one answer does (`capped`). When the map has drawn it marks its container:
  `data-map="ready"`, `data-drawn-for` (`<year>:<sport or all>`), `data-drawn` (each workout's id with
  how many of its segments are in view, light and detailed together: ids and counts, never a place; since round 3 worked
  out from the lines given to the layer, `summaryInView`: MapLibre can't be asked about a layer of our own) and `data-lines`.
  **How high the maps are** is in `src/map/box.ts`, for each map and for the grey box that keeps its place while it loads.
  The heatmap's map takes the height the window has left: the page says `data-fill-window`, the frame (`layout/Frame.tsx`) then
  makes it as high as the window, and the map is the part that grows, with the legend under it still in the window. It is never
  lower than 28rem on a phone and 36rem elsewhere: in a lower window the page scrolls. It is as wide as every page's column, not
  wider: the height is what limits the lines. A workout's map takes 42 % of the window's height, 24rem at least, so the
  charts whose pointer it follows stay in sight.
  **Heatmap round 2:** the year picker's first choice is **"All years"** (`?year=all`; the server is asked for no
  year; the default stays one year). Both maps have a **north arrow** under the zoom buttons
  (MapLibre's compass): it turns with the map (rotation is on, as before: right-drag, two fingers, Shift and the
  arrow keys), and a click on it turns the map back to north (a tilt stays). **Zoomed in, the detailed lines:** from
  zoom 13 on (`map/heatmap.ts`, `DETAIL_ZOOM`: the light line was made for zoom 12, where its 25 m are two pixels),
  once the map has stood still for a quarter of a second, the map asks for the detailed lines of its view's box
  (`POST /api/v1/heatmap/detail`, `api/heatmap.ts`: the box in the body, never in an address; the query key holds
  it in memory only, `gcTime` 0) unless the last answer still covers the view (it covers the box grown by a quarter
  each side). The view's box is shrunk to the server's limit around its middle when larger (a tilted map, a huge
  screen: `askedBox`). The answer is drawn in place of the light lines where it covers: both
  are cut at the answer's box (pieces cut where they cross its edge: a drawing only, the server still sends stored
  points), the detailed lines drawn inside it and each answered workout's light line outside it (`detailFeatures`,
  `lightFeatures`, pure, tested), so they meet at the edge, nothing is drawn twice and nothing is blank; a workout
  the answer lacks keeps its light line. Below zoom 13, and outside the answer, the light lines. A call the map no
  longer needs (it moved on) is
  cancelled: TanStack aborts it, and the fetch wrapper passes the abort through (`signal`, never "unreachable",
  never a reload). A capped answer leaves the older workouts light and the map says so. More attributes on the
  map, counts only: `data-zoom`, `data-detail` (`off`, `loading`, `ready`, `failed`), `data-detail-drawn`,
  `data-detail-points`, `data-light-replaced`, `data-detail-answers`.
  **Heatmap round 3, the colours:** orange where one or two workouts pass, red where they do regularly, nearly black on the usual
  streets (MapLibre's own see-through lines were all the same red after eight of them).
  - **The scale** (`map/heatScale.ts`, pure, tested): a logarithm from 1 to its dark end, which is a fifth of the workouts
    drawn as the nearest of 5, 10, 20, 50, 100, 200 (90 workouts: 20; 900: 200). It depends on the year and the sport, never
    on where the map is. The **legend** under the map draws the same colours with 1, one or two counts between and
    the end ("20+") at their true places.
  - **The count** (`map/heatLayer.ts`, a MapLibre custom layer of our own, no package): each frame that moves, the lines
    are drawn into a picture nobody sees, each adding one where it passes, then as thin smooth lines into a second one,
    then the lines are coloured by the count. **A workout counts once at a pixel**, whatever it does there (out and
    back, laps, the joints of its pieces, its light line meeting its detailed one): each has a depth of its own, and a pixel
    takes a workout only once. It is "how many pass **near**" in one way: a workout counts up to 10 m beside its
    detailed line, 20 m beside its light one (and always a pixel past the line's edge), since two runs along one
    street are never on the same pixels when zoomed in. So two paths closer than that share a count, a side street's
    first metres have the main street's colour, and further out a pixel holds several streets.
  - **The lines' points** go to the graphics card once an answer (`map/heatLines.ts`, pure, tested: whole numbers,
    about a centimetre fine; 4 ms for 58,000 points here, 14 ms for 190,000), a frame sends only where the map is, so they move with it.
    Light and detailed lines are in one list, counted together: no seam where they meet.
  - **Under the lines** the app's map with a white veil (45 %), the names above both; street names get a white edge.
    On this page only: a workout's map stays as it is. Lines are 2 pixels wide at zoom 9 to 12, 5 at 17, and wider again
    far out, where a trip is a dot.
  - **A click or a tap** opens the newest workout within three pixels of a line's edge (`underPointer`), the
    pointer says so.
  - **When it can't:** a graphics card that refuses the programs or the pictures: the plain lines of before, without
    veil and legend (`data-colour="lines"`). No WebGL 2 at all: MapLibre itself can't start, the page says so in the map's
    place. A lost graphics context: a notice, and the lines are put back when the browser gives it back. Leaving the page
    frees everything.
  - **More attributes:** `data-colour` (`count`, `lines`), `data-scale-top`, `data-under` (how many workouts pass under
    the pointer: a count).
  - **Measured** on the dev box, which has no graphics card (the processor draws; 936 x 576 pixels; a whole frame, the map
    included, drawn and waited for; without any lines 12 to 20 ms): 1,000 lines (64,000 points) 63 to 70 ms, the
    biggest answer (1,000 lines, 198,000 points) 111 to 115 ms; MapLibre's own see-through lines with the same answer 93
    to 128 ms. Of it the page's own work is 3 ms a frame. Drawing each piece as an instance of one rectangle took ten times
    as long: the vertices read the points from a picture instead.
- **The thresholds page** (`src/pages/Thresholds.tsx`, `/thresholds`; linked from the settings and the form chart):
  today's suggestions, a card for each sport with what is in force, where it came from and its history,
  and the steps of the past. **The first screen is for the suggestions and the values** (his wish): the page's explanation is
  in "How this works", what each value means in "What these mean" at the end of its card. What he needs before "Accept" is never
  folded: what the value takes the place of, from when it counts, whose load changes, the workouts it rests on, the warnings. **Nothing is chosen beforehand and there is no "accept all"**: each suggestion has its own
  "Accept" and "Not now", with the workouts it rests on and every warning next to them. A first value of today counts for
  the whole past, so it says when the steps of the past have other values. `ThresholdForm.tsx` is the form for one
  sport: a pace is typed as `4:35`; a threshold heart rate over its max is said while it is typed (`clashOf`); what the
  server refuses is shown at its field. All words and the reading of typed text are in `thresholdText.ts` (pure,
  tested); the calls in `src/api/thresholds.ts`. A removal names the value he saw: when the entry holds another one now,
  nothing goes and the list is asked again. A suggestion says when it would replace a value typed for that day.
  After a change every page's data is asked for again. **The resting heart rate's suggestion** rests on days, not on
  workouts: one line says how many, from when to when and between which numbers, and opens to all of them. It names the
  app's guess when that is what it replaces, and says how many workouts of each sport get another load and which way,
  before "Accept". While the files are still read for it (`resting_hr_files`) a line says so.
  **What a press answers is said where the press was** (`Answer`): above the list it was in, or in the sport's card for a
  value typed in or removed, brought into view and with the keyboard focus. A button that waits is `aria-disabled`, not
  `disabled`, which would drop the focus. With nothing open, the top says how many wait in the list of the past.
- **The Garmin sync** (`src/pages/GarminSync.tsx`, a part of Settings with its own question): the switch, "Sync now", how the
  last run went, what to do about a refused key, the workouts that didn't come. All words are in `garminSyncText.ts` (pure,
  tested: every code of the API has some). `src/api/garminSync.ts` asks every 3 seconds during a run, every 10 while one is
  due, else once a minute, and when a run ends every other page's data is asked again. A run that should have begun half an
  hour ago is said to be late, with a word on the page Status (the worker may be down).
- **The weight page** (session 1.9; `src/pages/Weight.tsx`, `/weight?range=3m|all`, a year when the address says nothing): the last weight
  and its day, the change over four weeks and a year ("0.4 kg less, smoothed", since which day), and the chart (`chart/WeightChart.tsx`): a dot a
  day and the server's smoothed line, broken where the server says it begins again; the axis goes up to today, and shows 4 kg at least. No goal, no advice, no colour for more or less. A form to
  type one in (a comma works), to correct and to remove it. The words, the ranges and the cut are in `weightText.ts` (pure, tested).
- **The sleep page** (session 2.8; `src/pages/Sleep.tsx`, `/sleep?range=90|year&month=2026-11`; 30 days and the newest month when the address says nothing): last night (a line on what was unusual, hours asleep, from when to when, naps),
  its stages as one bar of HTML with each stage's name, length and usual range under it, and the other numbers, each with "as usual" or how much more, less, later or earlier than usual. Then the chart
  (`chart/SleepChart.tsx`): two plots with an axis each, never two axes on one, the hours asleep and under them the training load of the same day; over a year a bar is a week (the nights' average, the loads added up), because
  365 bars are no bars on a phone. Then the nights of a month, "Earlier" and "Later". No score, no goal, no word or colour for good or bad. The three stages' colours are checked to be told apart by a colour-blind eye
  (`chart/colours.ts`); names and lengths stand beside them. Every situation without last night has its sentence (`situationText`). The words are in `sleepText.ts` (pure, tested).
  **The line on what was unusual** (`SleepRemark.tsx`, words in `remarkText`): under the heading of the night shown, here and on its card on Home, and nowhere else. The server decides everything in it (`remark`); the page only has the
  words: "Unusual for you: slept 1 h 20 min less, heart rate 6 higher. Two hard days before it.", "Nothing unusual for you.", or how many nights there are to compare with. It names what was there, and never that one came from the other.
  On Home's card, which night it is stands under the numbers when it is last night, else above the line: it would read as if it were about last night.
  **Last night isn't here yet:** the server says so (`now.look`); then Sleep, and Home too, sends `POST sleep/look` once (`useLook` in `api/sleep.ts`) and asks its own question again every 5 seconds until the fetch is over. When the
  call doesn't get through nothing is said, and it is sent again with the next answer (he comes back to the tab). The page never decides when to ask Withings: the server does.
  **With the ResMed machine's nights** there is a second chart (the same component: hours with the mask on, events an hour under them; a week's events are over all its hours), and a line of its own under each night in the
  list. With the machine alone its last night stands on top and nothing speaks of a mat; with the mat alone nothing speaks of a machine.
- **A night's own view** (`/sleep?night=2026-12-29`, `src/pages/SleepNight.tsx`; words in `nightText.ts`, what it shares with the page above in `SleepParts.tsx`): one time line, then the mat's numbers and the machine's, side by side on
  a wide screen. The line is HTML: a row for the time in bed (paler until he fell asleep), one for the mask, one for each kind of event there was, over the same hours. A mark is as long as the event and never under 2 pixels.
  Events are all one colour. Seconds and hours come from the server (`line`); nothing here works out a time. A phone names at most six hours. To him it is a page of its own: a step to it lands at the top
  (`layout/trail.ts`), Back leaves the list where it was, and the tab has its own title.
- **The health page** (`src/pages/Health.tsx`, `/health`; the words in `healthText.ts`, pure and tested; the forms in `HealthForm.tsx`): the heart health score and Fitness next to each other, never added up, then the score's eight
  parts: the value, where it comes from, what is missing, its points as a bar (one colour for all: nothing judges), and the points a year ago (not a word of it while none of the eight is known from then). No total while a part is missing. The server rounds and gives the points; the page
  works out one thing, how much Fitness changed, from the two numbers as it shows them. A form for each of the six kinds: a measured number is never filled in from the last one, what stays the same is (the unit, the ticks, the
  answers). A food question without an answer is named, never taken for a "no". The recipe with every limit is in "How this works". A value that can't be read any more is never "missing".
- **The progress page** (batch 6; `src/pages/Progress.tsx`, `/progress`): per sport, his most trained one first, one sentence, the level over
  time with its range (`chart/ProgressChart.tsx`), what the numbers can't see (always shown, never folded), and the comparisons with a year, three
  and five years ago, each with its range and, folded, what it rests on, with links to workouts. **The sentences are the server's**; `progressText.ts`
  (pure, tested) only writes numbers and cuts the axis. A change is told in words ("10 % faster than then"), so no sign can seem to contradict the chart's, where 0 % is the
  last day; what can't be told has its likely range only. Above the answers one line says when they are older (a change, or only a new week) or when they
  haven't come for more than a day. "Can't say" looks like any other answer: no colour, no warning. 0 % is the last day, up is always
  better or faster; for swims each mark of the axis also says its pace. Where there were too few workouts the line stops. The range is two stacked lines,
  the room between them filled; a range many times higher than the line is cut off at the plot's edge, which the page says. No score, no traffic light, no praise.
  Home has a line per sport that has a word now (`ProgressLines` in `HomeLists.tsx`), else nothing.
- **Withings in Settings** (`src/pages/WithingsSection.tsx`, words in `withingsText.ts`, calls in `api/withings.ts`): "Connect Withings" goes only to
  an address that begins with `https://account.withings.com/`; how the sign-in ended comes back as one word in the address, is said once and
  taken out again; one that failed next to a connection that works only says that nothing changed. "Last fetched" is the last good one; a
  try that failed is beside it. After a disconnect it says whether Withings was told. A running fetch is asked after every few seconds,
  until it ends. A test reads the server's codes: each has its words.
  Weights and nights are counted apart, and kept or deleted together. **Sleep not allowed** (`sleep_refused`): said, with "Connect again", and the weights go on. **The nights alone failed** (`nights_result`, `nightsText`): said under a connection that works.
  **Weights and nights that can't be read** (`unreadable`, `unreadable_nights`) and a server without its encryption key are said here with what to do, and on the weight and the sleep page with a link here. All
  of them unreadable means another key: "Connect again" (`mustReconnect`); only some: the next fetch writes them anew.
- **The map: one shared module, `src/map/`** (the workout page's map and the heatmap; one MapLibre chunk both
  load, a Python test reads the build). `setup.ts` sets MapLibre's worker URL
  once (the module's first load) and holds the style (`liberty.json`, OpenFreeMap's Liberty copied here) and
  `newMap` (cooperative gestures: a page scrolls past the map; no full-screen button). `RouteMap.tsx` draws a
  workout's line: the training segments solid (rose), the stretches cut out of the training time (a car drive, a
  lift) dimmed (grey, dashed, 60 % opacity), the start (green) and the finish (dark) as circles, fitted to the
  route's box (`route.ts`, pure, tested). Loaded only through `lazyPage`, only for a workout with a line: MapLibre
  is in its own chunk (`setup-*.js`, named after `map/setup.ts` since two maps share it, about 1.1 MB, 300 kB
  gzipped; the heatmap loads the same one). No map at all without a line (an indoor ride without positions, a
  pool swim, strength); a virtual ride with positions shows its route, said to be indoors. While the line is `pending` (a recompute of the athlete waits or runs: after an update every workout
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
  **Every page's data is asked for this way** (page fixes, C4; `ask` in `api/freshness.ts`, a source test holds it):
  once a page shows an answer, asking for it again (when a recompute ends, at a window focus) never reloads the tab.
  When it fails, the page stays and says so (`RefreshProblem` in `src/pages/Problem.tsx`, with "Try again"; the records
  and the form chart show their `Problem` next to what they had). Only a page without an answer shows an error in its
  place. So an expired login is said on a page that is open and reloads at the next page. **While a form is
  open, no question reloads the tab** (`holdReloads` in `api/client.ts`), a first one neither.
  **A save never reloads the page** (any call that changes something): when it doesn't get through (a tunnel's error
  page, an expired login, no network) it fails with `ServerUnreachable`, and `SaveProblem` in `src/pages/Problem.tsx`
  says so, and that what is typed is still there. **"Not saved" is said for an expired login only**: it links to a new
  tab to log in; Save then works in the old one. Any other time the answer may have got lost after the server saved, so
  the words are "may not be saved": in a form Save can be pressed again (the same values once more), and a button on a
  list (accept, "Not now", remove, a workout's records) points to the list instead, which shows what is stored. What is
  typed is kept in the open page only, never in the address or the browser's storage.
- `src/boot.ts`: the first module `main.tsx` imports, so the reload guards are installed before the router reads
  the address and before any page file is asked for.
- `src/lazyPage.ts`: **the one way to load a page (or part of one) from a chunk of its own** (a vitest test holds
  every `lazy(` in `src/` to it). While the page reloads for a chunk an update removed, Vite's import resolves to
  nothing: the load then just waits for the reload, so no error screen flashes. A file that couldn't be had fails with `PageFileError`, so the error
  screen can tell it from a page that threw.
  **The other pages' files are loaded ahead** (B2; `loadQuietly`, `App.tsx`), one after the other, two seconds after the first page
  has its answers, so another page opens at once, also offline: not on a device that asks to save data, not on a slow line,
  not offline. The big parts, the map and the charts, aren't: they come with their pages. When such a file fails, nothing
  happens (the reload guard leaves it alone).
- `src/pages/RouteError.tsx`: our own screen for a page that throws (`Problem`) or whose file can't be loaded, never
  React Router's, with a plain "Reload the page" link and the plain link to `/status`. It stands **in the page's place, inside the
  frame, so the menu stays**. Offline it says so, and **the page comes by itself** once the browser is back online and the server
  answers: loaded afresh, once, by the reload guard (a browser never asks again for a module that failed). (Around the frame there is
  one more, for an error of the frame itself.)
- **"How this works"** (`HowItWorks` in `src/blocks/fold.tsx`): the one way a page explains itself (B10). At most one short
  line stands before a page's numbers; the rest is in this fold, shut at first, a browser's own `details`, so it works with the
  keyboard and the browser's search finds what is in it. **What he needs to read a number, and any word that a number is
  wrong, missing or still changing, never goes in there.**
- **Words** (B14, B15): one word for one thing, on every page. A new text uses these; `sourceRules.test.ts` refuses the old
  ones it can tell (the page Thresholds has its own list).

  | Say | Not | Note |
  |---|---|---|
  | Moving time | Time, time in motion | "Elapsed time" and "Timer time" are the file's own, in "As recorded" only. The charts' axis is "Time" |
  | Load 169 | 169 load, points | the word first; in a column under "Load", the number alone |
  | 3 months, Year, All | A year, Everything, All time | the ranges of a chart |
  | All-time | | the records of every year |
  | was 2nd | 2nd at the time | a record's place when he did it |
  | Climb | Ascent, Elevation | "Most climbing" is the record's name |
  | Entered by hand | Manual | a workout without a file |
  | worked out | computed, calculated | "being worked out" while the worker runs |

  Digits: one workout's distance has two ("8.12 km"), a total of several has one ("495.6 km"); a line in the calendar's
  cells has one, for its width. A form above 0 has its plus sign.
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
Every route at 1280×800 and 390×844: home (its numbers against the calendar, the Fitness page, the list and the
records page; also in the dark, with older maths, and without workouts), the workouts and the calendar (below), a workout's page (below),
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
- the problem's text on a page isn't red (7.0 fix round: Catalyst's `Text` made it grey; now in the step `offline`).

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

Step 7c's form chart (phase A), at both sizes (screenshots `fitness`, `fitness-run`, `fitness-tooltip`,
`fitness-day`, `fitness-pending`, `fitness-outdated`, and `fitness-empty` for the athlete without workouts). **The
made-up athlete has 200 days** (was 84): a form settles on its history's day 126, so on 84 days every day was
still building up and no usual level could be drawn (a run on 84 days failed at "the days still building up are
not said": the whole chart was). It fails when:

- the classic number isn't the default, a year isn't the default range, the classic number has a line in the
  usual level's colour, or the days still building up aren't said with the day they settle;
- the picker's sport isn't in the address, or the run's usual level isn't drawn: **read on the chart's canvas**
  (its pixels in the usual level's colour, amber-500, which no other line has: at least 40; measured 257 on the
  desktop and 439 on the phone, a year of the run; 0 for the classic number and for outdated rows), not from what
  the page gave the chart;
- the 3-month link doesn't keep the sport in the address or draw 91 days; the wheel over the chart doesn't
  narrow the zoom window (read from the chart before and after: a zoom that didn't happen fails, review of 7c,
  C7) or asks the server again;
- over "All" the form axis ECharts drew (read back at the plot's edges) leaves out a settled value of the
  run's form or its usual level (from the answer itself), runs down to the start-up's deepest value, or the page
  doesn't say the start-up is cut off (review of 7c, S3; screenshot `fitness-everything`); on the phone, turned,
  the chart keeps its height (C6);
- a click (desktop) or a tap (phone) on a day near the end doesn't explain it: the chart marks another day, its
  fitness or its fatigue names no workout or links anywhere but `/workouts/<id>`, its usual level isn't given;
  the "day before" button doesn't move the mark; a workout of the list doesn't lead to its page;
- with a fitness mark and its job waiting (`fitness-pending`) the page or the day's explanation doesn't say the
  numbers may change, or the page doesn't stop saying it once nothing waits; with rows of another engine version
  (`outdated`; `current` puts the version back) the page or the day's explanation doesn't say they come from
  older maths, or the page draws a usual level from them;
- any policy violation, also while the canvas tooltip shows, or any request but the app.

Step 7c's records page (phase B), at both sizes (screenshots `records`, `records-run-year`, `records-weeks`,
`records-pending`, `records-outdated`, and `records-empty` for the athlete without workouts). It fails when:

- all sports' streaks, records (the run's and the ride's) or the 12 months of totals aren't shown, or a new
  record links anywhere but `/workouts/<id>`;
- the picker's sport isn't in the address, another sport's records show with it, an effort lists anything but
  1, 1-2 or 1-2-3, or a record links anywhere but a workout; the year picker offers no year, or its year isn't in
  the address with the sport; while that year's answer is held back the heading names the new year over the
  all-time records still shown, or says nothing of loading (review of 7c, C6); the weeks' link doesn't keep the
  rest of the address or list 12 weeks; the page scrolls sideways;
- a record's link doesn't lead to its workout's page;
- with the records job waiting (`pending`) the page doesn't say they may change, or doesn't stop once nothing
  waits; with entries of other record settings (`records-outdated`; `records-current` puts them back) it doesn't
  say they come from older maths;
- any policy violation, or any request but the app.

The milestones on the records page, at both sizes (step `milestones`; screenshots `records-milestones`,
`records-milestones-open`, `records-milestones-dark`). It fails when a sport's last step, its link, "Next", the count of
earlier steps, the Eddington number or the best month and year aren't the server's; the earlier steps are open at first; the
picker's sport shows another sport's; a sport without workouts shows a section; a step's link doesn't lead to its workout;
or a made-up long history (long numbers, Everest, a ladder that ended, nothing yet this month, a sport of three
workouts) reads wrong or makes the page scroll sideways.

Step 7c's heatmap (phase C), at both sizes (screenshots `heatmap`, `heatmap-ride`, `heatmap-year`,
`heatmap-pending`, `heatmap-missing`, and `heatmap-empty` for the athlete without workouts). The fixture says what
must be drawn (`heatmap-facts`: ids, sports, counts and yes/no only: the reader's lines of each year, the trip's
workouts, whether the virtual ride has a stored line and the car drive a cut stretch, the newest workout's year);
each part takes its year from them (the default's, the car drive's, the run's), so a span across New Year moves
them apart without breaking the step. It fails when:

- the first view (the year of the last workout with a line, also when a later year has only an indoor workout) isn't drawn, the map wasn't given all of the year's lines, or what
  the map says is in view isn't exactly the year's workouts away from the trip (the trip's counted as away on the
  page, the view said to be where most of them are); the indoor virtual ride is drawn, or the car drive has more or fewer segments drawn than its training
  ones (its cut one drawn); the map's worker was not seen under the app policy;
- the address holds anything but the year and the sport, has a hash, or anything the browser keeps for the page
  (its stores, the history entry) holds a number like a position; on the desktop, a pan changes the address;
- in a window of 2000 x 1400 the map isn't over 900 pixels high, or its legend or anything else is under the window's edge
  (screenshot `heatmap-big-window`); in a low window (560) or on a phone it isn't as high as before, or the wheel or one
  finger over it doesn't scroll the page (`heatmapHeight`);
- the sport picker's sport isn't in the address or another sport's line is drawn; a line clicked (tapped)
  doesn't open a workout the map drew; with two workouts moved back a year (`heatmap-lastyear`, put back by
  `heatmap-restore`) the earlier year from its picker doesn't draw exactly them, or the last year still does;
- with a line pending (`unroute`) the page doesn't say so, draws it, isn't asked again (two polls within 80 s),
  polls more often than every 25 s (review of 7c, S4), reloads for a poll answered with an HTML 502, or doesn't
  draw the line by itself once it is made (`reroute`); with a line missing (`noroute`) the page doesn't say so,
  or asks the server again within 35 s;
- a call for the heatmap asks for more than a year (or no year: every year), or none asks for every year;
- "All years" from the picker isn't in the address as `year=all`, the map isn't given every year's lines, or the
  page doesn't say "N workouts in all years" (heatmap round 2);
- any policy violation, or any request but the app and the tile host.

The explored squares, at both sizes (step `explored`; screenshots `explored`, `explored-all-years`, `explored-ride`,
`explored-square`, `explored-keyboard`, `explored-pending`, `explored-workout`, and of a made-up long history
`explored-many-light`, `-dark`, `explored-many-square-light`, `-dark`, `explored-home-light`, `-dark`, `explored-notes`,
`explored-so-far-square`; of one sport's `explored-ride-square`). It
fails when the map or the line over it isn't the answer's; a square clicked (tapped) says something no square of the
answer has, or a bare place says anybody was there; a tap asks the server; the keyboard alone doesn't come to a square and
its links; a call asks for more than a year and a sport, or the address holds more than those and the view; squares
still to come (`explored-pending`) are said to be none, over the map or in a square tapped, or don't appear by themselves; or a workout's line, the squares'
milestone on Home, or a note is missing.

Heatmap round 2 adds, at both sizes (screenshots `heatmap-all-years`, `heatmap-detail`, `heatmap-detail-panned`,
`heatmap-detail-zoomed-out`, `heatmap-detail-street`): the **north arrow** on a workout's map and on the heatmap (`northArrow`: there,
pointing north; Shift and the left arrow key turn the map 15 degrees and the arrow with it; a click, a tap on the
phone, turns it back to north; read from the arrow's own turn); and the step `heatmap detail`, with the made-up
routes spread over three years (`heatmap-years`: every third outdoor workout a year back, every third two; put
back by `heatmap-years-restore`). It fails when:

- the made-up routes have no more detail points than light ones (nothing finer to show);
- every year's first view isn't below zoom 13 with no detailed lines; zoomed in near home with the "+" button to
  13 or more, no detailed line is drawn, the detailed lines hold no more points than the light ones they replaced,
  nothing was asked, or a call sent anything but the box, the year (null: every year) and the sport;
- panned with the arrow keys out of what the answer covers, the map isn't asked again and the new answer drawn,
  or the call held back on the way (3 s) isn't cancelled by the page when the map moves on (a cancelled detail call,
  `ERR_ABORTED` on that one path, is counted, never a failure);
- zoomed out below 13, a detailed line is still drawn, or no light one; zoomed in fast to street level (16 or more:
  Shift and "+" twice) and panned, no answer comes for the small box, or a line clicked (tapped) doesn't open a
  workout;
- at 13, after the pan, and at street level before and after its pan, a workout drawn in detail also has a light
  line there (its count in `data-drawn`, both kinds, differs from its count in `data-detail-drawn`);
- the address, the history state or the browser's storage holds a number like a position after zooming and
  panning, or any request to the app (tile requests are z/x/y by nature and go to the tile host only) has one in its
  address, or a detail call has a query string.

Heatmap round 3 adds to the step `heatmap`, at both sizes (screenshots `heatmap-near`, `heatmap-turned`, `heatmap-plain`): **the
colours are the counts** (`heatmapColours`). On some 20 pixels in the middle of lines, read from a screenshot and spread
over the colours there, the pointer is put, the map says how many workouts pass (`data-under`, worked out apart from the
picture), and the pixel must have that count's colour on the scale (`src/map/heatScale.ts`, the app's own file: Node reads
it as it is); near a crossing a pixel in eight may be wrong. It fails too when no place passed once or twice and none
passed often is among them, when those two look alike, or when the legend or the scale's end isn't the one for the
workouts drawn. Read in the first view (on the desktop after a pan), after the graphics context was lost and given back
(the page must say so meanwhile), zoomed in on the busiest place until the detailed lines are drawn, turned and tilted
there (the scale's end the same), and with one sport (`heatmapOneSport`, screenshot `heatmap-one-sport`): there the server's
answer is replaced by one that is the same every day, rides on streets that 1 to 45 of them pass, with runs on the same streets
that must not count; the made-up rides lie elsewhere each day, and on some days too few of their pixels could be read. On the desktop also with a graphics card that refuses the count's
picture: the plain lines, no legend, and a click opens a workout.

`--only STEP,STEP` runs only those steps of the walk (same setup, none of the runs after it): for working on a step.
Such a run exits with 3 and never says "passed".

The swim records fix, part 1, at both sizes (screenshots `records`, `records-swim`, `workout-lengths-swim`,
`workout-lengths-swim-rest-hover`, `workout-lengths-swim-distance`). The made-up athlete's pool swims have no
lengths, so the fixture's `lengths-swim` plants one pool swim that is worked out from its lengths, in the check's
own database only: 60 lengths of 25 m and six rests at the wall, nine days before today, stored and processed
through the real store path and jobs. It fails when:

- the swim's records don't explain the two clocks (`data-two-clocks`), or another sport's do; the planted swim's
  100 m, 400 m and 1500 m are not among the best with a link to it, or don't read "swim time X; race clock Y" with
  its known answers (`data-record-clocks="both"`); no pool swim without lengths is left with its one time;
- its page shows a map, has no distance of 1.50 km among its numbers, its moving time is not its swim time
  (20:28, the rests at the wall left out) or its pace not 1:22 /100 m (with the rests in it read 1:35), doesn't say
  "1.50 km, from lengths" in what the file said or cuts that cell off (its text wider than the cell: on the phone
  ", the lengths counted" was), "as recorded" doesn't give the file's own elapsed and timer time (the rests in),
  or its badges don't read both clocks (all of these are said at once);
- its charts have no pace, their buckets are a second wide (a longer swim is needed to see a bucket at a rest's
  edge), or the pace line isn't drawn (counted on the canvas by its colour, by time and by distance).

The pointer on a rest at the wall is in a screenshot, for the eye: the speed is 0 there, and the chart shows no
pace ("–"), not a number.

The swim records fix, part 2, at both sizes (screenshots `records-check`, `records-check-left-out`,
`records-check-next-holder`, `workout-records-fine`, `workout-records-left-out`). The fixture's `suspect-swim`
plants one pool swim of the old kind (no lengths: the watch's own distance), twelve days before today, that holds
the all-time 100 m by far; it also works out, in a transaction it rolls back, which workout holds the 100 m once
it is left out (the lengths swim of part 1, which must then not be listed), and checks two mixed pairs from the
stored entries (a lengths swim against a watch swim, compared like with like): the old-style swim's 100 m, far
ahead of the lengths swim's race clock; the lengths swim's 800 m, 12 % ahead of the setup's pool swim on its swim
time but behind it on its race clock. It fails when:

- the records page's check doesn't list it with both reasons in his words, its 100 m with the next best, and a
  link to it, or it doesn't hold the 100 m;
- its 100 m line doesn't say "far ahead" with the next best's two clocks; the lengths swim doesn't hold the 800 m,
  or is on the list; the watch swim 2nd there isn't listed for it ("800 m, 2nd");
- after "Leave out", the check doesn't say the records are being worked out, or still says so once they are;
- "Leave out" doesn't move it to the left-out list at once and say the records are pending; once the worker has
  run (`work`), the 100 m isn't the next holder's, or that one (the lengths swim) is listed;
- "Put back" doesn't make it the holder and list it again; "It's fine" doesn't take it off the list at once, or
  makes the records pending, or takes the 100 m away;
- on its page, "It's fine" doesn't show with "Take back", or taking it back doesn't; the switch "Leave out of
  records" is not off for it, doesn't say the workout is left out when on, or isn't off again after;
- back on the records page, it isn't listed again (taken back from "fine").

It ends as it began (nothing said, the records worked out), so the phone's walk does the same.

Home's cards (step `home cards`, at both sizes; screenshots `home-0-cards`, `home-1-card`, `home-4-cards`, each `-dark` and `-alone` too,
`home-not-now`, `home-shown`, `home-cards-dialog`, `home-suggestion-failed`, `home-hide`, `home-hidden`). The fixture's `home-cards`
sets the cards, `home-idle` makes a sport one he hasn't done for weeks. It fails when:

- without a card there isn't one suggestion, in the words of `homeCardsText.ts`;
- "Not now", "Hide it" or a suggestion that comes late moves any part of Home; the place changes its height, or loses the
  focus; "Not now" is asked again the next time; a card shown doesn't come into the suggestion's place;
- the last swim isn't the list's first, or the last weight isn't the page Weight's; a sport hasn't twelve bars;
- a switch pressed with the keyboard loses the focus, or the cards don't stand in the order they were switched on;
- a save that gets no proper answer isn't said, reloads the page or takes the suggestion away.

"Not training" (step `not training`, at both sizes; screenshots `not-training-*`), on the made-up boat trip that isn't
marked yet. It fails when: a refused save, or one without an answer, isn't said or leaves the switch on; pressed with the
keyboard, the page doesn't say that it counts for nothing, its load doesn't read "not counted", "Leave out of records"
stays, or the focus leaves the switch; it is still in a record once the worker has run; the calendar doesn't mark the
other trip or its week doesn't say that it leaves one out; Home and the list don't mark one of the latest, or this week
still counts it; taken back, its load isn't what it was.

The page fixes (S2 to S5, C1, C3, C4), at both sizes (steps `workouts years`, `empty fields`, `workout cadence`,
`workout without a distance`, `records left out`, `totals back`, `calendar choices`, `refresh that fails`; screenshots
`workouts-last-page`, `workouts-year`, `workout-edit-empty-fields`, `workout-trainer`, `records-left-out-run`,
`records-weeks-back`, `calendar-choices`, `refresh-failed-edit-form`, `refresh-failed-workout`,
`refresh-failed-workouts`). It fails when:

- the year picker doesn't offer the year two workouts were moved back to (`heatmap-lastyear`), the year lists anything
  but them, its links forget the year, "last" and "first" lead elsewhere, or a year without workouts isn't said;
- an empty name or rating doesn't say what it gives (a workout with a title and a rating from the list, one with
  neither, one from a file);
- the run's 84 a minute for one leg doesn't read 168 steps, or the ride on a trainer (0 m) offers a distance axis;
- a run left out isn't listed when running is chosen, or is with cycling;
- the weeks paged back leave a week out, show one twice, or don't end at the first workout's;
- the calendar's choices don't move the address, lose the focus, or don't open a month without workouts;
- a page whose data is asked for again when a recompute ends, all calls answered with an HTML 502, reloads, goes
  away or says nothing; or an open edit form loses its text; or "Try again" doesn't take the notice away.

Batch 5, the pages (steps `workouts search`, `way back`, `comes back`, `offline`, and more in `records check`, `calendar`,
`settings`, `home`; screenshots `workouts-search`, `offline`, `offline-numbers`). It fails when:

- the sport picker or the search lists another workout, forgets the address, asks the server at a key, or loses the focus;
  "KORUT" doesn't find "Éjjeli Körút"; or the page choice leads elsewhere;
- a workout's back link doesn't lead to the filters and the scroll he left, or to the records he came from, or says
  another page's name; or the tab has no title of its own;
- a name changed behind an open page (the fixture's `name`, as another device would) doesn't show when he comes back to the
  tab, or only with a page load, or the list jumps, or the open edit form loses its text; or a hidden tab asks for anything;
- offline, a page that isn't on the device doesn't say so, has no menu, or doesn't come by itself once the network is back; a
  page that is there doesn't say in red that its numbers can't be had; the other pages' files don't load ahead, or do
  when the browser says it saves data (**all other steps say so**, or a page load of the check would cut such a file short);
- the records page doesn't begin with the check's one line, shut, then the records, the streaks, the totals; or Home's note
  doesn't open it; "Leave out", the switch or the settings' Save loses the focus;
- the home zone answered with `busy` doesn't say to try again in a minute, or Records' totals say nothing when `GET me` fails
  (step `totals without a day`);
- a calendar line has no name, a mark no word under the grid, or two sports the same mark; "As recorded" is open at first.

The thresholds page and the saves (steps `thresholds`, `threshold answers`, `saves that fail`; screenshots `thresholds*`, `save-failed-*`).
The fixture takes the athlete's thresholds away first (`thresholds-bare`) and puts them back at the end. It fails when:

- the page can't be reached from the settings or the form chart, shows other suggestions than the server has, has
  anything to tick or an "accept all", an explanation that isn't folded shut at first, a suggestion that doesn't say from
  when it counts, or a max heart rate shown without its warning, or a suggestion without a workout (the
  resting heart rate: without its days);
- a resting heart rate is suggested while files are still to be read for it, or that isn't said; the suggestion doesn't
  name the guess, its days or how many loads change; or accepting it changes another load, or none
  (screenshots `thresholds-resting*`);
- accepting one stores more than that one, or "Not now" stores a value;
- what a press answers ("Accept", "Not now", in both lists; a value typed in, one removed; a press that doesn't get
  through) is out of view or without the keyboard focus, also when the list is empty after it; or "nothing new" doesn't
  say what waits further down (screenshots `thresholds-answer-*`, `thresholds-nothing-new`);
- a removal without an answer closes the dialog or says nothing (screenshot `thresholds-remove-failed`);
- an empty form, a pace such as `4.35`, a value out of range or a threshold heart rate over its max isn't refused at its
  place; a value for all past workouts, a slip for a day and its removal don't show; or a max that a threshold needs goes;
- the page doesn't say "updating" after a change, or no swim's load comes from its pace after a critical swim speed;
- **a save of any of the three forms** (a workout's edit, the home zone, the thresholds) that is answered with an HTML 502,
  with a 401 or not at all loads the page again, loses the text, says nothing, or leaves something in the address or the
  browser's storage; or Save doesn't work afterwards.

The Garmin sync (step `garmin sync`; screenshots `garmin-sync-*`; the worker's side is played by the fixture, nothing asks
Garmin). It fails when "Sync now" shows while it is off or can be pressed during a run or a wait; when the page doesn't see a
run begin and end by itself, or doesn't ask for the rest of its data then; when a refusal, a refused key's command, a sync that is
hours late or was cut off, or the workouts that didn't come are missing, or a title's markup isn't shown as text; or when a switch whose call fails moves.


The weight page and the Withings part of Settings (steps `weight`, `withings`; screenshots `weight*`, `withings-*`). They fail when:

- the last weight, the two changes, or the days and the pieces of the line on the chart are not the server's (`weight-facts`);
- a word or 5 kg is not refused at its place, a save that doesn't get through loses the text, or one typed in, corrected and removed
  isn't what the page then shows, or leaves something behind;
- "Connect Withings" goes anywhere but Withings' sign-in page (answered by the check: nothing reaches Withings); a forged way back
  isn't refused; its word stays in the address; or a word the page doesn't know is shown;
- a running fetch isn't noticed when it ends; trouble isn't said, or not when the last good fetch was; an answer that came twice says "Not
  connected" next to a connection that works; disconnecting doesn't ask about the weights, takes them when they are to be kept, or doesn't
  say that Withings wasn't told; Home doesn't name it when it fails;
- with sleep not allowed, Settings doesn't say so or offers no new sign-in; with nights that fail while the weights come, it doesn't say so or offers one;
- one weight or all of the scale's can't be opened (`scale-spoil`) and Weight, Settings or Home doesn't say so, or offers the wrong way out; or without an encryption
  key on the server something is offered that can't work.

The sleep page and its card (step `sleep`; screenshots `sleep*`, `home-sleep*`). "Waiting" depends on the clock, so the server's word about last night is replaced for it; the night itself is taken out and
put back by the fixture (`night-away`, `night-back`). It fails when:

- the last night, the bars of the chart, their loads, the months or the naps are not the server's (`sleep-facts`); the stages don't fill the bar; a number has no comparison;
- the range or the month doesn't go into the address, or anything is wider than the phone;
- with no night for today, with Withings not connected or without the permission, or with nothing come for a day, the page doesn't say that;
- the open page (Sleep, and Home) asks for last night more than once, says something or reloads when that call fails, doesn't ask again when he comes back, or doesn't show the night by itself once it is there;
- a night that can't be opened isn't said, or all of them gone reads as "no nights" (the machine's nights still show); the first nights are compared with a usual that isn't there;
- its card isn't suggested, or doesn't come when he says so;
- the line on what was unusual (`night-as`, `nights-few`; screenshots `sleep-line-*`, `home-line-*`) isn't the server's, differs between Sleep and Home or from the differences beside the numbers, or stands on a night's own view: for a
  night 80 minutes shorter with 6 beats more after hard days, for one right in the middle, and for one with too few nights before it; or Home's card, while last night isn't here, doesn't say
  which night it shows above the line.

The page "Health" (step `health`; screenshots `health*`). Everything is typed in through the forms. It fails when:

- the points of a part, the total or the number of parts are not the reader's (`health-facts`), or a total shows with seven parts;
- a word, 300 cm or a lower number over the upper one isn't refused at its field, or a save that doesn't get through loses the text;
- a question without an answer isn't named, the last answers aren't in the form, or the last reading is;
- a value that is removed still counts; values a year old don't ask for a new one (`health-old`), or one of two years counts;
- values that can't be opened (`health-spoil`) aren't said row by row, or without a key on the server something can be typed in.

A night's own view, and the machine's part of the page (step `night`; screenshots `night*`, `sleep-list`, `sleep-machine*`). The days are the reader's (`night-facts`); the fixture marks a night as not whole
(`night-whole`) and gives all nights of the mat or of the machine to another athlete and back (`mat-aside`, `machine-aside`, `nights-back`). It fails when:

- the machine's chart or its lines in the list are not the server's nights; a press on a night doesn't open it at its top; Back doesn't leave the list where it was, or the tab keeps the night's title;
- the line has another number of bars than times the mask was on, or of rows than kinds of events; a bar is under 2 pixels or beside its line; two hours stand over each other or leave the window;
- the mat's night alone draws a line, the machine's alone has a time in bed; a night that isn't whole shows events an hour of ours; two recordings at once, missing ones, or a nap in the mask with none at night are not said (`night-rare`, `night-nap-only`: the answer is changed on its way); a day with nothing, or an address that is no day, doesn't say so;
- with the machine alone a mat is named, or with the mat alone a machine is.

The page "Progress" and Home's lines (step `progress`; screenshots `progress*`, `home-progress`): an athlete of its own with three made-up years
(`made_up_athlete --progress-years 3`, about 50 s) on a server of its own. It fails when:

- Home's line isn't the swims' word alone, or stays while files are still to be read;
- a sport's sentence, notes or comparisons aren't the server's, a "can't say" has no reason beside it, or the hikes are compared;
- the level or its range isn't drawn (their pixels on the canvas), or the break without swims is no gap;
- the swims' true change (12 %) isn't about what is said; a reason has no link to a workout, or it doesn't open;
- a change isn't told in words, a "can't tell" shows more than its range, or the same reason stands there twice;
- swims in a new pool are called "too few swims" without naming the pool, or the last one there is called "your last swim" when he swam elsewhere since;
- older answers aren't said to be older with the right reason (a change, a new week, failing for more than a day), Status doesn't say the last one, or
  any answer shows while files are unread.

`TRAILDEN_PYTHON`, when set, is the Python the check starts every process with (default the repo's `.venv`):
on a box whose own Python is slowed by something outside it, a copy of the same Python over the same packages.

A second Django server on the same database signs in an athlete without workouts (another made-up email) for the
empty states (the list, the calendar, the form chart, the records). A page is loaded only once the current page's calls are done (`go`): a load cancels the calls
under way, which the check would count as failed requests (Playwright's `networkidle` is reached once per
document, and the pages poll). A workout page is left only once its map is drawn (`workoutSettled`): a load
while a map is still starting cancels its style's fetches, which MapLibre logs as console errors (seen once in
the fix round after the review of 7c, right after the fitness step opened a workout: the check's own doing). Planted to check the check: a name rendered as HTML and cells that show eight
workouts made it fail (15 failures: the markup shown as markup, the policy refusing its handler, `GET /x`, cells
of 174 and 112 px).

It also checks (review of 7.0):

- **the exact app policy** on the shell's answer and on the map worker's (`.mjs`) answer, read once from
  `headers.py` by Python itself; it fails when it saw neither (the worker starts on the workout pages' maps);
- **a page file an update removed**: on the home page, the workout page's chunk answers 404 and the app's own
  navigation goes to a run with a route. Gone once: the page must reload exactly once and then show the workout
  with its map drawn, with no error screen in between. Gone for good: one reload, then the reload guard holds
  back a second one and our error screen shows beside the menu (both links checked), never React Router's.
