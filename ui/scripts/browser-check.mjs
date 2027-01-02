// The browser check (step 7.0, review S10): the built bundle, served by Django with its real headers, in the
// box's headless Chromium, at a desktop and a phone size. It fails on any content-policy violation, any console
// error, any failed request to the app, and any request to a host other than the app and the tile host. It
// also holds the shell and the map's worker to the exact app policy of headers.py (review of 7.0, S6), and
// takes a page file away: gone once, the page reloads exactly once and shows the page (S7); gone for good, the
// page reloads once and then shows our own error screen, never React Router's (S3).
//
// Step 7a's pages: the workout list (paging with absolute links, a pending row with no numbers, a row's link to
// the workout's placeholder), the calendar (today, month navigation in the address, a day with six workouts
// whose cell must hold, the phone's small form), the freshness notice ("updating" that clears and refreshes
// the page, "stuck" with the status link), and the first strings a user typed that reach a page: a name with
// markup must show as text (no element, no request, no handler run), a very long name must break no row or
// cell. The extras come from scripts/browser_fixture.py; a second server signs in an athlete without workouts
// for the empty states.
//
// The Garmin sync's part of the settings (session 1.6): its states, played by the fixture; no call leaves the box.
//
// Step 7b's workout page: a run with its route, the run with a car drive (its dimmed stretch drawn, read from
// what the map rendered), the virtual ride (indoors, with a route), a pool swim and a strength session (no
// map at all), a pending workout (no numbers), a name with markup, an address with no workout, and a route that
// is pending (a recompute waiting) and appears by itself when the worker has made it.
//
// Importer part 2: two workouts entered by hand (no file) on the crowded day, marked so in the list, in the
// calendar's day list (and a hollow mark in its cells) and on their page, which has their numbers, "as entered",
// no map, no charts and no records, and asks for no chart. The map's worker runs
// under the exact app policy there, and the page file taken away is the workout page's (the probe of 7.0 is
// gone: the real page carries the map now).
//
// Step 7c's form chart (phase A): the classic number with no usual line, a sport's usual level drawn (counted on
// the chart's canvas by its colour), the range in the address, the days still building up said, a click (on the
// phone a tap) on a day explaining it with links to its workouts, a zoom that asks the server for nothing, and
// the page saying when the numbers may change (pending) or come from older maths (outdated: no usual level).
// The made-up athlete has 200 days (a form settles on its history's day 126: 84 days, step 7b's span, had none).
//
// Step 7c's records page (phase B): all sports' records, one sport from the picker and a year (both in the
// address), the totals by weeks, each effort's best three with links (one followed to its workout), what is new,
// and the page saying when the records may change (pending) or come from older maths (outdated).
//
// The milestones on that page: every sport's last step, its workout and the next step as the server has them, the
// earlier ones folded shut, the sport picker's choice, and a made-up long history: numbers of every length on a phone,
// a step with a name, a sport with three workouts as one line.
//
// Step 7c's heatmap (phase C): the last workout's year drawn where most lines are (the trip abroad counted as
// away), what the map says is in view read back by id: never the indoor virtual ride, of the car drive only its training
// segments; a sport and a year from the pickers (two workouts moved back a year for it) changing what is drawn; a
// line clicked (tapped) opening its workout; pending (asked again as a poll that a failed answer reloads nothing
// for, drawn by itself once made) and missing (not asked again) said; the address holding the year and the sport
// at most, nothing kept in the browser, and every call for the heatmap asking for a year and nothing else.
//
// The fix round after the review of 7c: the zoom's window read before and after (a zoom that didn't happen fails),
// the form axis over "All" read back from what ECharts drew and held to the answer (every settled value in
// it, the start-up's depth not, and said), the phone turned (the chart's heights follow), the day's explanation
// saying pending and outdated itself, the records' heading while a year's answer is held back (it names the answer
// shown), the heatmap's first view said to be where most lines are, and its poll every half minute (two polls at
// least 25 s apart; a missing line not asked for again in 35 s).
//
// The swim records fix, part 1: one more pool swim, worked out from its lengths (planted by the fixture in this
// check's own database; the made-up athlete's pool swims have none). The swim's records explain the two clocks and
// its entries read "swim time X; race clock Y" (its known answers), with a link to it; a pool swim without lengths
// keeps its one time. Its page has a distance, a moving time and a pace with the rests at the wall left out (swim
// time), "from lengths" (not cut off) next to the file's own elapsed and timer time, badges with both clocks and a
// pace chart whose line is counted on the canvas, in buckets wider than a second; the pointer on a rest at the wall
// and distance on the x axis are in the screenshots.
//
// The swim records fix, part 2: one more pool swim, of the old kind (no lengths: the watch's own distance), that
// holds the all-time 100 m by far (planted by the fixture). The records page's "Check these records" lists it with
// both reasons; "Leave out" moves it to the left-out list at once and, once the worker has worked the records out
// again, the next holder holds the 100 m: the lengths swim, which is not listed (compared like with like, on its
// race clock, it is not far ahead of the watch's swims); "Put back" brings it back as the holder; "It's fine" takes
// it off the list while it stays the record. On its page "It's fine" shows with "Take back" (it returns to the list),
// and the switch "Leave out of records" says the workout is left out. Two mixed pairs (a lengths swim against a watch
// swim) are read on the list: the old-style swim's 100 m, still far ahead of the lengths swim's race clock (both its
// clocks shown as the next best), and the lengths swim's 800 m, ahead of a watch swim on its swim time but not on its
// race clock: not listed; that watch swim, 2nd there, is listed for its place ("800 m, 2nd"). While the records are
// worked out after "Leave out", the check says so.
//
// Heatmap round 2: the north arrow on both maps (there, pointing north, turned with the map, a click turning the map
// back to north); "All years" from the year picker (every year's lines, `year=all` in the address, the call asking
// for no year); and the detailed lines: with the made-up routes spread over three years, zoomed in near home the map
// asks for its view's box (a POST, the box in the body) and draws the detailed lines in place of the light ones;
// panned out of the answer it asks again (a call held back on the way is cancelled by the page); zoomed out, the light
// lines only; at street level (16 or more) and panned, no light line drawn under a detailed one; a click on a detailed
// line opens its workout; no position in the address, the browser or any request's URL.
//
// Heatmap round 3: the colours are the counts: pixels in the middle of lines, read from a screenshot, have the colour of
// how many workouts pass there on the scale the legend shows; a place passed once and one passed often look very different.
// In the first view, after a pan, zoomed in, turned and tilted, with one sport (an answer that is the same every day), and
// after the graphics context was lost and given back; and the plain lines when the graphics card can't count. The map
// takes the height of a big window, with its legend in view; over it a low window's and a phone's page still scrolls.
//
// The explored squares (the heatmap's "Explored"): the switch in the address, beside the year and the sport; the line over the
// map as the answer has it; a violet place clicked (tapped) says who was there first and last, as the answer has it, and a
// bare one that nobody was; the same with the keyboard alone; one sport and every year; squares still being worked out
// said, and coming by themselves; a year without any; a workout's own line with its link; a long made-up history for the
// words and the pictures, light and dark, with more squares than one map shows; the milestone on Records and Home. Every call for them
// asks for a year and a sport and nothing else, and no call is made for a tap or for the lines that aren't shown.
//
// Page fixes (after his look at the pages): what an empty name and rating give in the edit form, a run's cadence in
// steps, no distance axis on a ride of 0 m; the list by year with its first and last page, the calendar's month and
// year choices, the totals paged back to the first workout's week; a left-out run listed when its sport is chosen; and
// each page kept as it is, with the open edit form and its text, when the refresh after a recompute fails.
//
// The thresholds page: with nothing set, its suggestions with their reasons, links and warnings (a first max heart rate
// always says that it may be too low), the explanations folded shut, nothing to tick and no "accept all"; one accepted (that one only), one put off;
// values typed in (a pace as 4:35, all past workouts, a day), refused at their field, a threshold heart rate over its
// max said while it is typed; the load worked out again and the pages asked again, the swims' too once a threshold
// swim pace is set; a slip removed; a max that a threshold needs not removed. And **every form's save that doesn't get
// through** (a tunnel's error page, an expired login, no answer): the page is not loaded again, says that nothing was
// saved, keeps what is typed, and saves it when Save is pressed again.
//
// Home (the first dashboard): this week's numbers are the calendar's week, today's fitness, fatigue and form are the
// Fitness page's day panel, to the shown digit; the latest workouts are the list's first five; records to check and
// open suggestions are counted as their pages count them, linked, and the page stays when the suggestions can't be had;
// the small line is plain SVG (no chart library is loaded for Home), says the day under the pointer and leads to the
// Fitness page; four weeks of days with today marked; pending and older maths said; no workout yet; also in the dark.
// Home's cards: with none, one and four, light and dark; the one suggestion shown, put off and hidden through its buttons
// with nothing else on the page moving and the focus kept, one that comes late waiting for the next time, a save that
// doesn't get through said; the switches with the keyboard; the last workout and the last weight as their pages have them.
// Batch 5, the pages: an open page that sees what changed behind its back (a name typed elsewhere: the list when he comes back
// to the tab, and behind an open edit form that keeps its text), with nothing asked while it is hidden; back from a workout to the
// filters, the scroll or the records he came from; the list by sport, by name and at any page; a device without a network
// (the menu stays, the page comes by itself) and the other pages' files loaded ahead; the records page with its check as one
// line; the calendar's names and marks; the focus kept by a switch and a Save.
// "Not training": a boat trip marked with the keyboard: its load reads "not counted", it is in no record, "Leave out of
// records" goes with it, the focus stays; its badge on the list, the calendar and Home, whose week leaves it out and
// says so; a refused save and one without an answer said; taken back, its load is what it was.
// The weight page (session 1.9): the last weight, the changes and the chart (dots and pieces of the line) as the reader
// has them; three months and all from the address; one typed in (a word and 5 kg refused, no save lost), corrected and
// removed; and the empty page. The Withings part of Settings in each state: connecting goes to Withings' sign-in page
// (answered here) and back through the server's own address, a forged answer said and taken out of the address, a word
// it doesn't know not said, one that came twice changing nothing; "Fetch now" asked again until it ends; disconnecting asks
// about the weights and says whether Withings knows; and Home's note when it doesn't work.
// The sleep page (session 2.8): the last night, its stages, the chart and the months as the reader has them; each state without
// last night; the open page (and Home) asking for it once, quiet when that call fails, and the night coming in by itself; a
// night that can't be opened, and all of them; the first nights; its card and the suggestion of it.
// The page "Health": its two numbers and its eight parts, each with its points, as the reader has them; every value typed in
// through its form (refused at its field, and kept when a save doesn't get through), no total until the eighth part is there; an
// unanswered question named; one removed; values a year old; values that can't be read any more, and a server without a key.
// A night's own view: from the list and back to where it was; the mat's night and the machine's on one line, each time the
// mask was on a bar, an event wide enough to see, no two hours over each other; the mat alone, the machine alone, a night
// that isn't whole, a day with neither and an address that is no day; and the page of someone who has only one of them.
//
//   npm run check:browser -- [--screens DIR] [--days N] [--keep] [--real-tiles] [--only STEP,STEP]
//
// TRAILDEN_PYTHON, when set, is the Python every process it starts runs with (default: the repo's .venv); it must
// have the repo's packages.
//
// --real-tiles lets the tile host's requests go out to the real network (still listed at the end): the one
// run that confirms which hosts and paths the map really asks for.
//
// --only runs the named steps of the walk only (their names as `step` gives them, e.g. "heatmap"), with the same
// setup, and none of the runs after the walk: for working on a step. A run with it never says "passed".
//
// It starts everything itself and stops it again, also on failure: a throwaway PostgreSQL (as the web tests
// do), the development settings with the dev login, the made-up athlete (its last day is today in Budapest,
// review S8), Django's development server on a free port. The tile host is never reached: its requests are
// answered here (empty tiles, a 1x1 image, a TileJSON) and listed at the end. Nothing goes to the network.
// Never the real systemctl: every Python process it starts points trailden_web.status.SYSTEMCTL nowhere.
// A run that was killed (SIGKILL) can't clean up: the next run says so at its start (a "tdcheck" folder).
import { spawn, spawnSync } from 'node:child_process'
import { mkdir, mkdtemp, readdir, readFile, rm, writeFile } from 'node:fs/promises'
import { createServer } from 'node:net'
import { homedir, tmpdir } from 'node:os'
import { join } from 'node:path'
import { inflateSync } from 'node:zlib'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'
import { colourOf, legendOf, topOf } from '../src/map/heatScale.ts' // no imports of its own: Node reads it as it is

const REPO = fileURLToPath(new URL('../../', import.meta.url))
const PYTHON = process.env.TRAILDEN_PYTHON || join(REPO, '.venv/bin/python')
const PG_BIN = '/usr/lib/postgresql/16/bin'
const BROWSER = join(homedir(), '.cache/ms-playwright/chromium_headless_shell-1194/chrome-linux/headless_shell')
const TILE_HOST = 'tiles.openfreemap.org'
const ATHLETE = 'made-up-athlete@example.invalid'
const EMPTY_ATHLETE = 'no-workouts@example.invalid' // signed in by a second server: the empty states
const YEARS_ATHLETE = 'made-up-years@example.invalid' // three years for the page "Progress", on a server of its own
const PROGRESS_YEARS = 3 // madeup.plan_years: its one true change, its break
const FIXTURE = join(REPO, 'ui/scripts/browser_fixture.py')
const PAGE_SIZE = 25 // src/api/workouts.ts
const SIZES = {
  desktop: { viewport: { width: 1280, height: 800 } },
  phone: { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true },
}
// A 1x1 transparent PNG (the stand-in for raster tiles and the sprite sheet).
const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==', 'base64')
// The committed build's manifest: which file the workout page is (the lazy page file the check takes away).
const MANIFEST = join(REPO, 'web/src/trailden_web/frontend/.vite/manifest.json')
const LAZY_SOURCE = 'src/pages/Workout.tsx'
const WORK_PREFIX = 'tdcheck'

function option(name, fallback) {
  const at = process.argv.indexOf(`--${name}`)
  return at > 0 ? process.argv[at + 1] : fallback
}

const KEEP = process.argv.includes('--keep')
const REAL_TILES = process.argv.includes('--real-tiles')
const DAYS = Number(option('days', '200'))
const ONLY = option('only', null)?.split(',') ?? null

// --- what the check found -------------------------------------------------------------------------------------

const failures = []
const notes = []
const warnings = new Set() // console warnings: listed, not failures
const tileRequests = new Map() // path -> count
const appRequests = new Map() // "METHOD path" -> count
let expected = [] // [{ status, path }]: answers the current step asks for on purpose (the 422 of a wrong zone)
let expectedConsole = [] // [RegExp]: console errors the current step causes on purpose (a page file kept away)
let expectedAborts = new Set() // paths whose request a reload the step causes may cancel (a missing page's imports)
// Heatmap round 2: the call for the detailed lines of a view, which the page itself cancels when the map has moved on
// (a stale request): an abort of it is the page's doing, counted, never a failure.
const DETAIL_CALL = '/api/v1/heatmap/detail'
const cancelledDetail = new Map() // where -> how many
let appPolicy = null // headers.APP_POLICY, read once from the Python code (S6)
const policyChecks = [] // header checks under way (the response handlers are not async)
const policySeen = new Map() // "<where>: <what>" -> how many answers' policy was checked
const expectedErrors = new Set() // console errors a step caused on purpose (expectedConsole)
let fixtureEnv = null // the environment of the Python processes (the fixture's)
let extras = null // what scripts/browser_fixture.py made (setup)

function fail(where, what) {
  failures.push(`${where}: ${what}`)
}

// --- processes ----------------------------------------------------------------------------------------------

function run(command, args, options = {}) {
  const reply = spawnSync(command, args, { encoding: 'utf8', ...options })
  if (reply.status !== 0) {
    throw new Error(`${command} ${args.join(' ')} failed:\n${(reply.stdout ?? '').slice(-1500)}\n${(reply.stderr ?? '').slice(-1500)}`)
  }
  return reply.stdout
}

/** Python with the web app loaded, the real systemctl out of reach, then Django's command line. */
function django(args) {
  return [
    '-c',
    'import django; django.setup(); import trailden_web.status as status; '
      + "status.SYSTEMCTL = '/nonexistent/systemctl'; "
      + 'from django.core.management import execute_from_command_line; '
      + `execute_from_command_line(['trailden-web', *${JSON.stringify(args)}])`,
  ]
}

/** A Python script with the web app loaded, the real systemctl out of reach (the same as django()). */
function djangoScript(path, args) {
  return [
    '-c',
    'import django; django.setup(); import trailden_web.status as status; '
      + "status.SYSTEMCTL = '/nonexistent/systemctl'; "
      + 'import runpy, sys; '
      + `sys.argv = ${JSON.stringify([path, ...args])}; runpy.run_path(sys.argv[0], run_name='__main__')`,
  ]
}

/** The made-up athlete's extras and states (scripts/browser_fixture.py): setup, pending, stalled, clear,
 * unroute, reroute. */
function fixture(mode, ...args) {
  return run(PYTHON, djangoScript(FIXTURE, [mode, ATHLETE, ...args.map(String)]), { env: fixtureEnv, cwd: REPO })
}

/** The app policy, as the server sends it: read from headers.py by Python itself (it is an f-string there). */
function readAppPolicy(env) {
  const policy = run(PYTHON, ['-c', 'from trailden_web.headers import APP_POLICY; print(APP_POLICY)'], { env, cwd: REPO }).trim()
  if (!policy.startsWith("default-src 'none';") || !policy.includes('script-src')) {
    throw new Error(`headers.APP_POLICY doesn't look like the app policy: ${policy.slice(0, 200)}`)
  }
  return policy
}

/** The workout page's file in the committed build (the manifest names it), and the files it imports: Vite
 * fetches those beside it, so the reload that a missing page file starts cancels them (not a failure). */
async function lazyChunk() {
  const manifest = JSON.parse(await readFile(MANIFEST, 'utf8'))
  const entry = Object.values(manifest).find((chunk) => chunk.src === LAZY_SOURCE && chunk.isDynamicEntry)
  if (!entry) throw new Error(`the build's manifest has no lazy chunk for ${LAZY_SOURCE}`)
  const keys = new Set() // what it imports, and what those import in turn: the reload may cancel any of them
  const follow = (from) => {
    for (const key of from.imports ?? []) {
      if (!keys.has(key)) {
        keys.add(key)
        follow(manifest[key])
      }
    }
  }
  follow(entry)
  return { file: `/${entry.file}`, imports: [...keys].map((key) => `/${manifest[key].file}`) }
}

/** A run killed with SIGKILL leaves its folder (and its PostgreSQL may still run): say so, never touch it. */
async function oldRuns(parent) {
  const found = (await readdir(parent).catch(() => [])).filter((name) => name.startsWith(WORK_PREFIX))
  for (const name of found) {
    const folder = join(parent, name)
    const text = `an earlier run left ${folder} (killed before it could clean up?): if its PostgreSQL still runs, `
      + `stop it with "${join(PG_BIN, 'pg_ctl')} -D ${join(folder, 'db')} -m immediate stop", then delete the folder`
    console.log(`warning: ${text}`)
    notes.push(text)
  }
}

async function freePort() {
  return new Promise((resolve, reject) => {
    const server = createServer()
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address()
      server.close(() => resolve(port))
    })
  })
}

function todayInBudapest() {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Budapest' }).format(new Date())
}

function daysBefore(day, n) {
  return new Date(Date.parse(`${day}T00:00:00Z`) - n * 86_400_000).toISOString().slice(0, 10)
}

function daysAfter(day, n) {
  return daysBefore(day, -n)
}

async function waitForServer(base, server) {
  for (let i = 0; i < 300; i += 1) {
    if (server.exitCode !== null) throw new Error('the Django server stopped')
    try {
      const answer = await fetch(`${base}/healthz`)
      if (answer.status === 200) return
    } catch {
      // not listening yet
    }
    await new Promise((resolve) => setTimeout(resolve, 200))
  }
  throw new Error('the Django server did not answer /healthz')
}

// --- the tile host, answered here -----------------------------------------------------------------------------

function tileAnswer(url) {
  const path = url.pathname
  const kind = path.replace(/\/\d+\/\d+\/\d+\.(pbf|png)$/, '/{z}/{x}/{y}.$1')
    .replace(/^\/fonts\/[^/]+\/[^/]+\.pbf$/, '/fonts/{fontstack}/{range}.pbf')
  tileRequests.set(kind, (tileRequests.get(kind) ?? 0) + 1)
  const cors = { 'Access-Control-Allow-Origin': '*' }
  if (path === '/planet') {
    return {
      status: 200, headers: cors, contentType: 'application/json',
      body: JSON.stringify({ tilejson: '3.0.0', tiles: [`https://${TILE_HOST}/planet/stub/{z}/{x}/{y}.pbf`], minzoom: 0, maxzoom: 14 }),
    }
  }
  if (path.endsWith('.pbf')) return { status: 200, headers: cors, contentType: 'application/x-protobuf', body: Buffer.alloc(0) }
  if (path.endsWith('.png')) return { status: 200, headers: cors, contentType: 'image/png', body: PNG }
  if (path.endsWith('.json')) return { status: 200, headers: cors, contentType: 'application/json', body: '{}' }
  return { status: 404, headers: cors, contentType: 'text/plain', body: 'not stubbed' }
}

/** The stub, or with --real-tiles the real host (the request is listed either way). */
function tileRoute(route, url) {
  const answer = tileAnswer(url)
  return REAL_TILES ? route.continue() : route.fulfill(answer)
}

// --- one page -------------------------------------------------------------------------------------------------

const CSP_LISTENER = () => {
  const store = (globalThis.__cspViolations = globalThis.__cspViolations ?? [])
  globalThis.addEventListener('securitypolicyviolation', (event) => {
    store.push(`${event.effectiveDirective} blocked ${event.blockedURI || '(inline)'} in ${event.sourceFile || '?'}:${event.lineNumber}`)
  })
}

/** S6: the shell and the map's worker run under the policy of their own answer: it must be the app policy,
 * exactly (not missing, not looser, not the strict default that would refuse the tiles). */
async function checkPolicy(response, where, what) {
  let headers
  try {
    headers = await response.allHeaders()
  } catch (error) {
    fail(where, `the headers of ${what} could not be read: ${error.message.split('\n')[0]}`)
    return
  }
  const key = `${where}: ${what}`
  policySeen.set(key, (policySeen.get(key) ?? 0) + 1)
  const found = headers['content-security-policy']
  if (found !== appPolicy) fail(where, `${what} (${new URL(response.url()).pathname}) has the policy ${JSON.stringify(found)}, not the app policy`)
}

/** An answer to a request, or nothing when Playwright took the request back meanwhile: a step's page.unroute()
 * passes the requests on their way through that page on by itself, to the handler below once more. Any other
 * error stays one. */
async function unlessPassedOn(answer) {
  try {
    await answer
  } catch (error) {
    if (!String(error?.message).includes('Route is already handled!')) throw error
  }
}

/** `ahead`: the other pages' files are loaded ahead, as for him (the step "offline"). Else the browser says that it saves
 * data, so they aren't: a page load of the check would cut them short, which counts as a failed request. */
async function watch(context, base, where, { ahead = false } = {}) {
  const origin = new URL(base).origin
  await context.addInitScript(CSP_LISTENER)
  if (!ahead) {
    await context.addInitScript(() => Object.defineProperty(navigator, 'connection', { configurable: true, value: { saveData: true } }))
  }
  await context.route('**/*', async (route) => {
    const url = new URL(route.request().url())
    if (url.origin === origin) return unlessPassedOn(route.continue())
    if (url.hostname === TILE_HOST && url.protocol === 'https:') return unlessPassedOn(tileRoute(route, url))
    fail(where, `a request to another host: ${url.origin}`)
    return unlessPassedOn(route.abort('blockedbyclient'))
  })
  context.on('request', (request) => {
    const url = new URL(request.url())
    if (url.origin === origin) {
      const key = `${request.method()} ${url.pathname}`
      appRequests.set(key, (appRequests.get(key) ?? 0) + 1)
    }
  })
  context.on('response', (response) => {
    const url = new URL(response.url())
    if (url.origin !== origin) return
    if (response.status() === 204) noContent.add(response.request())
    if (response.status() < 400) {
      if (response.status() >= 300) return // a redirect shows nothing (the way back from Withings)
      if (response.request().resourceType() === 'document') policyChecks.push(checkPolicy(response, where, 'the shell'))
      else if (url.pathname.endsWith('.mjs')) policyChecks.push(checkPolicy(response, where, 'the map worker'))
      return
    }
    const ok = expected.some((e) => e.status === response.status() && e.path === url.pathname)
    if (!ok) fail(where, `${response.status()} from the app: ${response.request().method()} ${url.pathname}`)
  })
  context.on('requestfailed', (request) => {
    const url = new URL(request.url())
    if (url.origin !== origin) return
    // Refused by the check on purpose (saveThatFails), or a 204: no body to read, which Chromium reports as aborted.
    if (refusedByCheck.has(request) || noContent.has(request)) return
    // A module script answered with the 404 a step asks for is also reported as aborted by Chromium.
    if (expected.some((e) => e.status === 404 && e.path === url.pathname)) return
    if (expectedAborts.has(url.pathname) && request.failure()?.errorText === 'net::ERR_ABORTED') {
      notes.push(`${where}: a page file's import cancelled by the reload it caused: ${url.pathname}`)
      return
    }
    if (cancelledByCheck.has(request) && request.failure()?.errorText === 'net::ERR_ABORTED') {
      notes.push(`${where}: a call cancelled by the check's own page load: ${url.pathname}`)
      return
    }
    if (url.pathname === DETAIL_CALL && request.failure()?.errorText === 'net::ERR_ABORTED') {
      cancelledDetail.set(where, (cancelledDetail.get(where) ?? 0) + 1)
      return
    }
    fail(where, `a request to the app failed: ${url.pathname} (${request.failure()?.errorText})`)
  })
  context.on('console', (message) => {
    if (message.type() === 'warning') {
      warnings.add(`${where}: ${message.text().slice(0, 300)}`)
      return
    }
    if (message.type() !== 'error') return
    const at = message.location()?.url ?? ''
    const text = `${message.text()}${at ? ` (${at})` : ''}`
    // Chromium logs every 4xx answer of a fetch as a console error: the 422 a step asks for is not a failure.
    if (expected.some((e) => text.includes(`status of ${e.status}`))) return
    if (expectedConsole.some((pattern) => pattern.test(text))) {
      expectedErrors.add(`${where}: ${text.slice(0, 160)}`) // listed at the end: what was let through
      return
    }
    fail(where, `console error${currentStep ? ` (in the step "${currentStep}")` : ''}: ${text.slice(0, 300)}`)
  })
  context.on('weberror', (error) => fail(where, `uncaught: ${error.error().message.slice(0, 300)}`))
}

async function violations(page) {
  const own = () => page.evaluate(() => globalThis.__cspViolations ?? [])
  const found = [...(await own().catch(async (error) => {
    // On a slow machine a step's last page may still be coming: that one is asked, once.
    if (!String(error).includes('Execution context was destroyed')) throw error
    await page.waitForLoadState('load')
    return own()
  }))]
  for (const worker of page.workers()) {
    try {
      found.push(...(await worker.evaluate(() => globalThis.__cspViolations ?? [])).map((v) => `worker: ${v}`))
    } catch {
      // a worker that has gone
    }
  }
  return found
}

async function workersListen(page) {
  page.on('worker', (worker) => {
    worker.evaluate(CSP_LISTENER).catch(() => undefined)
  })
}

async function shot(page, screens, size, name) {
  if (!screens) return
  // From the top: a page scrolled down draws the fixed sidebar in the middle of a full-page screenshot.
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.screenshot({ path: join(screens, `${size}-${name}.png`), fullPage: true })
}

/** What the window shows, where it is scrolled to: an open dialog on a phone, or a part of a page too long for one
 * full-page picture. */
async function shotHere(page, screens, size, name) {
  if (!screens) return
  await page.waitForTimeout(400) // a dialog's way in
  await page.screenshot({ path: join(screens, `${size}-${name}.png`) })
}

// The calls (fetch) of each page under way, from its first request on (tracked() right after newPage). Playwright's
// "networkidle" can't say this: it is reached once per document, and the pages poll (the freshness notice).
const underWay = new WeakMap()
// Calls cancelled by a page load the check itself started (go): not failures of the app.
const cancelledByCheck = new WeakSet()
// Calls the check let fail with no answer (saveThatFails), and answers without a body.
const refusedByCheck = new WeakSet()
const noContent = new WeakSet()
// The step that runs now (`step`): a console error names it.
let currentStep = ''

function tracked(page) {
  let calls = underWay.get(page)
  if (calls === undefined) {
    calls = new Set()
    underWay.set(page, calls)
    page.on('request', (request) => {
      if (['fetch', 'xhr'].includes(request.resourceType())) calls.add(request)
    })
    page.on('requestfinished', (request) => calls.delete(request))
    page.on('requestfailed', (request) => calls.delete(request))
  }
  return calls
}

/** A page load once the current page's calls are done (300 ms without one, at most 10 s): a load cancels the
 * calls still under way, and the check counts a cancelled call to the app as a failed one. One that starts in
 * the moment before the load (a poll) is let through as cancelled by the check. */
async function go(page, path) {
  const calls = tracked(page)
  const end = Date.now() + 10_000
  let calm = 0
  while (Date.now() < end && calm < 300) {
    calm = calls.size === 0 ? calm + 50 : 0
    await new Promise((resolve) => setTimeout(resolve, 50))
  }
  for (const call of calls) cancelledByCheck.add(call)
  await page.goto(path)
}

async function settle(page) {
  await page.waitForLoadState('networkidle')
}

/** The paths of the documents the page loads (its first load and every reload), in order. */
function documents(page) {
  const found = []
  page.on('request', (request) => {
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) found.push(new URL(request.url()).pathname)
  })
  return found
}

/** A navigation inside the app (the router's, no page load): how a click on a link to a lazy page loads it. */
async function navigateInApp(page, path) {
  await page.evaluate((to) => {
    window.history.pushState(null, '', to)
    window.dispatchEvent(new PopStateEvent('popstate'))
  }, path)
}

// --- the walk -------------------------------------------------------------------------------------------------

// The pages still to come (none since step 7c's heatmap): each shows its placeholder.
const PLACEHOLDERS = []

/** Waits (in Node) until `test()` holds, at most `ms`. */
async function until(test, ms, what) {
  const end = Date.now() + ms
  while (!test()) {
    if (Date.now() > end) throw new Error(`waited ${ms} ms for ${what}`)
    await new Promise((resolve) => setTimeout(resolve, 200))
  }
}

/** The name with markup shows as text in `where` (a locator): no element was made from it, its handler never
 * ran, and no request went to its image (`<img src=x>` would ask for ".../x"). */
async function markupIsText(page, where, what) {
  const text = await where.innerText()
  if (!text.includes('<img src=x') || !text.includes('<b>bold</b>')) throw new Error(`${what}: the name with markup isn't shown as text`)
  const found = await page.evaluate(() => ({
    images: document.querySelectorAll('main img').length,
    bold: document.querySelectorAll('main b').length,
    flag: document.body.dataset.xss ?? null,
  }))
  if (found.images !== 0 || found.bold !== 0 || found.flag !== null) {
    throw new Error(`${what}: the name with markup made elements or ran: ${JSON.stringify(found)}`)
  }
  const asked = [...appRequests.keys()].filter((key) => /\/x$/.test(key))
  if (asked.length > 0) throw new Error(`${what}: the markup's image was asked for: ${asked.join(', ')}`)
}

/** Nothing is wider than the window: a long name broke no row (no sideways scroll). */
async function noSidewaysScroll(page, what) {
  const width = await page.evaluate(() => ({ page: document.documentElement.scrollWidth, window: window.innerWidth }))
  if (width.page > width.window) throw new Error(`${what}: the page is ${width.page}px wide in a ${width.window}px window`)
}

/** The cells of a week of the visible calendar grid have the same height, and nothing spills out of one: a day with six
 * workouts (and a long name in it) holds. */
async function gridHolds(page, size) {
  const cells = await page.evaluate((large) => {
    const selector = large ? '[data-month-view] div[data-day], [data-month-view] div[data-week]' : '[data-month-view] button[data-day]'
    return [...document.querySelectorAll(selector)].map((cell) => ({
      key: cell.getAttribute('data-day') ?? `week ${cell.getAttribute('data-week')}`,
      height: Math.round(cell.getBoundingClientRect().height),
      spills: cell.scrollWidth > cell.clientWidth + 1 || cell.scrollHeight > cell.clientHeight + 1,
    }))
  }, size === 'desktop')
  // The weeks that hold a day of the month, no other: seven days each, and on the desktop their totals.
  const [year, month] = (await page.locator('[data-calendar]').getAttribute('data-calendar')).split('-').map(Number)
  const before = (new Date(Date.UTC(year, month - 1, 1)).getUTCDay() + 6) % 7
  const weeks = Math.ceil((before + new Date(Date.UTC(year, month, 0)).getUTCDate()) / 7)
  if (cells.length !== weeks * (size === 'desktop' ? 8 : 7)) throw new Error(`the grid has ${cells.length} cells for ${weeks} weeks`)
  // A week's cells are as high as its fullest day: names make one week higher than another (report B, B8).
  const wide = cells.length / weeks
  for (let week = 0; week < weeks; week++) {
    const heights = new Set(cells.slice(week * wide, (week + 1) * wide).map((cell) => cell.height))
    if (heights.size !== 1) throw new Error(`week ${week + 1}'s cells have different heights: ${[...heights].join(', ')}`)
  }
  const spilled = cells.filter((cell) => cell.spills).map((cell) => cell.key)
  if (spilled.length > 0) throw new Error(`these cells spill: ${spilled.join(', ')}`)
}

/** What a workout page's map says it drew (RouteMap.tsx reads it from the map itself, after it went idle: the
 * features MapLibre rendered in each layer, and the cut layer's opacity). */
async function mapDrawn(page) {
  const map = page.locator('[data-map="ready"]')
  await map.waitFor({ timeout: 60_000 })
  return {
    route: Number(await map.getAttribute('data-route-drawn')),
    cut: Number(await map.getAttribute('data-cut-drawn')),
    cutOpacity: Number(await map.getAttribute('data-cut-opacity')),
  }
}

/** How far the north arrow of the map in `scope` is turned, in degrees (0: it points up, to north), read from the
 * arrow itself (MapLibre turns its icon by the map's bearing). */
async function arrowTurn(page, scope) {
  const style = await page.locator(`${scope} .maplibregl-ctrl-compass .maplibregl-ctrl-icon`).evaluate((icon) => icon.style.transform)
  const found = /rotate\((-?[\d.]+)deg\)/.exec(style)
  return found === null ? 0 : Number(found[1])
}

/** Heatmap round 2: the north arrow on the map in `scope` (MapLibre's compass, under the zoom buttons). It is
 * there and points north; the map turned (Shift and the left arrow key on the focused map: 15 degrees) turns the
 * arrow with it; a click (on the phone a tap) on the arrow turns the map back to north. The map is left pointing
 * north. Angles only, never a place. */
async function northArrow(page, scope, size, what) {
  const compass = page.locator(`${scope} .maplibregl-ctrl-compass`)
  if ((await compass.count()) !== 1) throw new Error(`${what}: no north arrow on the map`)
  if (Math.abs(await arrowTurn(page, scope)) > 0.01) throw new Error(`${what}: the north arrow doesn't point north`)
  await page.locator(`${scope} canvas.maplibregl-canvas`).focus()
  await page.keyboard.press('Shift+ArrowLeft')
  let end = Date.now() + 10_000
  while (Math.abs(await arrowTurn(page, scope)) < 14.9) {
    if (Date.now() > end) throw new Error(`${what}: the map was turned, the north arrow not (${await arrowTurn(page, scope)} degrees)`)
    await page.waitForTimeout(100)
  }
  const turned = await arrowTurn(page, scope)
  if (size === 'phone') await compass.tap()
  else await compass.click()
  end = Date.now() + 10_000
  while (Math.abs(await arrowTurn(page, scope)) > 0.01) {
    if (Date.now() > end) throw new Error(`${what}: a ${size === 'phone' ? 'tap' : 'click'} on the north arrow didn't turn the map back to north`)
    await page.waitForTimeout(100)
  }
  notes.push(`${size}: ${what}: the north arrow points north, turned ${Math.abs(turned)} degrees with the map, and a `
    + `${size === 'phone' ? 'tap' : 'click'} on it turned the map back to north`)
}

/** A workout page shown and settled before the check leaves it: its route answered and, when it has a map, the
 * map drawn (a page load while a map is starting cancels its style's fetches, which MapLibre logs as console
 * errors: the check's own doing, not the app's). */
async function workoutSettled(page, id) {
  await page.locator(`[data-workout-page="${id}"]:not([data-route-state="loading"])`).waitFor({ timeout: 30_000 })
  if ((await page.locator(`[data-workout-page="${id}"]`).getAttribute('data-route-state')) === 'route') await mapDrawn(page)
}

/** The workout page's charts, once drawn. */
async function chartReady(page) {
  const chart = page.locator('[data-charts] [data-chart="ready"]')
  await chart.waitFor({ timeout: 60_000 })
  return chart
}

/** The attribute of the first element `selector` finds, read in the page. */
function attribute(page, selector, name) {
  return page.evaluate(([where, what]) => document.querySelector(where)?.getAttribute(what) ?? null, [selector, name])
}

/** Phase B: the run's charts. Pace and heart rate drawn; the tooltip (drawn in the canvas: any HTML tooltip would
 * be refused by the policy, and the step fails on a violation); the pointer's place marked on the map, moving with
 * it and gone when the pointer leaves; a zoom that asks the server for its window and draws it finer; "Whole
 * workout" back; distance on the x axis. */
async function runCharts(page, size, screens) {
  const chart = await chartReady(page)
  const channels = (await chart.getAttribute('data-channels')).split(',')
  if (!channels.includes('speed') || !channels.includes('heart_rate')) throw new Error(`the run's charts are ${channels}`)
  // Where the chart is now (a screenshot scrolls the page to the top: asked again before each move).
  const place = async () => {
    await chart.scrollIntoViewIfNeeded()
    const found = await chart.boundingBox()
    if (found === null) throw new Error('the chart is not on the page')
    return { ...found, row: found.y + 70 } // inside the first chart's plot
  }
  // Two places of the pointer: the mark on the route's line at each (read from what MapLibre drew there), and at
  // two places of the map apart (review of 7b: not only on and off). A quarter and a half of the way: on an
  // out-and-back, 30 % and 70 % of the time are the same spot.
  const marked = async () => {
    const at = await attribute(page, '[data-map]', 'data-hover-at')
    const onLine = await attribute(page, '[data-map]', 'data-hover-on-line')
    if (onLine !== 'yes') throw new Error(`the hover mark is not on the route's line (${onLine})`)
    const [x, y] = (at ?? '').split(',').map(Number)
    if (!Number.isFinite(x) || !Number.isFinite(y)) throw new Error(`the hover mark is drawn at ${JSON.stringify(at)}`)
    return { at, x, y }
  }
  let box = await place()
  await page.mouse.move(box.x + box.width * 0.25, box.row)
  await page.waitForFunction(() => document.querySelector('[data-map]')?.getAttribute('data-hover') === 'on', null, { timeout: 15_000 })
  const first = await marked()
  await page.mouse.move(box.x + box.width * 0.5, box.row)
  await page.waitForFunction((was) => {
    const map = document.querySelector('[data-map]')
    return map?.getAttribute('data-hover') === 'on' && map.getAttribute('data-hover-at') !== was
  }, first.at, { timeout: 15_000 })
  const second = await marked()
  const apart = Math.hypot(second.x - first.x, second.y - first.y)
  if (!(apart >= 10)) throw new Error(`the hover mark moved ${apart.toFixed(1)} px for a quarter of the workout`)
  notes.push(`${size}: the hover mark moved ${Math.round(apart)} px on the route's line`)
  await page.waitForTimeout(300) // the tooltip drawn
  if (screens) await page.screenshot({ path: join(screens, `${size}-workout-charts-hover.png`), fullPage: true }) // not scrolled
  box = await place()
  await page.mouse.move(box.x + box.width * 0.7, box.y - 80) // off the chart
  await page.waitForFunction(() => document.querySelector('[data-map]')?.getAttribute('data-hover') === 'off', null, { timeout: 15_000 })
  // A zoom: the wheel over the chart, then the server asked for that window, drawn in finer buckets.
  const key = `GET /api/v1/workouts/${extras.run}/chart`
  const asked = appRequests.get(key) ?? 0
  const coarse = Number(await chart.getAttribute('data-bucket-s'))
  box = await place()
  await page.mouse.move(box.x + box.width * 0.5, box.row)
  for (let i = 0; i < 5; i += 1) await page.mouse.wheel(0, -300)
  await page.waitForFunction(() => {
    const drawn = document.querySelector('[data-charts] [data-chart]')
    return drawn?.getAttribute('data-window') !== 'whole' && drawn?.getAttribute('data-window') === drawn?.getAttribute('data-window-drawn')
      && drawn?.getAttribute('data-chart') === 'ready'
  }, null, { timeout: 20_000 })
  if ((appRequests.get(key) ?? 0) <= asked) throw new Error('the zoom asked the server for nothing')
  const fine = Number(await attribute(page, '[data-charts] [data-chart]', 'data-bucket-s'))
  if (!(fine < coarse)) throw new Error(`zoomed, the buckets are ${fine} s, not finer than ${coarse} s`)
  notes.push(`${size}: the run's chart zoomed to ${await attribute(page, '[data-charts] [data-chart]', 'data-window')} s, buckets ${coarse} s -> ${fine} s`)
  await shot(page, screens, size, 'workout-charts-zoomed')
  await page.locator('[data-zoom-reset]').click()
  await page.waitForFunction(() => document.querySelector('[data-charts] [data-chart]')?.getAttribute('data-window') === 'whole')
  // Distance on the x axis.
  await page.locator('[data-axis-button="distance"]').click()
  await page.locator('[data-charts] [data-chart="ready"][data-axis="distance"]').waitFor({ timeout: 20_000 })
  await shot(page, screens, size, 'workout-charts-distance')
}

/** The edit dialog of the workout page shown, opened and filled in; the form. */
async function openEdit(page, name, sport, rpe) {
  await page.locator('[data-edit-open]').click()
  const form = page.locator('[data-form="workout-edit"]')
  await form.waitFor()
  await form.locator('input[name="name"]').fill(name)
  await form.locator('select[name="sport_override"]').selectOption(sport)
  await form.locator('input[name="rpe"]').fill(rpe)
  return form
}

/** Phase B: the edit form, on the strength session. A refusal (an RPE of 11: the server's code under its field);
 * a save of a name with markup, a sport and a rating: the name reads back as text, the page shows the rows being
 * worked out again (freshness) and then nothing waiting; then everything back as the file says. */
async function editForm(page, size, screens) {
  fixture('clear') // a worker that answers: an edit's jobs read "updating", not "stuck"
  await openWorkout(page, extras.strength)
  const path = `/api/v1/workouts/${extras.strength}/edit`
  const fill = (name, sport, rpe) => openEdit(page, name, sport, rpe)
  try {
    expected = [{ status: 422, path }]
    const form = await fill('Gym', '', '11')
    await form.locator('[data-edit-save]').click()
    await form.locator('[data-error-code="less_than_equal"]').waitFor()
    await shot(page, screens, size, 'workout-edit-refused')
    await form.getByRole('button', { name: 'Cancel' }).click()
    await form.waitFor({ state: 'detached' })
  } finally {
    expected = []
  }
  // A save that works the rows out again: the records and fitness jobs wait. Every freshness answer is held back
  // until the worker has run them (review of 7b, S2: the worker done before the first freshness answer after the
  // save), so the page sees pending only from the save itself: it must still say the records are being worked
  // out, and then that they are done.
  const held = []
  let release = () => undefined
  const gate = new Promise((resolve) => { release = resolve })
  const hold = async (route) => {
    held.push(route.request().url())
    await gate
    await route.continue().catch(() => undefined)
  }
  await page.route('**/api/v1/freshness', hold)
  try {
    const form = await fill(extras.markup_name, 'other', '7')
    await shot(page, screens, size, 'workout-edit-form')
    await form.locator('[data-edit-save]').click()
    await form.waitFor({ state: 'detached' }) // as soon as the save answered (review of 7b, S6)
    const heading = page.locator('[data-workout-name]')
    if ((await heading.innerText()) !== extras.markup_name) throw new Error('the saved name doesn\'t read back as typed')
    await markupIsText(page, page.locator('main'), 'the edited workout')
    await page.locator('main').getByText('Other', { exact: true }).first().waitFor()
    await page.locator('[data-freshness="pending"]').waitFor({ timeout: 20_000 }) // the records and fitness wait
    await page.locator('[data-records-pending]').waitFor()
    await shot(page, screens, size, 'workout-edited-updating')
    fixture('work') // the worker runs them; nothing waits any more
    if (held.length === 0) throw new Error('the page asked for no freshness answer after the save')
  } finally {
    release()
    await page.unroute('**/api/v1/freshness', hold)
  }
  notes.push(`${size}: the edit's freshness answers held until the worker had run: ${held.length}`)
  await page.locator('[data-freshness]').waitFor({ state: 'detached', timeout: 20_000 })
  await page.locator('[data-records-pending]').waitFor({ state: 'detached', timeout: 20_000 })
  await page.locator('[data-workout-numbers]').waitFor()
  // Back as the file says: no name, no sport of its own, no rating.
  const back = await fill('', '', '')
  await back.locator('[data-edit-save]').click()
  await back.waitFor({ state: 'detached' })
  await page.locator('[data-workout-name]').getByText('Strength', { exact: true }).waitFor()
  fixture('work')
  await page.locator('[data-freshness]').waitFor({ state: 'detached', timeout: 20_000 })
  await page.locator('[data-records-pending]').waitFor({ state: 'detached', timeout: 20_000 })
}

/** A poll the server can't answer (a tunnel's error page: an HTML 502) while the edit dialog holds typed text:
 * the page doesn't reload, the text stays, the last freshness answer stays shown, and the next poll asks again
 * (review of 7b, M2). */
async function pollThatFails(page, size, screens) {
  fixture('pending') // something waits: the frame asks every 5 s
  await openWorkout(page, extras.strength)
  await page.locator('[data-freshness="pending"]').waitFor({ timeout: 20_000 })
  const typed = 'Typed while the server is away'
  const dialog = await openEdit(page, typed, '', '')
  let loads = 0
  const counted = (request) => {
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) loads += 1
  }
  let refused = 0
  const tunnelError = (route) => {
    refused += 1
    return route.fulfill({ status: 502, contentType: 'text/html', body: '<!doctype html><title>502 Bad Gateway</title><h1>Bad gateway</h1>' })
  }
  page.on('request', counted)
  await page.route('**/api/v1/freshness', tunnelError)
  try {
    expected = [{ status: 502, path: '/api/v1/freshness' }]
    await until(() => refused >= 2, 20_000, 'two polls answered with the tunnel\'s error page')
    await page.waitForTimeout(500) // what the page does with the second one
    if (loads !== 0) throw new Error(`a failed poll loaded the page again (${loads} loads)`)
    if ((await dialog.locator('input[name="name"]').inputValue()) !== typed) throw new Error('the typed name was lost')
    await page.locator('[data-freshness="pending"]').waitFor() // the last answer kept
    await shot(page, screens, size, 'workout-edit-poll-failed')
  } finally {
    await page.unroute('**/api/v1/freshness', tunnelError)
    page.off('request', counted)
    expected = []
  }
  notes.push(`${size}: ${refused} polls answered with an HTML 502 while the dialog was open: no reload, the text kept`)
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await dialog.waitFor({ state: 'detached' })
  fixture('clear')
  await page.locator('[data-freshness]').waitFor({ state: 'detached', timeout: 20_000 }) // the next poll asked again
}

/** Page fixes, S2 and S3: what an empty name and an empty rating give, said in the edit form (a workout with a title
 * and a rating from the list, one with neither, one from a file). Every wrong word is said, not only the first. */
async function emptyFields(page, size, screens) {
  fixture('clear')
  const wrong = []
  const cases = [
    [extras.by_hand, 'Gym by hand', 'the title it came with', '7', "the list's rating, 7"],
    [extras.by_hand_walk, null, "the sport's own name", null, 'no rating'],
    [extras.strength, null, "the sport's own name", null, "a strength session's load"],
  ]
  for (const [id, title, nameSays, rating, ratingSays] of cases) {
    await openWorkout(page, id)
    await page.locator('[data-edit-open]').click()
    const form = page.locator('[data-form="workout-edit"]')
    await form.waitFor()
    for (const [field, placeholder, says] of [['name', title, nameSays], ['rpe', rating, ratingSays]]) {
      const input = form.locator(`input[name="${field}"]`)
      const found = await input.getAttribute('placeholder')
      if ((await input.inputValue()) !== '') throw new Error(`the ${field} of ${id} isn't empty`)
      if (found !== placeholder) wrong.push(`the empty ${field} of ${id} shows ${JSON.stringify(found)}, not ${JSON.stringify(placeholder)}`)
      if (!(await form.innerText()).includes(says)) wrong.push(`nothing under the empty ${field} of ${id} says "${says}"`)
    }
    if (id === extras.by_hand) await shotHere(page, screens, size, 'workout-edit-empty-fields')
    await form.getByRole('button', { name: 'Cancel' }).click()
    await form.waitFor({ state: 'detached' })
    if (id === extras.strength) await chartReady(page)
  }
  if (wrong.length > 0) throw new Error(wrong.join('; '))
}

/** Opens what is folded shut around what `selector` finds, and what it folds itself (blocks/fold.tsx). */
async function unfold(page, selector) {
  await page.locator(selector).first().waitFor({ state: 'attached', timeout: 30_000 })
  await page.evaluate((where) => {
    for (const found of document.querySelectorAll(where)) {
      for (let at = found; at !== null; at = at.parentElement) if (at instanceof HTMLDetailsElement) at.open = true
      for (const inside of found.querySelectorAll('details')) inside.open = true
    }
  }, selector)
}

/** Page fixes, S4: the run's cadence (84 a minute for one leg in its file) in steps a minute, both feet: 168. */
async function runCadence(page) {
  await openWorkout(page, extras.markup)
  if ((await page.locator('[data-as-recorded] dl').isVisible())) throw new Error('"As recorded" is open at first')
  await unfold(page, '[data-as-recorded]')
  const words = (await page.locator('[data-as-recorded]').innerText()).replace(/\s+/g, ' ')
  await workoutSettled(page, extras.markup)
  await chartReady(page)
  if (!words.includes('Average cadence 168 steps/min')) throw new Error(`the run's cadence reads ${JSON.stringify(words.slice(-60))}`)
}

/** Page fixes, C3: no "Distance" axis on a ride whose distance stays at 0 m. */
async function noDistance(page, size, screens) {
  await openWorkout(page, extras.trainer)
  const chart = await chartReady(page)
  if ((await page.locator('[data-axis-button="distance"]').count()) !== 0) throw new Error('a ride of 0 m offers a distance axis')
  if ((await chart.getAttribute('data-axis')) !== 'time') throw new Error('a ride of 0 m is not drawn over time')
  await shot(page, screens, size, 'workout-trainer')
}

/** The page's calls for its data answered with a tunnel's error page (an HTML 502), but for the freshness answer:
 * `during()` while it is so. */
async function serverAway(page, during) {
  const away = (url) => url.pathname.startsWith('/api/v1/') && url.pathname !== '/api/v1/freshness'
  const refuse = (route) => {
    expected.push({ status: 502, path: new URL(route.request().url()).pathname })
    return route.fulfill({ status: 502, contentType: 'text/html', body: '<!doctype html><title>502 Bad Gateway</title><h1>Bad gateway</h1>' })
  }
  await page.route(away, refuse)
  try {
    await during()
    return expected.length
  } finally {
    await page.unroute(away, refuse)
    expected = []
  }
}

// How a save can fail to get through: no answer at all, a tunnel's error page, an expired login (Cloudflare Access
// answers a script's call with a 401).
const FAILURES = {
  unreachable: (route) => route.fulfill({ status: 502, contentType: 'text/html', body: '<!doctype html><title>502 Bad Gateway</title>' }),
  login: (route) => route.fulfill({ status: 401, contentType: 'text/html', body: '' }),
  offline: (route) => route.abort('failed'),
}

/** A save (`press`) while every call to the app fails one way: the page is never loaded again, says that nothing was
 * saved, `kept()` still holds, and nothing typed is in the address or the browser's storage. The time of the last
 * reload is taken away first, so the guard against a second reload can't be what holds it back. */
async function saveThatFails(page, how, press, kept, what) {
  let loads = 0
  let refused = 0
  const counted = (request) => {
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) loads += 1
  }
  const calls = (url) => url.pathname.startsWith('/api/v1/')
  const refuse = (route) => {
    refused += 1
    refusedByCheck.add(route.request())
    expected.push({ status: how === 'login' ? 401 : 502, path: new URL(route.request().url()).pathname })
    return FAILURES[how](route)
  }
  const address = page.url()
  await page.evaluate(() => sessionStorage.clear())
  page.on('request', counted)
  await page.route(calls, refuse)
  expectedConsole = [/Failed to load resource: net::ERR_FAILED/]
  try {
    await press()
    // Chromium itself still says it is online when a call fails: "unreachable" for both.
    await seen(page, `[data-save-failed="${how === 'login' ? 'login' : 'unreachable'}"]`, `${what}: the failed save said`)
    await page.waitForTimeout(500)
    if (refused === 0) throw new Error(`${what}: no call was refused`)
    if (loads !== 0) throw new Error(`${what}: a failed save (${how}) loaded the page again`)
    if (page.url() !== address) throw new Error(`${what}: a failed save (${how}) changed the address`)
    if (!(await kept())) throw new Error(`${what}: what was typed was lost (${how})`)
    const stored = await page.evaluate(() => JSON.stringify([{ ...sessionStorage }, { ...localStorage }]))
    if (stored !== '[{},{}]') throw new Error(`${what}: something was kept in the browser`)
  } finally {
    page.off('request', counted)
    await page.unroute(calls, refuse)
    await page.waitForTimeout(300)
    expected = []
    expectedConsole = []
  }
}

/** Every form keeps what is typed when its save doesn't get through, and saves it when Save is pressed again. */
async function savesThatFail(page, size, screens) {
  fixture('clear')
  // The edit form of a workout.
  await openWorkout(page, extras.strength)
  const name = 'Typed while the server was away'
  const form = await openEdit(page, name, '', '6,5')
  const typed = async () => (await form.locator('input[name="name"]').inputValue()) === name
    && (await form.locator('input[name="rpe"]').inputValue()) === '6,5'
  for (const how of Object.keys(FAILURES)) {
    await saveThatFails(page, how, () => form.locator('[data-edit-save]').click(), typed, 'the edit form')
    if (how === 'login') {
      const link = form.locator('[data-save-failed="login"] a')
      const said = [await link.getAttribute('href'), await link.getAttribute('target'), await link.getAttribute('rel')]
      if (said.join() !== '/,_blank,noopener') throw new Error(`the login link: ${said}`)
      await shotHere(page, screens, size, 'save-failed-login')
    }
  }
  await form.locator('[data-edit-save]').click()
  await form.waitFor({ state: 'detached' })
  await page.locator('[data-workout-name]').getByText(name, { exact: true }).waitFor()
  const back = await openEdit(page, '', '', '')
  await back.locator('[data-edit-save]').click()
  await back.waitFor({ state: 'detached' })
  fixture('work')
  // The home zone.
  await go(page, '/settings')
  const zone = page.locator('input[name="home_zone"]')
  await page.waitForFunction(() => document.querySelector('input[name="home_zone"]')?.value !== '')
  await zone.fill('Europe/Lisbon')
  for (const how of Object.keys(FAILURES)) {
    await saveThatFails(page, how, () => page.getByRole('button', { name: 'Save' }).click(),
      async () => (await zone.inputValue()) === 'Europe/Lisbon', 'the home zone')
  }
  await shot(page, screens, size, 'save-failed-settings')
  for (const again of ['Europe/Lisbon', 'Europe/Budapest']) {
    await zone.fill(again)
    await page.getByRole('button', { name: 'Save' }).click()
    await page.locator(`[data-saved="${again}"]`).waitFor()
  }
  fixture('clear')
}

/** The thresholds page: with nothing set, the first values it suggests with their reasons and warnings, none
 * accepted by itself; one accepted, one put off, the max heart rate's first-value warning; values typed in with
 * their refusals, a day, all past workouts; the load worked out again and every page's data asked again; a value
 * removed, and one that can't be; and a save that fails. */
async function thresholdsPage(page, size, screens) {
  const facts = () => JSON.parse(fixture('threshold-facts').trim().split('\n').at(-1))
  const taken = fixture('thresholds-bare').trim().split('\n').at(-1)
  const card = (key) => page.locator(`[data-threshold="${key}"]`)
  const text = async (where) => (await where.innerText()).replace(/\s+/g, ' ')
  const says = async (where, wanted, what) => {
    const found = await text(where)
    if (!found.includes(wanted)) throw new Error(`${what}: "${wanted}" is not in "${found.slice(0, 200)}"`)
  }
  const updated = async () => {
    await page.locator('[data-freshness="pending"]').waitFor({ timeout: 20_000 })
    fixture('work')
    await page.locator('[data-freshness]').waitFor({ state: 'detached', timeout: 20_000 })
  }
  try {
    const before = facts()
    if (before.stored.length !== 0 || before.open.length === 0 || before.steps === 0) throw new Error(`the start: ${JSON.stringify(before)}`)
    // Reached from the settings and from the form chart.
    for (const from of ['/settings', '/fitness']) {
      await go(page, from)
      await unfold(page, '[data-to-thresholds]') // on Fitness inside "How this works"
      await page.locator('[data-to-thresholds]').click()
      await seen(page, '[data-thresholds-page]', `the thresholds page from ${from}`)
    }
    await seen(page, '[data-offers="open"] [data-offer]', 'the open suggestions')
    const open = await attributes(page, '[data-offers="open"] [data-offer]', 'data-offer')
    if (open.join() !== before.open.join()) throw new Error(`the open suggestions: ${open}, not ${before.open}`)
    await seen(page, '[data-offers="steps"]', 'the steps of the past')
    const steps = await page.locator('[data-offers="steps"]').getAttribute('data-offers-count')
    if (Number(steps) !== before.steps) throw new Error(`${steps} steps, not ${before.steps}`)
    if ((await page.locator('main input').count()) !== 0) throw new Error('something can be ticked or typed before a button is pressed')
    if (/accept all/i.test(await text(page.locator('main')))) throw new Error('there is an "accept all"')
    await says(card('ride.ftp'), 'Not set', 'the FTP')
    await says(card('athlete.resting_hr'), 'A guess', 'the resting heart rate')
    // Every first max heart rate says that it may be too low, in both lists; every suggestion has a link to why (the
    // resting heart rate: its days).
    const unsaid = await page.evaluate(() => [...document.querySelectorAll('[data-offer$=".max_hr"]')]
      .filter((offer) => offer.querySelector('[data-warning="first_max_hr"]') === null).length)
    const maxes = await page.locator('[data-offer$=".max_hr"]').count()
    if (maxes === 0 || unsaid !== 0) throw new Error(`${unsaid} of ${maxes} max heart rates without the warning`)
    const unlinked = await page.evaluate(() => [...document.querySelectorAll('[data-offer]')]
      .filter((offer) => offer.querySelector(offer.dataset.offer === 'athlete.resting_hr' ? '[data-days] li' : 'a[data-evidence]') === null).length)
    if (unlinked !== 0) throw new Error(`${unlinked} suggestions without a workout to look at`)
    // A value of today that would take the place of the smaller ones of the past says so.
    await seen(page, '[data-offers="open"] [data-offer="ride.ftp"] [data-hides-steps]', 'the steps it would hide, said')
    // Little text at first: every explanation is folded shut, what a value means too; with each suggestion stands, without
    // opening anything, from when it counts.
    const folds = page.locator('[data-thresholds-page] [data-how], [data-thresholds-page] [data-meanings]')
    const unfolded = await page.locator('[data-thresholds-page] details[open]').count()
    if ((await folds.count()) !== 7 || unfolded !== 0) throw new Error(`${await folds.count()} explanations (7 expected), ${unfolded} folds open (none expected)`)
    if (/you can hold for/.test(await text(page.locator('main')))) throw new Error('what a value means is not folded')
    const silent = (await page.locator('[data-offer]').allInnerTexts()).filter((offer) => !/Counts from/.test(offer)).length
    if (silent !== 0) throw new Error(`${silent} suggestions don't say from when they count`)
    await page.locator('[data-card="run"] [data-meanings] summary').click()
    await says(page.locator('[data-card="run"]'), 'The pace you can hold for about an hour', 'what a value means')
    await page.locator('[data-card="run"] [data-meanings] summary').click()
    await noSidewaysScroll(page, 'the thresholds page')
    await shot(page, screens, size, 'thresholds-suggested')

    // One accepted: that value alone, and the list made again.
    const first = open.find((key) => !key.endsWith('_hr'))
    const offer = page.locator(`[data-offers="open"] [data-offer="${first}"]`)
    const value = await offer.locator('[data-offer-value]').innerText()
    await offer.locator('[data-accept]').click()
    await seen(page, '[data-said]', 'the accepted value said')
    await seen(page, `[data-threshold="${first}"][data-source="accepted"]`, 'the accepted value in force')
    await says(card(first), value, 'the accepted value')
    await seen(page, `[data-offers="open"] [data-offer="${first}"]`, 'the accepted suggestion gone', { state: 'detached' })
    if (facts().stored.length !== 1) throw new Error('more than the accepted value was stored')
    await shot(page, screens, size, 'thresholds-accepted')
    await updated()
    // One put off: gone, nothing stored.
    const other = (await attributes(page, '[data-offers="open"] [data-offer]', 'data-offer'))[0]
    await page.locator(`[data-offers="open"] [data-dismiss="${other}"]`).click()
    await seen(page, `[data-offers="open"] [data-offer="${other}"]`, 'the suggestion put off gone', { state: 'detached' })
    if (facts().stored.length !== 1) throw new Error('a suggestion put off stored a value')

    // Typed in: refusals at their field, then a pace and two heart rates for all past workouts.
    const form = page.locator('[data-form="thresholds"]')
    const field = (key) => form.locator(`input[name="${key}"]`)
    const save = () => form.locator('[data-thresholds-save]').click()
    await page.locator('[data-change="run"]').click()
    await form.waitFor()
    await save()
    await seen(page, '[data-nothing-typed]', 'nothing filled in, said')
    await field('run.critical_speed').fill('4.35')
    await save()
    await seen(page, '[data-refused="run.critical_speed"]', 'a pace that is none, said')
    await field('run.critical_speed').fill('0:35')
    expected = [{ status: 422, path: '/api/v1/thresholds/entries' }]
    await save()
    await page.locator('[data-refused="run.critical_speed"]').getByText('Between 2:00 and 15:00').waitFor()
    await field('run.critical_speed').fill('')
    await field('run.threshold_hr').fill('185')
    await field('run.max_hr').fill('180')
    await seen(page, '[data-clash]', 'the clash of the two heart rates, said while typed')
    await save()
    await seen(page, '[data-refused="run.threshold_hr"]', 'the refused threshold heart rate')
    await shotHere(page, screens, size, 'thresholds-form-refused')
    expected = []
    await field('run.critical_speed').fill('4:35')
    await field('run.threshold_hr').fill('172')
    await field('run.max_hr').fill('192')
    await seen(page, '[data-clash]', 'no clash any more', { state: 'detached' })
    await form.locator('[data-from="all"]').click()
    const kept = async () => (await field('run.critical_speed').inputValue()) === '4:35' && (await field('run.max_hr').inputValue()) === '192'
    for (const how of Object.keys(FAILURES)) await saveThatFails(page, how, save, kept, 'the thresholds form')
    await shotHere(page, screens, size, 'thresholds-form-not-saved')
    if (facts().stored.length !== 1) throw new Error('a save that failed stored a value')
    await save()
    await form.waitFor({ state: 'detached' })
    await says(card('run.critical_speed'), '4:35 /km Typed in, for all your past workouts', 'the pace')
    await says(card('run.max_hr'), '192 bpm', 'the max heart rate')
    await says(card('swim.max_hr'), 'The same as for running', 'the swim\'s max')
    await updated()
    await restingHeartRate(page, size, screens, { facts, card, says, text, updated })
    // The threshold swim pace moves the swims' load.
    if (facts().swims.includes('swim_pace')) throw new Error('a swim\'s load came from its pace with no threshold pace')
    await page.locator('[data-change="swim"]').click()
    await field('swim.css').fill('1:27')
    await form.locator('[data-from="all"]').click()
    await save()
    await form.waitFor({ state: 'detached' })
    await updated()
    if (!facts().swims.includes('swim_pace')) throw new Error('no swim\'s load comes from its pace after a threshold pace')
    // A slip for a day, and its removal.
    await page.locator('[data-change="run"]').click()
    await field('run.max_hr').fill('219')
    const day = daysBefore(todayInBudapest(), 20)
    await form.locator('input[name="since"]').fill(day)
    await shotHere(page, screens, size, 'thresholds-form')
    await save()
    await form.waitFor({ state: 'detached' })
    await says(card('run.max_hr'), '219 bpm', 'the slip')
    await card('run.max_hr').locator('summary').click()
    const slips = card('run.max_hr').locator('[data-entry]')
    if ((await slips.count()) !== 2) throw new Error('the history does not hold two values')
    await shot(page, screens, size, 'thresholds-history')
    await slips.nth(1).locator('[data-remove]').click()
    await page.locator('[data-remove-confirm]').click()
    await page.locator('[data-remove-confirm]').waitFor({ state: 'detached' })
    await says(card('run.max_hr'), '192 bpm', 'the value before the slip')
    // The max that the threshold heart rate needs stays.
    await card('run.max_hr').locator('[data-remove]').click()
    const remove = page.locator('[data-remove-confirm]')
    await saveThatFails(page, 'unreachable', () => remove.click(), () => remove.isVisible(), 'a removal')
    await shotHere(page, screens, size, 'thresholds-remove-failed')
    expected = [{ status: 409, path: '/api/v1/thresholds/remove' }]
    await remove.click()
    await page.locator('[data-problem-code="max_needed"]').waitFor()
    await shotHere(page, screens, size, 'thresholds-max-needed')
    await page.getByRole('button', { name: 'Cancel' }).click()
    await page.locator('[data-remove-confirm]').waitFor({ state: 'detached' })
    expected = []
    await updated()
    await noSidewaysScroll(page, 'the thresholds page with values')
    await shot(page, screens, size, 'thresholds')
    notes.push(`${size}: thresholds: ${open.length} suggestions and ${steps} steps shown, ${maxes} max heart rates with their warning; now stored ${facts().stored.length}`)
  } finally {
    expected = []
    fixture('thresholds-restore', taken)
  }
}

/** What a press on the thresholds page answers (review B: B3, B11, B12), with the keyboard: it is said where the press
 * was, in view, and has the keyboard focus, so Tab goes on from there. In both lists for "Accept" and "Not now", for
 * a value typed in and one removed, and for a press that doesn't get through; also when the list is empty after it.
 * And "nothing now" at the top names what waits further down. */
async function thresholdAnswers(page, size, screens) {
  const facts = () => JSON.parse(fixture('threshold-facts').trim().split('\n').at(-1))
  const taken = fixture('thresholds-bare').trim().split('\n').at(-1)
  const problems = []
  const holds = async (selector, what) => {
    await seen(page, selector, what)
    await page.waitForTimeout(700) // the list asked again, and the frame's notice in
    const found = await page.evaluate((wanted) => {
      const line = document.querySelector(wanted)
      const { top, bottom } = line.getBoundingClientRect()
      return { focused: document.activeElement === line, inView: top >= 0 && bottom <= innerHeight, at: Math.round(top),
        on: document.activeElement?.tagName }
    }, selector)
    if (!found.inView) problems.push(`${what}: not in view (${found.at} px)`)
    if (!found.focused) problems.push(`${what}: without the keyboard focus (on ${found.on})`)
  }
  const press = async (button) => {
    await button.focus()
    await page.keyboard.press('Enter')
  }
  const list = (offers) => page.locator(`[data-offers="${offers}"]`)
  const said = (where) => `[data-said="${where}"]`
  try {
    await go(page, '/thresholds')
    await seen(page, '[data-offers="steps"] [data-offer]', 'the steps of the past')
    // The past, at the bottom of the page: a press that doesn't get through, then the same again.
    const accept = list('steps').locator('[data-accept]:not([disabled])').nth(1)
    await saveThatFails(page, 'unreachable', () => press(accept), async () => true, 'a step of the past')
    await holds('[data-answer="steps"]', 'the failed "Accept" in the past list')
    await press(accept)
    await holds(said('steps'), '"Accept" in the past list')
    await shotHere(page, screens, size, 'thresholds-answer-past')
    await page.keyboard.press('Tab')
    if (!(await page.evaluate(() => document.activeElement?.closest('[data-past-steps]') !== null))) problems.push('Tab after it leaves the past list')
    await press(list('steps').locator('[data-dismiss]').first())
    await holds(said('steps'), '"Not now" in the past list')
    // The open ones.
    await press(list('open').locator('[data-accept]:not([disabled])').last())
    await holds(said('open'), '"Accept" in the open list')
    await shotHere(page, screens, size, 'thresholds-answer-open')
    while ((await list('open').getAttribute('data-offers-count')) !== '0') {
      const left = await list('open').getAttribute('data-offers-count')
      await press(list('open').locator('[data-dismiss]').first())
      await page.locator(`[data-offers="open"]:not([data-offers-count="${left}"])`).waitFor()
    }
    await holds(said('open'), 'the last "Not now" in the open list')
    const { steps } = facts()
    const nothing = (await list('open').innerText()).replace(/\s+/g, ' ')
    const wanted = steps === 0 ? 'Nothing to suggest now' : steps === 1 ? 'One from your past workouts is further down' : `${steps} from your past workouts are further down`
    if (!nothing.includes(wanted)) problems.push(`nothing open, ${steps} steps further down: "${nothing}"`)
    await shotHere(page, screens, size, 'thresholds-nothing-new')
    // A value typed in, and one removed: in their card.
    await press(page.locator('[data-change="other"]'))
    await page.locator('input[name="other.max_hr"]').fill('188')
    await page.keyboard.press('Enter')
    await holds(said('other'), 'a value typed in')
    await shotHere(page, screens, size, 'thresholds-answer-typed')
    const card = page.locator('[data-threshold="other.max_hr"]')
    await card.locator('summary').click()
    await press(card.locator('[data-remove]').first())
    await page.locator('[data-remove-confirm]').waitFor()
    await press(page.locator('[data-remove-confirm]'))
    await holds(said('other'), 'a value removed')
    // The last step of the past: the list is empty after it, its answer isn't gone with it.
    if (steps > 0) {
      const none = (route) => route.fulfill({ json: { offers: 'steps', items: [], resting_hr_files: 'read' } })
      const asked = (url) => url.pathname === '/api/v1/thresholds/offers' && url.searchParams.get('offers') === 'steps'
      const button = list('steps').locator('[data-dismiss]').first()
      await page.route(asked, none)
      await press(button)
      await seen(page, '[data-offers="steps"][data-offers-count="0"]', 'the past list, empty')
      await holds(said('steps'), 'the last "Not now" in the past list')
      await page.unroute(asked, none)
    }
    await noSidewaysScroll(page, 'the answers of the thresholds page')
    if (problems.length > 0) throw new Error(problems.join('; '))
    notes.push(`${size}: thresholds: every answer in view and focused where the press was`)
  } catch (error) {
    if (problems.length === 0 || error.message.startsWith(problems[0])) throw error
    throw new Error([...problems, error.message].join('; ')) // what was found before the walk stopped
  } finally {
    fixture('thresholds-restore', taken)
  }
}

/** The resting heart rate his watch saved (batch 5): no suggestion while files are still to be read for it, and why
 * said; then one that names the guess it would replace, its days and whose load it changes; nothing changed by
 * showing it, and exactly those loads changed by accepting it. The heart rates are set (typed in just before). */
async function restingHeartRate(page, size, screens, { facts, card, says, text, updated }) {
  const offer = page.locator('[data-offers="open"] [data-offer="athlete.resting_hr"]')
  await offer.waitFor()
  try {
    for (const state of ['unread', 'reading']) {
      fixture('resting-files', state)
      await go(page, '/thresholds')
      await seen(page, `[data-resting-files="${state}"]`, `the files of the watch: ${state}, said`)
      if ((await offer.count()) !== 0) throw new Error(`a resting heart rate suggested while the files are ${state}`)
      await noSidewaysScroll(page, `the thresholds page, files ${state}`)
      await shot(page, screens, size, `thresholds-resting-${state}`)
    }
  } finally {
    fixture('resting-files', 'read')
  }
  // While they are read the page asks by itself, every half minute (once is enough to see it).
  if (size === 'desktop') await offer.waitFor({ timeout: 40_000 })
  else {
    await go(page, '/thresholds')
    await offer.waitFor()
  }
  await seen(page, '[data-resting-files]', 'nothing more to say about the files', { state: 'detached' })
  const before = facts().heart
  if (before.workouts === 0 ) throw new Error(`the loads from heart rate: ${JSON.stringify(before)}`)
  const value = await offer.locator('[data-offer-value]').innerText()
  await says(offer.locator('[data-offer-old]'), 'instead of the app\'s guess of 60 bpm', 'what it would replace')
  await says(offer.locator('[data-reworks]'), `the load of ${before.workouts} workouts again`, 'whose load changes')
  await says(offer.locator('[data-reworks]'), 'The easy ones get more points', 'which way')
  const days = Number(await offer.locator('[data-days]').getAttribute('data-days'))
  await says(offer.locator('[data-days] summary'), `${days} days, `, 'its days')
  await offer.locator('[data-days] summary').click()
  if ((await offer.locator('[data-days] li').count()) !== days || days < 5) throw new Error(`${days} days said, others listed`)
  await noSidewaysScroll(page, 'the days of a resting heart rate')
  await offer.scrollIntoViewIfNeeded()
  await shotHere(page, screens, size, 'thresholds-resting')
  await offer.locator('[data-accept]').click()
  await seen(page, '[data-threshold="athlete.resting_hr"][data-source="accepted"]', 'the resting heart rate in force')
  await offer.waitFor({ state: 'detached' })
  await says(card('athlete.resting_hr'), value, 'the accepted resting heart rate')
  if (/A guess/.test(await text(card('athlete.resting_hr').locator('[data-from]')))) throw new Error('still called a guess')
  await updated()
  const after = facts().heart
  if (after.workouts !== before.workouts || !(after.points > before.points)) throw new Error(`the loads: ${JSON.stringify([before, after])}`)
  if (after.others !== before.others) throw new Error('a load that doesn\'t come from heart rate changed')
  await card('athlete.resting_hr').scrollIntoViewIfNeeded()
  await shotHere(page, screens, size, 'thresholds-resting-accepted')
  notes.push(`${size}: the resting heart rate: suggested from ${days} days, ${before.workouts} loads changed by accepting it`)
}

/** Page fixes, C4: something waits while a page is open, it clears, the page asks for its data again and the server
 * can't be reached. The page stays, says so, and is never loaded again; an open edit form keeps its text. "Try
 * again" once the server is back takes the notice away. */
async function refreshThatFails(page, size, screens) {
  let loads = 0
  const counted = (request) => {
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) loads += 1
  }
  const typed = 'Typed while a recompute ran'
  const waiting = async (path, shown) => {
    fixture('pending')
    await go(page, path)
    await seen(page, shown, `${path} shown`)
    await seen(page, '[data-freshness="pending"]', `${path}: something said to be waiting`)
  }
  const ended = async (path, shown, problem) => {
    loads = 0
    page.on('request', counted)
    try {
      return await serverAway(page, async () => {
        fixture('clear')
        await until(() => expected.length > 0, 20_000, `${path}: its data asked for again`)
        await page.waitForTimeout(1_500) // what the page does with the refusals
        if (loads !== 0) throw new Error(`${path}: a failed refresh loaded the page again (${loads} loads)`)
        if ((await page.locator(shown).count()) === 0) throw new Error(`${path}: a failed refresh took the page away`)
        await seen(page, problem, `${path}: the failed refresh said`)
      })
    } finally {
      page.off('request', counted)
    }
  }
  const NOTICE = '[data-refresh-failed]'
  // The edit form, with typed text.
  const own = `/workouts/${extras.strength}`
  await waiting(own, `[data-workout-page="${extras.strength}"] [data-workout-numbers]`)
  await chartReady(page)
  const form = await openEdit(page, typed, '', '')
  const refused = await ended(own, '[data-form="workout-edit"]', NOTICE)
  if ((await form.locator('input[name="name"]').inputValue()) !== typed) throw new Error('the typed name was lost')
  await shotHere(page, screens, size, 'refresh-failed-edit-form')
  await form.getByRole('button', { name: 'Cancel' }).click()
  await form.waitFor({ state: 'detached' })
  if ((await page.locator('[data-workout-numbers]').count()) !== 1) throw new Error('the workout behind the form is gone')
  await noSidewaysScroll(page, 'the notice of a failed refresh')
  await shot(page, screens, size, 'refresh-failed-workout')
  await page.locator(NOTICE).getByRole('button', { name: 'Try again' }).click()
  await seen(page, NOTICE, 'the notice to go once the server is back', { state: 'detached' })
  notes.push(`${size}: ${refused} calls refused behind the open edit form: no reload, the text kept`)
  // The other pages: each keeps what it shows.
  for (const [path, shown, problem] of [
    ['/', '[data-home="week"]', NOTICE],
    ['/workouts', '[data-workouts-page="1"] [data-workout]', NOTICE],
    ['/calendar', '[data-calendar] [data-month-view]', NOTICE],
    ['/records', '[data-record-entry]', '[data-problem]'],
    ['/fitness', '[data-chart="ready"]', '[data-problem]'],
    ['/settings', 'input[name="home_zone"]', NOTICE],
    ['/thresholds', '[data-threshold="ride.ftp"]', NOTICE],
    ['/progress', '[data-progress-page]', NOTICE],
    ['/weight', '[data-last]', NOTICE],
  ]) {
    await waiting(path, shown)
    await ended(path, shown, problem)
    if (path === '/workouts') await shot(page, screens, size, 'refresh-failed-workouts')
  }
}

/** The Garmin sync on the page Settings (the worker's side is played by the fixture: nothing asks Garmin): off,
 * turned on, a run seen to begin and to end with every other question asked again, "Sync now" and a refusal of it, a
 * refused key with what to do, workouts that didn't come, and a switch whose call doesn't get through. */
async function garminSync(page, size, screens) {
  const as = (state) => fixture('garmin-sync', state)
  const PART = '[data-garmin-sync]'
  const part = page.locator(PART)
  const state = (word, what) => seen(page, `${PART} [data-sync-state="${word}"]`, what)
  const says = async (wanted, what) => {
    const found = (await part.innerText()).replace(/\s+/g, ' ')
    if (!found.includes(wanted)) throw new Error(`${what}: "${wanted}" is not in "${found.slice(0, 400)}"`)
  }
  const show = async (name) => {
    await noSidewaysScroll(page, name)
    await part.scrollIntoViewIfNeeded()
    await shot(page, screens, size, name)
  }
  try {
    as('none')
    await go(page, '/settings')
    await state('off', 'the sync, off at first')
    if ((await part.locator('[data-sync-now]').count()) !== 0) throw new Error('"Sync now" while it is off')
    await show('garmin-sync-off')
    await part.locator('[data-sync-switch]').click()
    await state('on', 'the sync turned on')
    await says('The first sync starts in a moment.', 'just turned on')
    as('running')
    await state('running', 'the run seen to begin')
    if (!(await part.locator('[data-sync-now]').isDisabled())) throw new Error('"Sync now" can be pressed during a run')
    const again = page.waitForRequest((request) => new URL(request.url()).pathname === '/api/v1/me', { timeout: 30_000 })
    as('done')
    await seen(page, `${PART} [data-sync-last="ok"]`, 'the run seen to end')
    await again // the other questions of the page
    await says('It went well. 2 new workouts.', 'the run that ended')
    await says('14 workouts have come this way so far.', 'the total')
    await show('garmin-sync-on')
    // "Sync now", and one that is refused (a run ended a moment ago, behind the page's back).
    await part.locator('[data-sync-now]').click()
    await state('asked', '"Sync now" asked for')
    as('done')
    await go(page, '/settings')
    await state('on', 'the sync again')
    as('justnow')
    try {
      expected = [{ status: 409, path: '/api/v1/garmin-sync/run' }]
      await part.locator('[data-sync-now]').click()
      await seen(page, `${PART} [data-problem-code="sync_too_soon"]`, '"Sync now" refused')
      await says('less than five minutes ago', 'the refusal')
    } finally {
      expected = []
    }
    for (const how of Object.keys(FAILURES)) {
      await saveThatFails(page, how, () => part.locator('[data-sync-switch]').click(),
        async () => (await part.locator('[data-sync-switch]').getAttribute('aria-checked')) === 'true', 'the Garmin switch')
    }
    // The key refused: what to do, and Garmin left alone.
    as('refused')
    await go(page, '/settings')
    await seen(page, `${PART} [data-sync-last="key_rejected"] [data-sync-problem]`, 'the refused key said')
    await says('ops/set-secret.sh garmin', 'what to do about the key')
    if (!(await part.locator('[data-sync-now]').isDisabled())) throw new Error('"Sync now" can be pressed during a wait')
    await show('garmin-sync-refused')
    // The worker is down since hours; then runs that were cut off twice in a row.
    as('late')
    await go(page, '/settings')
    await state('on', 'the sync that is late')
    await says('The next sync should have begun after', 'a sync that is hours late')
    await show('garmin-sync-late')
    as('cutoff')
    await go(page, '/settings')
    await seen(page, `${PART} [data-sync-last="internal_error"] [data-sync-problem]`, 'the runs that were cut off')
    await says('It has failed since', 'since when')
    await show('garmin-sync-cutoff')
    as('missed')
    await go(page, '/settings')
    await seen(page, `${PART} [data-sync-missed]`, 'the workouts that did not come')
    if ((await part.locator('[data-sync-missed]').count()) !== 3) throw new Error('not the three given-up workouts')
    await markupIsText(page, part, 'a workout that did not come')
    await says('2 workouts have no recording at Garmin', 'the workouts without a recording')
    await show('garmin-sync-missed')
    await part.locator('[data-sync-switch]').click()
    await state('off', 'the sync turned off')
  } finally {
    as('none')
    fixture('clear')
  }
}

/** The page "Weight" (session 1.9). */
async function weightPage(page, size, screens) {
  const facts = () => JSON.parse(fixture('weight-facts').trim().split('\n').at(-1))
  fixture('weight-gone')
  const before = facts()
  const last = async () => [await page.locator('[data-last]').getAttribute('data-last'), await page.locator('[data-last]').innerText()]
  const drawn = async (what) => {
    await seen(page, '[data-chart="ready"]', `the weight chart, ${what}`)
    return [Number(await page.locator('[data-chart="ready"]').getAttribute('data-days')), Number(await page.locator('[data-chart="ready"]').getAttribute('data-lines'))]
  }
  await go(page, '/')
  await seen(page, '[data-home="week"]', 'home')
  await navigateInApp(page, '/weight?range=all')
  const all = await drawn('all')
  if (all.join() !== [before.days, before.lines].join()) throw new Error(`the chart drew ${all}, not ${before.days} days in ${before.lines} lines`)
  if ((await last()).join() !== [before.last_day, `${before.last.toFixed(1)} kg`].join()) throw new Error(`the last weight: ${await last()}`)
  for (const [i, key] of ['four-weeks', 'a-year'].entries()) {
    const said = await page.locator(`[data-change="${key}"] dd`).first().innerText()
    const change = before.changes[i]
    const right = change === null ? said === 'No weight around then'
      : change[1] === 0 ? said.startsWith('The same') : said === `${Math.abs(change[1]).toFixed(1)} kg ${change[1] > 0 ? 'more' : 'less'}, smoothed`
    if (!right) throw new Error(`the change ${key}: "${said}", not ${JSON.stringify(change)}`)
  }
  await noSidewaysScroll(page, 'the weight page')
  await shot(page, screens, size, 'weight-all')
  await page.locator('[data-ranges] [data-choice="3m"]').click()
  await page.locator('[data-weight-page="3m"]').waitFor()
  if (new URL(page.url()).search !== '?range=3m') throw new Error(`the range went to ${page.url()}`)
  await page.waitForFunction((n) => Number(document.querySelector('[data-chart="ready"]')?.dataset.days ?? n) < n, before.days)
  // Typing one in.
  const open = () => page.locator('[data-type-weight]').click()
  const form = page.locator('[data-form="weight"]')
  const field = form.locator('input[name="kilograms"]')
  const save = () => form.locator('[data-weight-save]').click()
  await open()
  await field.fill('heavy')
  await save()
  await seen(page, '[data-refused="kilograms"]', 'a word refused')
  await field.fill('5')
  expected = [{ status: 422, path: '/api/v1/weight/typed' }]
  try {
    await save()
    await form.getByText('A weight from 20 to 400 kg.').waitFor()
  } finally {
    await page.waitForTimeout(300)
    expected = []
  }
  await shotHere(page, screens, size, 'weight-form-refused')
  await field.fill('71,4')
  for (const how of Object.keys(FAILURES)) {
    await saveThatFails(page, how, save, async () => (await field.inputValue()) === '71,4', 'the weight form')
  }
  await save()
  await form.waitFor({ state: 'detached' })
  if ((await last()).join() !== [before.today, '71.4 kg'].join()) throw new Error(`after typing one in: ${await last()}`)
  await page.locator(`[data-correct="${before.today}"]`).click()
  if ((await field.inputValue()) !== '71.4') throw new Error('the form to correct does not have the weight')
  await field.fill('70.9')
  await save()
  await form.waitFor({ state: 'detached' })
  if ((await last())[1] !== '70.9 kg') throw new Error(`after correcting it: ${await last()}`)
  await noSidewaysScroll(page, 'the weight page with one typed in')
  await shot(page, screens, size, 'weight')
  await page.locator(`[data-remove="${before.today}"]`).click()
  await shotHere(page, screens, size, 'weight-remove')
  await page.locator('[data-remove-confirm]').click()
  await page.locator(`[data-typed-day="${before.today}"]`).waitFor({ state: 'detached' })
  if (JSON.stringify(facts()) !== JSON.stringify(before)) throw new Error('something is left of the weight typed in')
  // The first look: one weight, today's. And a last one that is weeks old: the end of the chart is empty, not cut off.
  const back = (days) => new Date(Date.parse(before.today) - days * 864e5).toISOString().slice(0, 10)
  for (const [name, days] of [['one', [0]], ['gap', [80, 78, 77, 74, 71, 70]]]) {
    const listed = days.map(back)
    const kilograms = days.map((_, i) => 71.4 + (i % 3) / 5)
    await page.route('**/api/v1/weight', (route) => route.fulfill({ json: { today: before.today, days: listed, kilograms,
      smoothed: kilograms, line_starts: [listed[0]], typed: name === 'one' ? listed : [], four_weeks: null, a_year: null } }))
    try {
      for (const range of name === 'one' ? ['year', 'all'] : ['3m']) {
        await go(page, `/weight?range=${range}`)
        const got = await drawn(`${name}, ${range}`)
        if (got.join() !== [days.length, 1].join()) throw new Error(`the chart of ${name}: ${got}`)
        await noSidewaysScroll(page, `the weight page, ${name}`)
        await shot(page, screens, size, `weight-${name}-${range}`)
      }
    } finally {
      await page.unroute('**/api/v1/weight')
    }
  }
}

/** The page "Health": everything typed in through its forms. */
async function healthPage(page, size, screens) {
  const wanted = () => facts('health-facts')
  const typed = (kind) => page.locator(`[data-type="${kind}"]`)
  const form = (kind) => page.locator(`[data-form="health-${kind}"]`)
  const shows = async (what) => {
    const found = wanted()
    for (const [part, points] of Object.entries(found.points)) {
      await page.locator(`[data-part="${part}"][data-points="${points ?? ''}"]`).waitFor({ timeout: 10_000 }).catch(() => {
        throw new Error(`${what}: the part ${part} doesn't have ${points} points`)
      })
      const said = await page.locator(`[data-part="${part}"]`).innerText()
      if (!said.includes(points === null ? 'No points yet' : `${points} of 100`)) throw new Error(`${what}: ${part} says "${said}"`)
      // nothing at all known of a year ago: not a word of it
      if (said.includes('A year ago') !== (found.year_ago[1] > 0)) throw new Error(`${what}: ${found.year_ago[1]} parts a year ago, and ${part} says "${said}"`)
    }
    const score = page.locator('[data-score]')
    const said = (await score.innerText()).replace(/\s+/g, ' ')
    const right = found.total === null ? `${found.parts} of 8 parts ${found.parts === 1 ? 'is' : 'are'} there. The total shows when all eight are.` : `${found.total} of 100`
    if (!said.includes(right)) throw new Error(`${what}: the score says "${said}", not "${right}"`)
    if (/a year ago/i.test(said) !== (found.year_ago[1] > 0)) throw new Error(`${what}: ${found.year_ago[1]} parts a year ago, and the score says "${said}"`)
    return found
  }
  const fill = async (kind, name, text) => form(kind).locator(`input[name="${name}"]`).fill(text)
  const save = (kind) => form(kind).locator('[data-health-save]').click()
  const open = async (kind) => { await typed(kind).click(); await form(kind).waitFor() }
  const done = (kind) => form(kind).waitFor({ state: 'detached' })
  const shotOf = async (name) => { await noSidewaysScroll(page, name); await shot(page, screens, size, name) }

  fixture('health-gone')
  await go(page, '/')
  await seen(page, '[data-home="week"]', 'home')
  await navigateInApp(page, '/health')
  await seen(page, '[data-health-page]', 'the page')
  const first = await shows('nothing typed in')
  if (first.total !== null || first.nights < 20 || first.weeks < 8) throw new Error(`the made-up athlete: ${JSON.stringify(first)}`)
  await shotOf('health-empty')

  // The height: a word, a height nobody has, no answer, then stored.
  await open('height')
  await fill('height', 'centimetres', 'tall')
  await save('height')
  await seen(page, '[data-refused="centimetres"]', 'a word refused')
  await fill('height', 'centimetres', '300')
  expected = [{ status: 422, path: '/api/v1/health/entries' }]
  try {
    await save('height')
    await form('height').getByText('A height from 100 to 250 cm.').waitFor()
  } finally {
    await page.waitForTimeout(300)
    expected = []
  }
  await shotHere(page, screens, size, 'health-form-refused')
  await fill('height', 'centimetres', '181,5')
  for (const how of Object.keys(FAILURES)) {
    await saveThatFails(page, how, () => save('height'), async () => (await form('height').locator('input[name="centimetres"]').inputValue()) === '181,5', 'the height')
  }
  await save('height')
  await done('height')
  if ((await shows('the height')).entries !== 1) throw new Error('the height is not stored once')
  await page.locator('[data-part="weight"] [data-line]').filter({ hasText: 'a height of 181.5 cm' }).waitFor()

  // Blood pressure, cholesterol in both ways, blood sugar.
  await open('blood_pressure')
  await fill('blood_pressure', 'upper', '82')
  await fill('blood_pressure', 'lower', '124')
  expected = [{ status: 422, path: '/api/v1/health/entries' }]
  try {
    await save('blood_pressure')
    await form('blood_pressure').getByText('The lower number has to be under the upper one.').waitFor()
  } finally {
    await page.waitForTimeout(300)
    expected = []
  }
  await fill('blood_pressure', 'upper', '124')
  await fill('blood_pressure', 'lower', '78')
  await save('blood_pressure')
  await done('blood_pressure')
  await open('cholesterol')
  await fill('cholesterol', 'total', '5,2')
  await shotHere(page, screens, size, 'health-form-cholesterol')
  await save('cholesterol')
  await seen(page, '[data-refused="hdl"]', 'the HDL asked for')
  await fill('cholesterol', 'hdl', '1,4')
  // A refusal of something that isn't on the form is said too.
  const refuses = (route) => route.request().method() !== 'POST' ? route.fallback() : route.fulfill({
    status: 422, json: { code: 'validation_failed', detail: [{ loc: ['body', 'payload', 'cholesterol', 'treated'], type: 'bool_type', msg: '' }] } })
  await page.route('**/api/v1/health/entries', refuses)
  expected = [{ status: 422, path: '/api/v1/health/entries' }]
  try {
    await save('cholesterol')
    await form('cholesterol').locator('[data-problem-code="validation_failed"]').getByText('This can’t be stored.').waitFor({ timeout: 10_000 })
    await shotHere(page, screens, size, 'health-form-unsaid')
  } finally {
    await page.waitForTimeout(300)
    expected = []
    await page.unroute('**/api/v1/health/entries', refuses)
  }
  await save('cholesterol')
  await done('cholesterol')
  await open('blood_sugar')
  await form('blood_sugar').locator('[data-choice="unit-mmol_mol"]').click()
  await fill('blood_sugar', 'value', '36')
  await save('blood_sugar')
  await done('blood_sugar')
  // Smoking: the month comes with "I stopped".
  await open('smoking')
  await save('smoking')
  await seen(page, '[data-refused="smoking"]', 'no answer said')
  await form('smoking').locator('[data-choice="smoking-stopped"]').click()
  await form('smoking').locator('select[name="stopped_month"]').selectOption('6')
  await fill('smoking', 'stopped_year', '2012')
  await shotHere(page, screens, size, 'health-form-smoking')
  await save('smoking')
  await done('smoking')
  const seven = await shows('seven parts')
  if (seven.parts !== 7 || seven.total !== null) throw new Error(`not seven parts: ${JSON.stringify(seven)}`)
  await shotOf('health-seven')

  // The sixteen questions: two without an answer are named, and no answer is no "no".
  await open('food')
  await shotHere(page, screens, size, 'health-form-food')
  for (let n = 1; n <= 16; n += 1) {
    if (n !== 3 && n !== 12) await form('food').locator(`[data-answer="${n}-${n % 4 === 0 ? 'no' : 'yes'}"]`).click()
  }
  await save('food')
  await form('food').getByText('Not answered yet: 3 and 12.').waitFor()
  await form('food').locator('[data-alcohol-note]').scrollIntoViewIfNeeded()
  await shotHere(page, screens, size, 'health-form-food-open')
  for (const n of [3, 12]) await form('food').locator(`[data-answer="${n}-yes"]`).click()
  await save('food')
  await done('food')
  const all = await shows('all eight')
  if (all.total === null || all.points.food !== 80 || all.entries !== 6) throw new Error(`not all eight: ${JSON.stringify(all)}`)
  await shotOf('health')
  await page.locator('[data-how] summary').click()
  await shotOf('health-how')
  // The form has the last answers, and no number of the last reading.
  await open('food')
  if ((await form('food').locator('[data-answer="4-no"][data-checked]').count()) !== 1) throw new Error('the last answers are not in the form')
  await page.keyboard.press('Escape')
  await done('food')
  await open('blood_pressure')
  if ((await form('blood_pressure').locator('input[name="upper"]').inputValue()) !== '') throw new Error('an old reading is in the form')
  await page.keyboard.press('Escape')
  await done('blood_pressure')

  // One removed: a part is missing again, and with it the total.
  await page.locator('[data-typed-kind="food"] [data-remove]').click()
  await shotHere(page, screens, size, 'health-remove')
  await page.locator('[data-remove-confirm]').click()
  await page.locator('[data-typed-kind="food"]').waitFor({ state: 'detached' })
  if ((await shows('one removed')).parts !== 7) throw new Error('the food is still there')

  // Values of a year ago and more, then none that can be read, then no key.
  fixture('health-gone')
  fixture('health-old')
  await go(page, '/health')
  await shows('old values')
  await page.locator('[data-part="blood_pressure"] [data-ask]').filter({ hasText: 'so it no longer counts' }).waitFor()
  await page.locator('[data-part="food"] [data-ask]').filter({ hasText: 'A year old or more.' }).waitFor()
  await shotOf('health-old')
  fixture('health-spoil')
  await go(page, '/health')
  await seen(page, '[data-health-unreadable]', 'the values that can\'t be read')
  const asks = await page.locator('[data-part] [data-ask]').filter({ hasText: 'It can’t be read any more: type it in again.' }).count()
  if (asks !== 5) throw new Error(`${asks} rows say that they can't be read, not 5`)
  await shotOf('health-unreadable')
  const held = async (route) => {
    const answer = await route.fetch()
    await route.fulfill({ json: { ...await answer.json(), can_store: false } })
  }
  await page.route('**/api/v1/health', held)
  try {
    await go(page, '/health')
    await seen(page, '[data-no-key]', 'the missing key said')
    if ((await page.locator('[data-type], [data-remove]').count()) !== 0) throw new Error('something can be typed in or removed without a key')
    await shotOf('health-no-key')
  } finally {
    await page.unroute('**/api/v1/health', held)
  }
  fixture('health-gone')
}

const SLEEP_CHART = '[data-of="mat"][data-chart="ready"]'
const MACHINE_CHART = '[data-of="machine"][data-chart="ready"]'

/** A night's own view, and the machine's part of the page "Sleep". */
async function nightView(page, size, screens) {
  const wanted = facts('night-facts')
  const view = page.locator('[data-night-view]')
  const count = (selector) => page.locator(selector).count()
  const shows = async (day, has) => {
    await seen(page, `[data-night-view="${day}"]`, `the night to ${day}`)
    if ((await view.getAttribute('data-has')) !== has) throw new Error(`the night to ${day} has "${await view.getAttribute('data-has')}", not "${has}"`)
    if ((await count('[data-night-line]')) !== (has.includes('machine') ? 1 : 0)) throw new Error(`the line of the night to ${day}`)
    await noSidewaysScroll(page, `the night to ${day}`)
  }
  /** Every bar can be seen and lies on its line, and no hour is written over another. */
  const readable = async () => {
    const found = await page.evaluate(() => {
      const rows = [...document.querySelectorAll('[data-line-row]')].map((row) => {
        const line = row.querySelector('[role="img"]').getBoundingClientRect()
        const bars = [...row.querySelectorAll('[data-bar]')].map((bar) => bar.getBoundingClientRect())
        return { row: row.dataset.lineRow, bars: bars.length, narrow: bars.filter((bar) => bar.width < 1.9).length,
          outside: bars.filter((bar) => bar.left < line.left - 1 || bar.right > line.right + 3).length }
      })
      const hours = [...document.querySelectorAll('[data-hour]')].map((one) => one.getBoundingClientRect()).filter((one) => one.width > 0)
      return { rows, hours: hours.length, over: hours.filter((one, i) => i > 0 && one.left < hours[i - 1].right + 4).length,
        out: hours.filter((one) => one.left < 0 || one.right > window.innerWidth).length }
    })
    if (found.rows.some((row) => row.narrow + row.outside > 0) || found.hours < 3 || found.over + found.out > 0) throw new Error(`the time line: ${JSON.stringify(found)}`)
    return Object.fromEntries(found.rows.map(({ row, bars }) => [row, bars]))
  }
  fixture('withings', 'ok')
  // From the list, which says the machine's numbers under the mat's, to a night and back to where it was.
  await go(page, `/sleep?month=${wanted.both.slice(0, 7)}`)
  await seen(page, `[data-month="${wanted.both.slice(0, 7)}"]`, 'the month of the night')
  await seen(page, MACHINE_CHART, 'the machine\'s chart')
  if (Number(await page.locator(MACHINE_CHART).getAttribute('data-bars')) !== wanted.machine_30) throw new Error('the machine\'s chart has other nights')
  if ((await count('[data-machine-line]')) !== wanted.machine_listed) throw new Error('not every night of the machine is in the list')
  await page.locator('[data-of="machine"]').scrollIntoViewIfNeeded()
  await shotHere(page, screens, size, 'sleep-machine-chart')
  const row = page.locator(`[data-night="${wanted.both}"]`)
  await row.scrollIntoViewIfNeeded()
  await shotHere(page, screens, size, 'sleep-list')
  const [before, address] = [await page.evaluate(() => window.scrollY), page.url()]
  await row.getByRole('link').click()
  await shows(wanted.both, 'mat machine')
  if ((await page.evaluate(() => window.scrollY)) !== 0) throw new Error('the night did not open at its top')
  if (!(await page.title()).startsWith('Night to ')) throw new Error(`the tab says "${await page.title()}"`)
  const bars = await readable()
  if (bars.mask !== wanted.uses || Object.keys(bars).length !== 2 + wanted.kinds) throw new Error(`the line has ${JSON.stringify(bars)}`)
  if (Number(await page.locator('[data-mask]').getAttribute('data-mask')) !== wanted.use_s) throw new Error('the mask was on for another time')
  await shot(page, screens, size, 'night')
  await page.locator('[data-events] summary').click()
  if ((await count('[data-events] li')) !== wanted.events) throw new Error('not every event is listed')
  await page.locator('[data-how] summary').click()
  await page.locator('[data-agree]').getByText('This night the mask went on').waitFor()
  await noSidewaysScroll(page, 'the night, unfolded')
  await shot(page, screens, size, 'night-unfolded')
  await page.goBack()
  await seen(page, `[data-month="${wanted.both.slice(0, 7)}"]`, 'the list again')
  await page.waitForFunction((at) => Math.abs(window.scrollY - at) <= 2, before)
  if (page.url() !== address || (await page.title()) !== 'Sleep - Trailden') throw new Error(`back at ${page.url()}, "${await page.title()}"`)
  await page.emulateMedia({ colorScheme: 'dark' })
  await go(page, `/sleep?night=${wanted.several}`)
  await shows(wanted.several, 'mat machine')
  await readable()
  await shot(page, screens, size, 'night-dark')
  await page.emulateMedia({ colorScheme: 'light' })
  await go(page, `/sleep?night=${wanted.several}`)
  await shows(wanted.several, 'mat machine')
  await shot(page, screens, size, 'night-several')
  // One of the two alone, and a night that isn't whole.
  await go(page, `/sleep?night=${wanted.mat}`)
  await shows(wanted.mat, 'mat')
  await page.locator('[data-missing]').getByText('The machine').waitFor()
  await shot(page, screens, size, 'night-mat')
  await go(page, `/sleep?night=${wanted.machine}`)
  await shows(wanted.machine, 'machine')
  await readable()
  if ((await count('[data-line-row="in_bed"], [data-agree]')) !== 0) throw new Error('a time in bed without the mat')
  await shot(page, screens, size, 'night-machine')
  await page.locator('[data-back-link]').click()
  await seen(page, `[data-month="${wanted.machine.slice(0, 7)}"]`, 'the night\'s month, from a night opened directly')
  await page.locator(`[data-night="${wanted.machine}"]`).getByText('Only the machine').waitFor()
  fixture('night-whole', wanted.both)
  try {
    await go(page, `/sleep?night=${wanted.both}`)
    await shows(wanted.both, 'mat machine')
    await page.locator('[data-not-whole]').getByText('may have been more events').waitFor()
    if ((await count('[data-fact="per_hour"]')) !== 0) throw new Error('events an hour of a night that is not whole')
    if ((await view.innerText()).replace(/own number is [0-9.]+ an hour/, '').includes(' an hour (')) throw new Error('a kind has events an hour')
    await shot(page, screens, size, 'night-not-whole')
  } finally {
    fixture('night-whole', wanted.both)
  }
  // Two rare nights, as the server would say them (its tests make them): recordings missing and two lying over each other;
  // and the mask on for a nap only, far from the time in bed.
  const rare = async (change, seenOf, name) => {
    await page.route('**/api/v1/sleep/night?*', async (route) => {
      const answer = await route.fetch()
      await route.fulfill({ response: answer, json: change(await answer.json()) })
    })
    try {
      await go(page, `/sleep?night=${wanted.both}`)
      await shows(wanted.both, 'mat machine')
      for (const one of seenOf) await seen(page, one, `${one} of a rare night`)
      await readable()
      await shot(page, screens, size, name)
    } finally {
      await page.unroute('**/api/v1/sleep/night?*')
    }
  }
  await rare((found) => {
    const [first, ...more] = found.line.mask
    const at_s = first.at_s + first.length_s - 1_800
    const over = { ...first, at_s, length_s: Math.min(first.length_s, found.line.length_s - at_s) }
    return { ...found, line: { ...found.line, mask: [first, over, ...more].slice(0, 2) },
      machine: { ...found.machine, whole: false, per_hour: null, put_on: null, read_s: 10_800, overlap: true, kinds: found.machine.kinds.map((one) => ({ ...one, per_hour: null })) } }
  }, ['[data-overlap]', '[data-not-whole]'], 'night-rare')
  if ((await count('[data-fact="put_on"]')) !== 0) throw new Error('it is said how often the mask was put on, though recordings are missing')
  await rare((found) => ({ ...found, line: { ...found.line, mask: [] },
    machine: { ...found.machine, apart: [{ start: found.line.start, end: found.line.start }], on_after_s: null, off_before_s: null,
      events: found.machine.events.map((one) => ({ ...one, at_s: null })) } }), ['[data-apart]'], 'night-nap-only')
  if ((await count('[data-line-row]')) !== 1 || (await count('[data-agree], [data-none-of], [data-mask-times]')) !== 0) throw new Error('a mask on the line of a night without it')
  for (const day of ['2001-02-03', '2026-02-30', 'x']) {
    await go(page, `/sleep?night=${day}`)
    await seen(page, '[data-empty="night"]', `that there is nothing for ${day}`)
  }
  await shot(page, screens, size, 'night-none')
  // Someone who has only the machine: its last night, its chart and its list, and not a word of a mat.
  fixture('mat-aside')
  fixture('withings', 'off')
  try {
    await go(page, '/sleep')
    await seen(page, `[data-machines-last="${wanted.latest}"]`, 'the last night of the card')
    await shows(wanted.latest, 'machine')
    await seen(page, MACHINE_CHART, 'the machine\'s chart alone')
    if ((await count('[data-empty], [data-sleep-says], [data-of="mat"]')) !== 0) throw new Error('something is said of a mat he does not have')
    if (/\bmat\b|Withings|Only the machine/.test(await page.locator('[data-sleep-page]').innerText())) throw new Error('a mat is named')
    await shot(page, screens, size, 'sleep-machine-only')
  } finally {
    fixture('nights-back')
  }
  // And only the mat: nothing of a machine.
  fixture('machine-aside')
  fixture('withings', 'ok')
  try {
    await go(page, '/sleep')
    await seen(page, SLEEP_CHART, 'the mat\'s chart alone')
    if ((await count('[data-of="machine"], [data-machine-line], [data-see-both]')) !== 0) throw new Error('something of a machine he does not have')
    await go(page, `/sleep?night=${wanted.both}`)
    await shows(wanted.both, 'mat')
    if ((await count('[data-missing]')) !== 0) throw new Error('a machine he does not have is missed')
    await shot(page, screens, size, 'night-mat-only')
  } finally {
    fixture('nights-back')
    fixture('withings', 'off')
  }
  notes.push(`${size}: a night: ${wanted.uses} times with the mask on and ${wanted.events} events on one line with the time in bed; the mat alone, the machine alone, one not whole, none`)
}

/** The page "Sleep" and its card on Home. "Waiting" depends on the clock (his morning), so the server's word about last
 * night is replaced for it; everything else is the server's own answer. */
async function sleepPage(page, size, screens) {
  const wanted = facts('sleep-facts')
  const night = page.locator('[data-last-night]')
  const drawn = async (what) => {
    await seen(page, SLEEP_CHART, `the sleep chart, ${what}`)
    const chart = page.locator(SLEEP_CHART)
    return [Number(await chart.getAttribute('data-bars')), Number(await chart.getAttribute('data-loads'))]
  }
  const shows = async (day) => {
    await seen(page, '[data-sleep-page]', 'the sleep page')
    if ((await night.getAttribute('data-last-night')) !== day) throw new Error(`the last night is ${await night.getAttribute('data-last-night')}, not ${day}`)
  }
  fixture('withings', 'ok')
  await go(page, '/')
  await seen(page, '[data-home="week"]', 'home')
  await navigateInApp(page, '/sleep')
  await shows(wanted.last_day)
  if (Number(await page.locator('[data-asleep]').getAttribute('data-asleep')) !== wanted.asleep_s) throw new Error('the last night has another length')
  const month = await drawn('30 days')
  if (month.join() !== [wanted.bars['30'], wanted.loads].join()) throw new Error(`the chart drew ${month}, not ${wanted.bars['30']} nights and ${wanted.loads} loads`)
  const widths = await page.locator('[data-stage-bar]').evaluateAll((bars) => bars.map((bar) => bar.getBoundingClientRect().width))
  const whole = await page.locator('[data-stages] [role="img"]').evaluate((bar) => bar.getBoundingClientRect().width)
  if (widths.length !== 4 || widths.some((one) => one < 2) || Math.abs(widths.reduce((a, b) => a + b, 0) + 6 - whole) > 2) throw new Error(`the stages' bar: ${widths} of ${whole}`)
  if ((await page.locator('[data-facts="main"] [data-fact]').count()) !== 6) throw new Error('not every number of the night is there')
  if ((await page.locator('[data-compared]').count()) < 5) throw new Error('nothing is compared with the usual')
  const listed = async () => Number(await page.locator('[data-nights]').getAttribute('data-nights'))
  await seen(page, `[data-month="${wanted.months[0]}"]`, 'the newest month')
  if ((await listed()) !== wanted.listed) throw new Error(`the list has ${await listed()} days, not ${wanted.listed}`)
  if ((await page.locator('[data-month] [data-nap]').count()) !== wanted.naps) throw new Error('the naps of the month')
  await noSidewaysScroll(page, 'the sleep page')
  await shot(page, screens, size, 'sleep')
  await page.locator('[data-more-numbers] summary').click()
  await page.locator('[data-facts="more"] [data-fact]').first().waitFor()
  await page.locator('[data-how] summary').click()
  await noSidewaysScroll(page, 'the sleep page, unfolded')
  await shot(page, screens, size, 'sleep-unfolded')
  // The bar under the pointer says its numbers (drawn in the canvas: read by eye).
  const box = await page.locator(SLEEP_CHART).boundingBox()
  await page.locator(SLEEP_CHART).hover({ position: { x: box.width * 0.6, y: box.height * 0.3 } })
  await shotHere(page, screens, size, 'sleep-tooltip')
  await page.locator('[data-more-numbers] summary').click()
  await page.locator('[data-how] summary').click()
  for (const range of ['90', 'year']) {
    await page.locator(`[data-ranges] [data-choice="${range}"]`).click()
    await seen(page, `[data-sleep-page="${range}"]`, range)
    await page.waitForFunction((n) => Number(document.querySelector('[data-of="mat"][data-chart="ready"]')?.dataset.bars ?? n) !== n, range === '90' ? month[0] : wanted.bars['90'])
    const got = await drawn(range)
    if (range === '90' ? got[0] !== wanted.bars['90'] : got[0] < 10 || got[0] > 52) throw new Error(`the chart of ${range} drew ${got}`)
    await shot(page, screens, size, `sleep-${range}`)
  }
  await page.locator('[data-earlier]').click()
  await seen(page, `[data-month="${wanted.months[1]}"]`, 'the month before')
  if (new URL(page.url()).search !== `?range=year&month=${wanted.months[1]}`) throw new Error(`the month went to ${page.url()}`)
  await page.locator('[data-later]').click()
  await seen(page, `[data-month="${wanted.months[0]}"]`, 'back to the newest month')
  // Any month from the list, grouped by year: in the address, the page where it was, the focus kept for the next choice.
  const pick = page.locator('[data-month] select[name="month"]')
  if ((await pick.inputValue({ timeout: 5_000 })) !== wanted.months[0]) throw new Error('the list doesn\'t show the month')
  const offered = await attributes(page, '[data-month] select[name="month"] option', 'value')
  if (offered.join() !== wanted.months.join()) throw new Error(`the list offers ${offered}`)
  const years = await attributes(page, '[data-month] select[name="month"] optgroup', 'label')
  if (years.join() !== [...new Set(wanted.months.map((one) => one.slice(0, 4)))].join()) throw new Error(`the list has the years ${years}`)
  await pick.scrollIntoViewIfNeeded()
  await pick.focus()
  const [oldest, stood] = [wanted.months.at(-1), await page.evaluate(() => window.scrollY)]
  await pick.selectOption(oldest)
  await seen(page, `[data-month="${oldest}"]`, 'the oldest month')
  if (new URL(page.url()).search !== `?range=year&month=${oldest}`) throw new Error(`the list went to ${page.url()}`)
  if ((await page.evaluate(() => document.activeElement?.getAttribute('name'))) !== 'month') throw new Error('the list of months lost the focus')
  if ((await page.locator('[data-earlier]').count()) !== 0) throw new Error('something is earlier than the oldest month')
  const moved = Math.abs((await page.evaluate(() => window.scrollY)) - stood)
  if (moved > 2 && (await page.evaluate(() => window.scrollY + window.innerHeight < document.documentElement.scrollHeight - 2))) throw new Error(`the page moved by ${moved} px`)
  await noSidewaysScroll(page, 'the list of months')
  await page.emulateMedia({ colorScheme: 'dark' })
  await go(page, '/sleep')
  await drawn('dark')
  await shot(page, screens, size, 'sleep-dark')
  await page.emulateMedia({ colorScheme: 'light' })
  // Its card on Home, and the suggestion of it.
  const card = page.locator('[data-home-card="sleep"]')
  fixture('home-cards', 'swim,run,ride,walk_hike,strength,weight')
  await go(page, '/')
  await seen(page, '[data-suggestion="sleep"][data-suggestion-show="true"]', 'the suggestion of the sleep\'s card')
  await page.locator('[data-suggestion]').scrollIntoViewIfNeeded()
  await shotHere(page, screens, size, 'home-sleep-suggested')
  await page.locator('[data-suggestion-do]').click()
  await card.waitFor()
  await shotHere(page, screens, size, 'home-sleep-shown')
  fixture('home-cards', 'sleep')
  await unusualNight(page, size, screens, card)
  await noLastNight(page, size, screens, { wanted, shows, card })
  // A night that can't be opened: said here, on Home and in Settings.
  fixture('night-spoil')
  try {
    await go(page, '/sleep')
    await seen(page, '[data-sleep-unreadable="1"]', 'the night that can\'t be read')
    await shot(page, screens, size, 'sleep-unreadable')
    await go(page, '/settings')
    await page.locator('[data-withings-unreadable="1"]').getByText('1 night from Withings').waitFor()
  } finally {
    fixture('night-spoil')
  }
  // His first nights: nothing is usual yet, and the chart has room. One is in two parts, one is a nap.
  const first = (n) => new Date(Date.parse(wanted.today) - n * 864e5).toISOString().slice(0, 10)
  await page.route('**/api/v1/sleep', async (route) => {
    const answer = await route.fetch()
    const found = await answer.json()
    const day = { ...found.last.day, night: { ...found.last.day.night, parts: 2 },
      naps: [{ start: `${wanted.last_day}T14:05:00+01:00`, end: `${wanted.last_day}T14:50:00+01:00`, asleep_s: 2400, nap: true }] }
    await route.fulfill({ response: answer, json: { ...found, asleep_s: found.asleep_s.map((one, i) => i < 362 ? null : one ?? 25_000),
      months: [{ month: first(0).slice(0, 7), days: 3 }], last: { day, usual: Object.fromEntries(Object.keys(found.last.usual).map((key) => [key, null])),
        remark: { nights: 2, nights_needed: 20, far: null, hard_days: 0 } } } })
  })
  await page.route('**/api/v1/sleep/month?*', async (route) => {
    const answer = await route.fetch()
    const found = await answer.json()
    await route.fulfill({ response: answer, json: { ...found, days: found.days.slice(0, 3) } })
  })
  try {
    await go(page, '/sleep')
    await seen(page, '[data-no-usual]', 'that nothing is usual yet')
    await seen(page, '[data-parts="2"]', 'the night in two parts')
    if ((await page.locator('[data-compared]').count()) !== 0) throw new Error('compared with nothing')
    if ((await drawn('three nights'))[0] !== 3) throw new Error('three nights are not three bars')
    await noSidewaysScroll(page, 'the sleep page of the first nights')
    await shot(page, screens, size, 'sleep-first-nights')
  } finally {
    await page.unroute('**/api/v1/sleep')
    await page.unroute('**/api/v1/sleep/month?*')
  }
  // Every night stored, and none can be opened: that is said, not "no nights".
  fixture('scale-spoil', '0')
  try {
    await go(page, '/sleep')
    await seen(page, `[data-sleep-unreadable="${wanted.nights}"]`, 'that no night can be read')
    if ((await page.locator('[data-empty="sleep"], [data-last-night], [data-of="mat"]').count()) !== 0) throw new Error('something else is said of nights that can\'t be read')
    await shot(page, screens, size, 'sleep-unreadable-all')
  } finally {
    fixture('scale-spoil', '0')
  }
  fixture('withings', 'off')
  notes.push(`${size}: sleep: the last night, ${month[0]} nights and their loads drawn, ${wanted.months.length} months; last night asked for once by the open page and in by itself, on Home too`)
}

/** The line on what was unusual, on Sleep and on Home's card: a night far off after two hard days, one right in the middle,
 * and one with too few before it. The numbers it names are the ones that stand beside the night's. */
async function unusualNight(page, size, screens, card) {
  const plain = (text) => text.replaceAll('\u00a0', ' ').trim()
  const line = async (place, what) => {
    await place.locator('[data-remark]').waitFor()
    if ((await place.locator('[data-remark]').count()) !== 1) throw new Error(`more than one line on what was unusual, ${what}`)
    return plain(await place.locator('[data-remark]').innerText())
  }
  const both = async (name, wanted) => {
    await go(page, '/sleep')
    const said = await line(page.locator('[data-last-night]'), name)
    if (!wanted.test(said)) throw new Error(`the line of a night that is ${name}: "${said}"`)
    await noSidewaysScroll(page, `the sleep page, ${name}`)
    await shotHere(page, screens, size, `sleep-line-${name}`)
    const beside = plain(await page.locator('[data-compared="large"]').first().innerText())
    const heart = plain(await page.locator('[data-fact="heart_rate"]').innerText())
    await page.locator(`[data-night] a`).first().click()
    await seen(page, '[data-night-view]', 'a night\'s own view')
    if ((await page.locator('[data-remark]').count()) !== 0) throw new Error('a night\'s own view has the line')
    await go(page, '/')
    const home = await line(card, `${name}, on Home`)
    if (home !== said) throw new Error(`Home says "${home}", the page "${said}"`)
    await card.scrollIntoViewIfNeeded()
    await noSidewaysScroll(page, `Home, ${name}`)
    await shotHere(page, screens, size, `home-line-${name}`)
    return { said, beside, heart }
  }
  for (const [how, wanted] of [['odd', /^Unusual for you: slept 1 h 20 min less, heart rate 6 higher\.( Two hard days before it\.| A hard day before it\.)?$/], ['ordinary', /^Nothing unusual for you\.$/]]) {
    const before = fixture('night-as', how).trim().split('\n').at(-1)
    try {
      const { remark } = facts('sleep-facts')
      const { said, beside, heart } = await both(how, wanted)
      const hard = said.includes('Two hard days') ? 2 : said.includes('A hard day') ? 1 : 0
      if (hard !== remark.hard_days || (how === 'odd' && hard === 0)) throw new Error(`"${said}" after ${remark.hard_days} hard days`)
      if (how === 'odd' && !(beside === '1 h 20 min less than usual' && heart.includes('6 more than usual'))) throw new Error(`beside the numbers: "${beside}", "${heart}"`)
      if (how === 'ordinary' && beside !== 'as usual') throw new Error(`an ordinary night is "${beside}"`)
    } finally {
      fixture('night-as-before', before)
    }
  }
  fixture('nights-few', '12')
  try {
    const { remark } = facts('sleep-facts')
    if (remark.far !== null || remark.nights < 10 || remark.nights > 14) throw new Error(`${remark.nights} nights left`)
    await both('few', new RegExp(`^There are ${remark.nights} nights to compare this one with\\. From 20 on, this line says what was unusual for you\\.$`))
  } finally {
    fixture('nights-back')
  }
  notes.push(`${size}: the line on what was unusual: 80 minutes less and 6 beats more after hard days, nothing, and too few nights, the same on Sleep and on Home`)
}

/** Home's card says which night it shows: under the numbers when it is last night, else above the line on what was unusual,
 * which would read as if it were about last night. */
async function whichNight(card, isLastNight) {
  const says = card.locator('[data-sleep-situation]')
  if ((await says.count()) !== 1) throw new Error(`${await says.count()} texts on Home's card say which night it is`)
  const text = (await says.innerText()).trim()
  if (!(isLastNight ? /^Last night\./ : /^The night to .*\d/).test(text)) throw new Error(`Home's card says of its night: "${text}"`)
  const [which, line, numbers] = [await says.boundingBox(), await card.locator('[data-remark]').boundingBox(), await card.locator('[data-card-numbers]').boundingBox()]
  const order = isLastNight ? [line, numbers, which] : [which, line, numbers]
  if (!order.every((box, n) => n === 0 || box.y >= order[n - 1].y + order[n - 1].height)) throw new Error(`"${text}" stands in the wrong place on Home's card`)
}

/** Last night isn't there: in his morning the open page asks for it, once, and it comes in by itself; at any other time, and
 * with Withings not connected or not allowing it, a sentence says what is so. */
async function noLastNight(page, size, screens, { wanted, shows, card }) {
  let away = fixture('night-away').trim().split('\n').at(-1)
  const back = () => {
    if (away !== null) fixture('night-back', away)
    away = null
  }
  const LOOK = '/api/v1/sleep/look'
  try {
    for (const [state, situation] of [['ok', 'none'], ['off', 'not_connected'], ['no-sleep', 'refused']]) {
      fixture('withings', state)
      await go(page, '/sleep')
      const says = page.locator('[data-sleep-says]')
      await says.waitFor()
      const said = await says.getAttribute('data-sleep-says')
      // "ok" in his morning is the state the next part plays.
      if (said !== situation && !(state === 'ok' && said === 'waiting')) throw new Error(`with Withings ${state} the page says ${said}`)
      await shot(page, screens, size, `sleep-says-${situation}`)
      await go(page, '/')
      await card.waitFor()
      if (state === 'ok') await card.scrollIntoViewIfNeeded()
      if (state === 'ok') await shotHere(page, screens, size, 'home-sleep-none')
    }
    for (const state of ['no-nights', 'overdue']) {
      fixture('withings', state)
      await go(page, '/sleep')
      await seen(page, '[data-sleep-failing]', `that no nights come (${state})`)
    }
    await shot(page, screens, size, 'sleep-failing')
    // His morning, on Sleep and on Home.
    for (const [path, key, place] of [['/sleep', 'now', '[data-sleep-says="waiting"]'], ['/', 'sleep', '[data-sleep-situation="waiting"]']]) {
      fixture('withings', 'ok')
      if (away === null) away = fixture('night-away').trim().split('\n').at(-1)
      let running = false
      let refused = true
      let looked = 0
      const now = () => ({ situation: 'waiting', running, look: !running, failing: false })
      const asks = (url) => url.pathname === (path === '/' ? '/api/v1/home' : '/api/v1/sleep')
      await page.route(asks, async (route) => {
        const answer = await route.fetch()
        const found = await answer.json()
        await route.fulfill({ response: answer, json: found[key].situation === 'here' ? found : { ...found, [key]: now() } })
      })
      await page.route(`**${LOOK}`, async (route) => {
        looked += 1
        if (refused) return route.fulfill({ status: 502, contentType: 'text/html', body: '<!doctype html><title>502</title>' })
        running = true
        return route.fulfill({ json: now() })
      })
      expectedConsole = [/502/]
      expected = [{ status: 502, path: LOOK }]
      try {
        // A call that doesn't get through: the page stays as it is, says nothing of it, and doesn't ask on and on.
        const loads = documents(page)
        await go(page, path)
        await seen(page, place, 'that last night isn\'t here')
        await page.waitForTimeout(1_500)
        if (looked !== 1 || (await page.locator('[role="alert"]').count()) !== 0) throw new Error(`asked ${looked} times after a failure`)
        if (loads.length > 1) throw new Error('a call that failed loaded the page again')
        if (path === '/') await whichNight(card, false)
        if (path === '/') await card.scrollIntoViewIfNeeded()
        await (path === '/' ? shotHere : shot)(page, screens, size, path === '/' ? 'home-sleep-waiting' : 'sleep-waiting')
        refused = false
        await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange', { bubbles: true })))
        await until(() => looked === 2, 5_000, 'the page to ask for last night when he comes back')
        await page.locator(place).getByText(/asking Withings/i).waitFor()
        await (path === '/' ? shotHere : shot)(page, screens, size, path === '/' ? 'home-sleep-asking' : 'sleep-asking')
        back() // the worker has it: the page finds out by itself
        if (path === '/') await card.locator('[data-sleep-situation="here"], [data-sleep-situation="none"]').waitFor({ timeout: 15_000 })
        else await page.locator(`[data-last-night="${wanted.last_day}"]`).waitFor({ timeout: 15_000 })
        if (path !== '/') await shows(wanted.last_day)
        if (looked !== 2) throw new Error(`asked ${looked} times`)
        if (path === '/') await whichNight(card, true)
        if (path === '/') await shotHere(page, screens, size, 'home-sleep')
      } finally {
        await page.unroute(asks)
        await page.unroute(`**${LOOK}`)
        expected = []
        expectedConsole = []
      }
    }
  } finally {
    back()
  }
}

/** The Withings part of the Settings page (session 1.9). */
async function withingsSection(page, size, screens) {
  const section = page.locator('section[data-withings]')
  const scale = facts('weight-facts')
  const open = async (state, path = '/settings') => {
    fixture('withings', state)
    await go(page, path)
    await seen(page, `section[data-withings="${['off', 'kept'].includes(state) ? 'off' : 'connected'}"]`, `the Withings part, ${state}`)
  }
  const picture = async (name) => {
    await section.scrollIntoViewIfNeeded()
    if (screens) await section.screenshot({ path: join(screens, `${size}-withings-${name}.png`) })
  }
  // To Withings and back. Its sign-in page is answered here; the way back is the server's own address, and this
  // answer is a forged one: the server says "late", and Settings says it once.
  await open('off')
  await seen(page, '[data-withings-asks]', 'what the sign-in asks for')
  await picture('off')
  const asked = []
  const back = `${new URL(page.url()).origin}/withings/return?state=forged&code=made-up`
  await page.route('**/api/v1/withings/connect', (route) => route.fulfill({
    json: { url: 'https://account.withings.com/oauth2_user/authorize2?state=made-up' } }))
  await page.route('https://account.withings.com/**', (route) => {
    asked.push(new URL(route.request().url()).pathname)
    return route.fulfill({ contentType: 'text/html',
      body: `<!doctype html><title>Withings</title><a id="yes" href="${back.replace('&', '&amp;')}">Allow</a>` })
  })
  try {
    await page.locator('[data-withings-connect]').click()
    await page.waitForURL('https://account.withings.com/**')
    await page.locator('#yes').click()
    await seen(page, '[data-withings-ending="late"]', 'the forged answer said')
  } finally {
    await page.unroute('**/api/v1/withings/connect')
    await page.unroute('https://account.withings.com/**')
  }
  if (asked.join() !== '/oauth2_user/authorize2') throw new Error(`asked at Withings: ${asked}`)
  await page.waitForFunction(() => window.location.search === '')
  if (new URL(page.url()).pathname !== '/settings') throw new Error(`back at ${page.url()}`)
  await picture('late')
  await go(page, '/settings?withings=<b>x</b>')
  await seen(page, 'section[data-withings="off"]', 'Settings with a word it does not know')
  if ((await page.locator('[data-withings-ending]').count()) !== 0) throw new Error('a word it does not know was said')
  // Connected: how it goes.
  await open('running', '/settings?withings=connected')
  await seen(page, '[data-withings-ending="connected"]', 'the good ending')
  if (!(await page.locator('[data-withings-run]').isDisabled())) throw new Error('"Fetch now" can be pressed while a fetch runs')
  await picture('running')
  fixture('withings', 'ok') // the worker is done: the page finds out by itself
  await page.locator('[data-withings-last]').getByText('Weights: 2 new, 1 corrected. Nights: 1 new. 1 measurement was left out').waitFor({ timeout: 15_000 })
  if ((await page.locator('[data-withings-ending]').count()) !== 0) throw new Error('the news of the sign-in stayed')
  await picture('ok')
  await noSidewaysScroll(page, 'the settings with Withings')
  // An answer that came twice, next to a connection that works.
  await open('ok', '/settings?withings=late')
  await page.locator('[data-withings-ending="late"]').getByText('you are still connected').waitFor()
  if ((await section.innerText()).includes('Not connected')) throw new Error('"Not connected" next to a connection that works')
  await picture('late-connected')
  for (const [state, code] of [['waiting', 'rate_limited'], ['refused', 'token_rejected']]) {
    await open(state)
    await seen(page, `[data-withings-trouble="${code}"]`, `the trouble ${code}`)
    const said = await page.locator('[data-withings-last]').innerText()
    if (!/Last fetched .+\. Last tried .+\./.test(said)) throw new Error(`a try that failed: "${said}"`)
    await picture(state)
  }
  if ((await section.innerText()).includes('Connected.')) throw new Error('"Connected" next to a login that is over')
  if ((await page.locator('[data-withings-connect]').innerText()) !== 'Connect again') throw new Error('a login that is over offers no new sign-in')
  // Only the weights allowed: said, with the way to change it, and it goes on working.
  await open('no-sleep')
  await seen(page, '[data-withings-no-sleep]', 'that sleep was not allowed')
  await seen(page, '[data-withings-connect]', 'a new sign-in for it')
  await seen(page, '[data-withings-run]:not([disabled])', '"Fetch now" all the same')
  await picture('no-sleep')
  // The weights come and the nights don't: the connection works, and what is wrong is said.
  await open('no-nights')
  await seen(page, '[data-withings-nights-trouble="http_error"]', 'that the nights did not come')
  await page.locator('[data-withings-last]').getByText('Weights: 1 new.').waitFor()
  if ((await page.locator('[data-withings-connect]').count()) !== 0) throw new Error('a new sign-in is offered, and would change nothing')
  await picture('no-nights')
  await open('refused')
  // Disconnect: the weights stay unless he says so (this check only looks: the weights are the other steps').
  await page.locator('[data-withings-disconnect]').click()
  const keep = page.locator('[data-keep="yes"]')
  await keep.waitFor()
  if ((await keep.getAttribute('aria-checked')) !== 'true') throw new Error('keeping the weights is not what is chosen first')
  await shotHere(page, screens, size, 'withings-disconnect')
  await page.locator('[data-withings-forget]').click()
  await seen(page, '[data-withings-kept]', 'disconnected, the weights kept')
  // This connection has no login's file, so Withings can't be told (and the check's server asks nobody).
  await seen(page, '[data-withings-told="not_told"]', 'that Withings was not told')
  if ((await page.locator('[data-withings-ending]').count()) !== 0) throw new Error('the sign-in is still news after a disconnect')
  if (JSON.stringify(facts('weight-facts')) !== JSON.stringify(scale)) throw new Error('a disconnect that keeps the weights changed them')
  await picture('kept')
  // Fetches that stopped without a word: the last one ended well, two days ago.
  await open('overdue')
  await page.locator('[data-withings-last]').getByText('It should have fetched again since then').waitFor()
  await picture('overdue')
  // Home says that it doesn't work, and leads here; nothing when it does.
  for (const state of ['overdue', 'refused']) {
    fixture('withings', state)
    await go(page, '/')
    await page.locator('[data-note="withings"] a[href="/settings"]').waitFor()
  }
  await shot(page, screens, size, 'home-withings-note')
  await unreadableWeights(page, size, screens, picture)
  fixture('withings', 'off')
}

/** Weights of the scale that are stored and can't be opened: said on Weight, on Home and in Settings, with what to do. */
async function unreadableWeights(page, size, screens, picture) {
  const said = page.locator('[data-withings-unreadable]')
  const spoilt = async (count, wanted, button) => {
    fixture('scale-spoil', String(count))
    try {
      fixture('withings', 'ok')
      await go(page, '/settings')
      await said.getByText(wanted).waitFor()
      await seen(page, `[data-withings-${button}]`, `${button} with ${count} unreadable`)
      await picture(`unreadable-${count === 0 ? 'all' : count}`)
      await go(page, '/weight?range=all')
      const number = Number(await page.locator('[data-weight-unreadable]').getAttribute('data-weight-unreadable'))
      if (count === 0 ? number < 10 : number !== count) throw new Error(`the weight page says ${number} can't be read`)
      await noSidewaysScroll(page, 'the weight page with unreadable weights')
      await shot(page, screens, size, `weight-unreadable-${count === 0 ? 'all' : count}`)
      await go(page, '/')
      await page.locator('[data-note="withings"] a[href="/settings"]').waitFor()
    } finally {
      fixture('scale-spoil', String(count))
    }
  }
  await spoilt(1, 'The next fetch puts that right.', 'run')
  await spoilt(0, 'Connect Withings again and they are fetched again.', 'connect')
  await go(page, '/weight')
  await seen(page, '[data-last]', 'the weights, right again')
  if ((await page.locator('[data-weight-unreadable]').count()) !== 0) throw new Error('unreadable weights were said without one')
  // No key on the server at all: said, and nothing offered that can't work.
  await page.route('**/api/v1/withings', async (route) => {
    const answer = await route.fetch()
    const found = await answer.json()
    await route.fulfill({ response: answer, json: { ...found, has_storage_key: false, unreadable: found.scale_weights, unreadable_nights: found.nights, result: 'no_storage_key' } })
  })
  try {
    await go(page, '/settings')
    await seen(page, '[data-withings-no-storage-key]', 'the missing encryption key')
    if ((await page.locator('[data-withings-connect], [data-withings-run], [data-withings-unreadable], [data-withings-trouble]').count()) !== 0) {
      throw new Error('without a key, something else is offered or said')
    }
    await noSidewaysScroll(page, 'the settings without an encryption key')
    await picture('no-storage-key')
  } finally {
    await page.unroute('**/api/v1/withings')
  }
}

function facts(mode) {
  return JSON.parse(fixture(mode).trim().split('\n').at(-1))
}

/** Page fixes, S5: the list by year, its first and last page (two workouts moved back a year for it). */
async function workoutYears(page, size, screens) {
  const moved = JSON.parse(fixture('heatmap-lastyear').trim().split('\n').at(-1))
  try {
    fixture('clear')
    await go(page, '/workouts')
    await seen(page, '[data-workouts-page="1"]', 'the list')
    const total = Number(await page.locator('[data-workouts-total]').getAttribute('data-workouts-total', { timeout: 5_000 }))
    const pages = Math.ceil(total / PAGE_SIZE)
    const year = page.locator('select[name="year"]')
    const offered = await attributes(page, 'select[name="year"] option', 'value')
    if (offered[0] !== '' || !offered.includes(String(moved.year)) || new Set(offered).size !== offered.length) {
      throw new Error(`the year picker offers ${offered.join(', ')}`)
    }
    // The last page, then the first one.
    await page.locator('[data-page-end="last"]').click()
    await seen(page, `[data-workouts-page="${pages}"]`, 'the last page')
    if (new URL(page.url()).search !== `?page=${pages}`) throw new Error(`"last" went to ${page.url()}`)
    const rows = await page.locator('[data-workout]').count()
    if (rows !== total - (pages - 1) * PAGE_SIZE) throw new Error(`the last page has ${rows} rows of ${total}`)
    for (const id of moved.moved) await page.locator(`[data-workout="${id}"]`).waitFor()
    if ((await page.locator('a[data-page-end="last"]').count()) !== 0) throw new Error('the last page links to a last page')
    await noSidewaysScroll(page, 'the last page')
    await shot(page, screens, size, 'workouts-last-page')
    await page.locator('[data-page-end="first"]').click()
    await seen(page, '[data-workouts-page="1"]', 'the first page')
    if (new URL(page.url()).search !== '') throw new Error(`"first" went to ${page.url()}`)
    // A year from the picker: in the address, only its workouts; then all of them again.
    await year.selectOption(String(moved.year))
    await seen(page, `[data-workouts-year="${moved.year}"] [data-workout]`, 'the year\'s workouts')
    if (new URL(page.url()).search !== `?year=${moved.year}`) throw new Error(`the year went to ${page.url()}`)
    const listed = (await attributes(page, '[data-workout]', 'data-workout')).map(Number).sort((a, b) => a - b)
    if (listed.join() !== [...moved.moved].sort((a, b) => a - b).join()) throw new Error(`the year lists ${listed}`)
    await shot(page, screens, size, 'workouts-year')
    // Another year with a second page: in January the newest one has a few workouts only.
    let other = null
    for (const value of offered.filter((one) => one !== '' && one !== String(moved.year))) {
      await year.selectOption(value)
      await seen(page, `[data-workouts-year="${value}"] [data-workout]`, 'another year\'s workouts')
      if ((await page.getByRole('link', { name: 'Next page' }).count()) > 0) {
        other = value
        break
      }
    }
    if (other === null) throw new Error('no other year has a second page')
    const next = await page.getByRole('link', { name: 'Next page' }).getAttribute('href')
    if (next !== `/workouts?year=${other}&page=2`) throw new Error(`a year's "next" links to ${next}`)
    await year.selectOption('')
    await seen(page, '[data-workouts-year="all"]', 'all years again')
    if (new URL(page.url()).search !== '') throw new Error(`"All years" went to ${page.url()}`)
    // A year without workouts, from the address: said, with a way back.
    await go(page, '/workouts?year=1990')
    await seen(page, '[data-empty="filter"] a[href="/workouts"]', 'a year without workouts said')
    notes.push(`${size}: the list by year: ${total} workouts on ${pages} pages, ${listed.length} in ${moved.year}`)
  } finally {
    fixture('heatmap-restore', ...moved.moved)
  }
}

/** Page fixes, S5: the calendar's month and year choices (two workouts moved back a year for it). */
async function calendarChoices(page, size, screens) {
  const moved = JSON.parse(fixture('heatmap-lastyear').trim().split('\n').at(-1))
  try {
    await go(page, '/calendar')
    await seen(page, '[data-calendar]', 'the calendar')
    const now = await page.locator('[data-calendar]').getAttribute('data-calendar')
    const month = page.locator('select[name="month"]')
    const year = page.locator('select[name="year"]')
    if ((await month.inputValue({ timeout: 5_000 })) !== String(Number(now.slice(5)))) throw new Error('the month choice doesn\'t show the month')
    const years = await attributes(page, 'select[name="year"] option', 'value')
    if (!years.includes(String(moved.year)) || !years.includes(now.slice(0, 4))) throw new Error(`the year choice offers ${years}`)
    // The year, then the month: each in the address, the focus kept for the next choice.
    await year.focus()
    await year.selectOption(String(moved.year))
    await seen(page, `[data-calendar="${moved.year}-${now.slice(5)}"]`, 'the same month of the other year')
    if ((await page.evaluate(() => document.activeElement?.getAttribute('name'))) !== 'year') throw new Error('the year choice lost the focus')
    // The longest month name fits its box.
    await month.selectOption('9')
    await seen(page, `[data-calendar="${moved.year}-09"]`, 'September')
    const room = await month.evaluate((box) => {
      const style = getComputedStyle(box)
      const pen = document.createElement('canvas').getContext('2d')
      pen.font = style.font
      return box.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - pen.measureText('September').width
    })
    if (room < 0) throw new Error(`"September" is cut off in the month choice (${room.toFixed(1)} px)`)
    // February: no workouts there, and it opens all the same.
    await month.selectOption('2')
    await seen(page, `[data-calendar="${moved.year}-02"]`, 'a month without workouts')
    if (new URL(page.url()).search !== `?month=${moved.year}-02`) throw new Error(`the month went to ${page.url()}`)
    if ((await page.locator('[data-entry]').count()) !== 0) throw new Error('a month without workouts lists some')
    await noSidewaysScroll(page, 'the calendar\'s choices')
    await shot(page, screens, size, 'calendar-choices')
    await page.locator('[data-month-nav="next"]').click()
    await seen(page, `[data-calendar="${moved.year}-03"]`, 'the next month')
    if ((await month.inputValue()) !== '3') throw new Error('the month choice didn\'t follow "next month"')
  } finally {
    fixture('heatmap-restore', ...moved.moved)
  }
}

/** When the athlete's own answer fails, the totals can't be asked for: they say so (the workouts' records stay). */
async function totalsWithoutADay(page) {
  const broken = (route) => unlessPassedOn(route.fulfill({ status: 500, json: { code: 'internal_error' } }))
  expected = [{ status: 500, path: '/api/v1/me' }]
  await page.route('**/api/v1/me', broken)
  try {
    await go(page, '/records')
    await page.locator('[data-totals]').getByRole('alert').first().waitFor()
  } finally {
    await page.unroute('**/api/v1/me', broken)
    expected = []
  }
  await go(page, '/records')
  await page.waitForFunction(() => document.querySelectorAll('[data-totals] [data-total]').length > 0)
}

/** Page fixes, S5: the totals paged back to the first workout's week, 12 at a time, no week twice or left out. */
async function totalsBack(page, size, screens) {
  fixture('clear')
  const answer = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/v1/me')
  await go(page, '/records?period=week')
  const first = (await (await answer).json()).first_workout_day
  const table = (back) => seen(page, `[data-totals-back="${back}"]`, `page ${back} of the weeks`)
  const settled = async (back) => {
    await table(back)
    await page.waitForFunction(() => document.querySelectorAll('[data-totals="week"] [data-total]').length > 0)
    await page.waitForLoadState('networkidle')
    return attributes(page, '[data-totals="week"] [data-total]', 'data-total') // newest first
  }
  let weeks = await settled(0)
  if ((await page.locator('a[data-totals-page="later"]').count()) !== 0) throw new Error('the newest weeks offer later ones')
  let back = 0
  while ((await page.locator('a[data-totals-page="earlier"]').count()) === 1) {
    if (back > 20) throw new Error('"Earlier" never ends')
    const oldest = weeks.at(-1)
    await page.locator('a[data-totals-page="earlier"]').click()
    back += 1
    await page.waitForFunction((was) => {
      const rows = [...document.querySelectorAll('[data-totals="week"] [data-total]')].map((row) => row.getAttribute('data-total'))
      return rows.length > 0 && rows[0] < was
    }, oldest, { timeout: 20_000 })
    weeks = await settled(back)
    if (daysAfter(weeks[0], 7) !== oldest) throw new Error(`the weeks before ${oldest} start at ${weeks[0]}`)
    if (weeks.length !== 12) throw new Error(`a page of ${weeks.length} weeks`)
    if (new URL(page.url()).searchParams.get('back') !== String(back)) throw new Error(`"Earlier" went to ${page.url()}`)
  }
  if (back === 0 || weeks.at(-1) > first || daysAfter(weeks[0], 6) < first) {
    throw new Error(`the last page (${back}) is ${weeks.at(-1)} to ${weeks[0]}, the first workout on ${first}`)
  }
  await noSidewaysScroll(page, 'the totals paged back')
  await page.locator('[data-totals-back]').scrollIntoViewIfNeeded()
  await shotHere(page, screens, size, 'records-weeks-back')
  // Another period starts at the newest again; the years have no pages.
  await page.locator('[data-periods] [data-choice="month"]').click()
  await seen(page, '[data-totals="month"] [data-totals-rows]', 'the months')
  if (new URL(page.url()).searchParams.has('back')) throw new Error('the months start paged back')
  await page.locator('[data-periods] [data-choice="year"]').click()
  await seen(page, '[data-totals="year"] [data-totals-rows]', 'the years')
  if ((await page.locator('[data-totals-page]').count()) !== 0) throw new Error('the years have pages')
  notes.push(`${size}: the weeks paged back ${back} times, to the first workout's`)
}

/** Page fixes, C1: a run left out of the records stays listed when its sport is chosen, with "Put back". */
async function leftOutRun(page, size, screens) {
  fixture('clear')
  await openWorkout(page, extras.run)
  await workoutSettled(page, extras.run)
  await chartReady(page)
  await page.locator('[data-left-out-switch]').click()
  await seen(page, '[data-records-choice="left_out"]', 'the run left out')
  fixture('work')
  try {
    await go(page, '/records?sport=run')
    await seen(page, '[data-records-of="run:all"]', 'the run\'s records')
    await unfold(page, `[data-left-out="${extras.run}"]`)
    await seen(page, `[data-left-out="${extras.run}"] [data-put-back]`, 'the left-out run listed with its sport')
    if ((await page.locator('[data-check-workout]').count()) !== 0) throw new Error('the run\'s records list swims to check')
    // The counts behind the picker name it; the streaks are every sport's, and say so.
    const fold = await page.locator('[data-left-out-fold] summary').innerText()
    if (!fold.includes('Only Run: 1 workout left out')) throw new Error(`the left-out runs' line reads "${fold}"`)
    if ((await page.locator('#streaks-heading').innerText()) !== 'Streaks, all sports') throw new Error('the streaks don\'t say that they are every sport\'s')
    await shot(page, screens, size, 'records-left-out-run')
    await go(page, '/records?sport=ride')
    await seen(page, '[data-records-of="ride:all"]', 'the ride\'s records')
    if ((await page.locator('[data-left-out]').count()) !== 0) throw new Error('the ride\'s records list the left-out run')
    await go(page, '/records?sport=run')
    await unfold(page, `[data-left-out="${extras.run}"]`)
    await page.locator(`[data-left-out="${extras.run}"] [data-put-back]`).click()
    await seen(page, `[data-left-out="${extras.run}"]`, 'the run put back', { state: 'detached' })
  } finally {
    fixture('work')
  }
}

/** The switch "Not training": a boat trip marked by the keyboard (its load "not counted", in no record, "Leave out of
 * records" gone with it, the focus where it was), its badge on the list, the calendar and Home beside numbers that
 * leave it out, a save that fails, and taken back: its page as it was. */
async function notTraining(page, size, screens) {
  const id = extras.boat
  const load = async () => (await page.locator('[data-workout-numbers] [data-stat="load"] dd').first().innerText()).trim()
  const toggle = page.locator('[data-not-training-switch]')
  const onSwitch = () => page.evaluate(() => document.activeElement?.hasAttribute('data-not-training-switch') === true)
  const focused = async (what) => { if (!(await onSwitch())) throw new Error(`${what}: the focus left the switch`) }
  const press = async () => { await toggle.focus(); await page.keyboard.press('Space') }
  fixture('clear')
  await openWorkout(page, id)
  await workoutSettled(page, id)
  await chartReady(page)
  const before = await load()
  if (!/^\d+$/.test(before) || before === '0') throw new Error(`the boat trip's load is ${before}`)
  await seen(page, '[data-load-method]', 'where its load comes from')
  await seen(page, '[data-left-out-switch]', '"Leave out of records" beside it')
  if ((await page.locator('[data-not-training-badge]').count()) !== 0) throw new Error('it is marked already')
  await page.locator('[data-not-training]').scrollIntoViewIfNeeded()
  await shotHere(page, screens, size, 'not-training-off')
  // Refused, then no answer: it says so, and stands as stored.
  const save = (url) => url.pathname === `/api/v1/workouts/${id}/not-training`
  expected = [{ status: 409, path: `/api/v1/workouts/${id}/not-training` }]
  await page.route(save, (route) => route.fulfill({ status: 409, contentType: 'application/json', body: '{"code":"busy"}' }))
  try {
    await press()
    await seen(page, '[data-not-training] [role="alert"]', 'the refused save said')
  } finally {
    await page.unroute(save)
    expected = []
  }
  if ((await toggle.getAttribute('aria-checked')) !== 'false') throw new Error('a refused save left the switch on')
  await focused('refused')
  await saveThatFails(page, 'unreachable', press, async () => (await toggle.getAttribute('aria-checked')) === 'false', 'the switch')
  // Marked, by the keyboard.
  await press()
  await seen(page, '[data-not-training="true"] [data-not-training-note] p', 'the page saying it counts for nothing')
  if ((await toggle.getAttribute('aria-checked')) !== 'true') throw new Error('the switch is off for a marked workout')
  await focused('marked')
  if ((await load()) !== 'not counted') throw new Error(`its load reads ${await load()}`)
  await seen(page, '[data-not-training-badge]', 'its badge')
  for (const gone of ['[data-load-method]', '[data-left-out-switch]']) await seen(page, gone, `${gone} to go`, { state: 'detached' })
  await seen(page, '[data-freshness="pending"]', 'the numbers said to be on their way')
  fixture('work')
  await seen(page, '[data-freshness]', 'the notice to go', { state: 'detached' })
  await seen(page, '[data-records] [data-record]', 'its record badges to go', { state: 'detached' })
  await noSidewaysScroll(page, 'a workout marked Not training')
  await page.locator('[data-not-training]').scrollIntoViewIfNeeded()
  await shotHere(page, screens, size, 'not-training-on')
  await page.evaluate(() => window.scrollTo(0, 0))
  await shotHere(page, screens, size, 'not-training-top')
  // The calendar: the one marked by the made-up athlete, on its day, and its week that doesn't count it.
  const day = extras.boat_marked_day
  await go(page, `/calendar?month=${day.slice(0, 7)}`)
  await seen(page, `[data-calendar="${day.slice(0, 7)}"]`, 'the month of the marked trip')
  if (size === 'desktop') {
    await seen(page, `[data-entry="${extras.boat_marked}"][data-entry-not-training]`, 'the marked trip in its cell')
    const title = await page.locator(`[data-entry="${extras.boat_marked}"]`).getAttribute('title')
    if (!title.endsWith(', not training)')) throw new Error(`its cell's title says ${title}`)
    const cell = await page.locator(`[data-entry="${extras.boat_marked}"]`).innerText()
    if (!cell.includes('not training')) throw new Error(`its cell says ${cell}`)
    await seen(page, '[data-week-not-training="1"]:visible', 'the week that leaves it out')
  } else {
    await page.locator(`[data-day="${day}"]:visible`).click()
    await seen(page, `[data-day-panel="${day}"] [data-panel-workout="${extras.boat_marked}"] [data-not-training-badge]`, 'its badge in the day\'s list')
    await seen(page, `[data-day-panel="${day}"] [data-week-not-training="1"]`, 'the week that leaves it out')
  }
  await noSidewaysScroll(page, 'the calendar with a marked workout')
  await shot(page, screens, size, 'not-training-calendar')
  // Home and the list: one of the latest marked.
  await go(page, '/')
  await seen(page, '[data-home="latest"] [data-workout]', 'the latest workouts')
  const latest = await page.locator('[data-home="latest"] [data-workout]:not([data-pending])').first().getAttribute('data-workout')
  const weekSays = () => page.locator('[data-home="week"] [data-stat="workouts"] dd').first().innerText()
  const thisWeek = Number(await weekSays())
  await openWorkout(page, latest)
  await workoutSettled(page, latest)
  await page.locator('[data-not-training-switch]').click()
  await seen(page, '[data-not-training="true"] [data-not-training-note] p', 'the latest one marked')
  fixture('work')
  try {
    await go(page, '/')
    await seen(page, `[data-home="latest"] [data-workout="${latest}"] [data-not-training-badge]`, 'its badge on Home')
    const row = (await page.locator(`[data-home="latest"] [data-workout="${latest}"]`).innerText()).replace(/\s+/g, ' ')
    if (!row.includes('not counted')) throw new Error(`its row on Home reads ${row}`)
    if ((await page.locator('[data-week-not-training]').count()) === 1) {
      if (Number(await weekSays()) !== thisWeek - 1) throw new Error('this week still counts it')
      notes.push(`${size}: Home's week leaves out the one marked`)
    } else if (Number(await weekSays()) !== thisWeek) throw new Error('this week changed for a workout of another')
    await noSidewaysScroll(page, 'home with a marked workout')
    await shot(page, screens, size, 'not-training-home')
    await go(page, '/workouts')
    await seen(page, `[data-workout="${latest}"] [data-not-training-badge]`, 'its badge on the list')
    await noSidewaysScroll(page, 'the list with a marked workout')
    await shot(page, screens, size, 'not-training-list')
    // Taken back, both.
    for (const one of [latest, id]) {
      await openWorkout(page, one)
      await workoutSettled(page, one)
      await page.locator('[data-not-training-switch]').click()
      await seen(page, '[data-not-training="false"] [data-not-training-note]:has-text("counts again")', 'the page saying it counts again')
      fixture('work')
      await seen(page, '[data-freshness]', 'the notice to go', { state: 'detached' })
      await seen(page, '[data-load-method]', 'where its load comes from again')
    }
    if ((await load()) !== before) throw new Error(`its load was ${before}, and is ${await load()} after it was taken back`)
    await seen(page, '[data-left-out-switch]', '"Leave out of records" back')
    await chartReady(page)
  } finally {
    fixture('work')
  }
}

/** Opens a workout's page and waits until its route has answered: the route's state ("route", "none",
 * "pending"). */
async function openWorkout(page, id) {
  await go(page, `/workouts/${id}`)
  const article = page.locator(`[data-workout-page="${id}"]`)
  await page.locator(`[data-workout-page="${id}"]:not([data-route-state="loading"])`).waitFor({ timeout: 20_000 })
  return article.getAttribute('data-route-state')
}

const SPEED_RGB = [37, 99, 235] // the pace line's colour (chart/WorkoutCharts.tsx: blue-600)

/** How many pixels of the workout's charts have the colour `rgb` (a channel's line). */
async function chartPixels(page, rgb) {
  return page.evaluate((colour) => {
    let count = 0
    for (const canvas of document.querySelectorAll('[data-charts] [data-chart] canvas')) {
      const context = canvas.getContext('2d')
      if (context === null || canvas.width === 0) continue
      const { data } = context.getImageData(0, 0, canvas.width, canvas.height)
      for (let i = 0; i < data.length; i += 4) {
        if (data[i + 3] > 200 && Math.abs(data[i] - colour[0]) < 10 && Math.abs(data[i + 1] - colour[1]) < 10
          && Math.abs(data[i + 2] - colour[2]) < 10) count += 1
      }
    }
    return count
  }, rgb)
}

/** Seconds as the pages write them: m:ss (the made-up swim is under an hour). */
function clock(seconds) {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

/** What a pool swim's entry with both clocks reads (src/records.ts, clocksValue). */
function bothClocks(effort) {
  const [swim, race] = extras.lengths_answers[effort]
  return `swim time ${clock(swim)}; race clock ${clock(race)}`
}

/** Swim records fix, part 1: the pool swim worked out from its lengths (scripts/browser_fixture.py,
 * lengths-swim). No route and no map; a distance among its numbers and "from lengths" (whole) in what the file
 * said; its badges with both clocks; a pace chart that is drawn (its line counted on the canvas), with the pointer
 * on a rest at the wall (the speed is 0 there: no pace) and with distance on the x axis. */
async function lengthsSwim(page, size, screens) {
  const id = extras.lengths
  const name = 'workout-lengths-swim'
  if ((await openWorkout(page, id)) !== 'none') throw new Error(`${name}: the route isn't "none"`)
  if ((await page.locator('[data-map], [data-route]').count()) !== 0) throw new Error(`${name}: a map is shown`)
  const article = page.locator(`[data-workout-page="${id}"]`)
  const text = async (selector) => (await article.locator(selector).first().innerText()).replace(/\s+/g, ' ')
  const distance = await text('[data-workout-numbers] [data-stat="distance"]')
  if (!distance.includes('1.50 km')) throw new Error(`${name}: its distance reads ${JSON.stringify(distance)}`)
  // Each of these is looked at, and all that is wrong is said at once.
  const wrong = []
  // Its moving time is swim time (the rests at the wall left out: the fix round's item 12), and so is its pace:
  // the swim is exactly 1500 m, so its moving time is the 1500 m swim time (20:28), and 1500 m in 20:28 is
  // 1:22 /100 m (with the rests in, 23:43, it read 1:35).
  const moving = await text('[data-workout-numbers] [data-stat="moving"]')
  const swum = clock(extras.lengths_answers['distance:1500m'][0])
  if (!moving.includes(swum)) wrong.push(`its moving time reads ${JSON.stringify(moving)}, not ${swum}`)
  const rate = await text('[data-workout-numbers] [data-stat="rate"]')
  if (!rate.includes('1:22 /100 m')) wrong.push(`its pace reads ${JSON.stringify(rate)}, not 1:22 /100 m`)
  await unfold(page, '[data-as-recorded]')
  const recorded = await text('[data-as-recorded]')
  // Whole, also on the phone: the cells of that table cut a long value off (the review's page item: "1.50 km, the
  // lengths c..." was cut, and the element's own text hid it from this check).
  const cells = await article.locator('[data-as-recorded] dd').evaluateAll((found) => found
    .filter((cell) => cell.textContent.includes('lengths'))
    .map((cell) => ({ text: cell.textContent, wide: cell.scrollWidth, room: cell.clientWidth })))
  if (cells.length !== 1) wrong.push(`${cells.length} cells of "as recorded" name the lengths`)
  else if (cells[0].wide > cells[0].room) {
    wrong.push(`the distance in "as recorded" is cut off (${JSON.stringify(cells[0].text)}: ${cells[0].wide} px in ${cells[0].room} px)`)
  }
  if (!recorded.includes('1.50 km, from lengths')) wrong.push(`"as recorded" reads ${JSON.stringify(recorded)}`)
  // Elapsed and timer time in "as recorded" stay the file's own: the rests in.
  const own = clock(extras.lengths_elapsed_s)
  if (!recorded.includes(`Elapsed time ${own}`) || !recorded.includes(`Timer time ${own}`)) {
    wrong.push(`"as recorded" doesn't give the file's own elapsed and timer time (${own}): ${JSON.stringify(recorded)}`)
  }
  if (wrong.length > 0) throw new Error(`${name}: ${wrong.join('; ')}`)
  for (const effort of Object.keys(extras.lengths_answers)) {
    const badge = await text(`[data-records] [data-record="${effort}"]`)
    if (!badge.includes(bothClocks(effort))) throw new Error(`${name}: the badge of ${effort} reads ${JSON.stringify(badge)}`)
  }
  // The charts: pace (from the lengths) and heart rate, in buckets wider than a second (a bucket at a rest's edge
  // holds some swimming and some standing).
  const chart = await chartReady(page)
  const channels = (await chart.getAttribute('data-channels')).split(',')
  if (!channels.includes('speed')) throw new Error(`${name}: its charts are ${channels}: no pace`)
  const bucket = Number(await chart.getAttribute('data-bucket-s'))
  if (!(bucket > 1)) throw new Error(`${name}: its chart's buckets are ${bucket} s: too short a swim to show a bucket at a rest's edge`)
  const drawn = await chartPixels(page, SPEED_RGB)
  if (drawn < 150) throw new Error(`${name}: the pace line is not drawn (${drawn} pixels of its colour)`)
  notes.push(`${size}: the pool swim with lengths: ${distance}; a pace line of ${drawn} pixels, buckets of ${bucket} s`)
  await noSidewaysScroll(page, name)
  await shot(page, screens, size, name)
  // The pointer in the middle of the first rest at the wall: the tooltip (drawn in the canvas) is in the
  // screenshot, for the eye; the policy and the console are watched as everywhere.
  const [from, to] = extras.lengths_rests_s[0]
  await chart.scrollIntoViewIfNeeded()
  let box = await chart.boundingBox()
  if (box === null) throw new Error(`${name}: the chart is not on the page`)
  // The plot is 56 px from the left and 16 px from the right of its box (chart/WorkoutCharts.tsx, grid).
  const x = box.x + 56 + (box.width - 72) * ((from + to) / 2 / extras.lengths_elapsed_s)
  await page.mouse.move(x, box.y + 70)
  await page.waitForTimeout(500) // the tooltip drawn
  if (screens) await page.screenshot({ path: join(screens, `${size}-${name}-rest-hover.png`), fullPage: true }) // not scrolled
  await chart.scrollIntoViewIfNeeded()
  box = await chart.boundingBox()
  await page.mouse.move(box.x + box.width * 0.7, box.y - 80) // off the chart
  // Distance on the x axis: a rest adds no metres.
  await page.locator('[data-axis-button="distance"]').click()
  await page.locator('[data-charts] [data-chart="ready"][data-axis="distance"]').waitFor({ timeout: 20_000 })
  const byDistance = await chartPixels(page, SPEED_RGB)
  if (byDistance < 150) throw new Error(`${name}: by distance, the pace line is not drawn (${byDistance} pixels of its colour)`)
  await shot(page, screens, size, `${name}-distance`)
}

/** Step 7b: the workout page of each kind of workout, and a route that appears by itself. */
async function workoutPages(page, size, screens) {
  // A run with its line: the map drawn, nothing cut; its cleaned numbers.
  if ((await openWorkout(page, extras.run)) !== 'route') throw new Error('the run has no route')
  let drawn = await mapDrawn(page)
  if (!(drawn.route > 0) || drawn.cut !== 0) throw new Error(`the run's map drew ${JSON.stringify(drawn)}`)
  await northArrow(page, `[data-workout-page="${extras.run}"]`, size, 'a workout\'s map')
  await page.locator('[data-workout-numbers] [data-stat="distance"]').waitFor()
  await noSidewaysScroll(page, 'a workout')
  await shot(page, screens, size, 'workout-run')
  await runCharts(page, size, screens)
  // The run with a car drive: the drive is drawn, in its own layer, dimmed.
  if ((await openWorkout(page, extras.car)) !== 'route') throw new Error('the car drive has no route')
  drawn = await mapDrawn(page)
  if (!(drawn.route > 0) || !(drawn.cut > 0) || !(drawn.cutOpacity < 1)) {
    throw new Error(`the car drive's map drew ${JSON.stringify(drawn)}: no dimmed stretch`)
  }
  await shot(page, screens, size, 'workout-car')
  // The virtual ride: indoors, and its route on the map.
  if ((await openWorkout(page, extras.virtual)) !== 'route') throw new Error('the virtual ride has no route')
  drawn = await mapDrawn(page)
  if (!(drawn.route > 0)) throw new Error(`the virtual ride's map drew ${JSON.stringify(drawn)}`)
  await page.locator(`[data-workout-page="${extras.virtual}"]`).getByText('Indoors', { exact: true }).waitFor()
  await shot(page, screens, size, 'workout-virtual')
  // The workout with the most records: its badges, as they stood when it was done.
  await openWorkout(page, extras.records)
  const badges = await page.locator('[data-records] [data-record]').count()
  if (badges === 0) throw new Error('the workout with records shows no badge')
  // That their places are those of the day is said once, over them.
  await page.locator('section[aria-labelledby="records-heading"]').getByText('As they stood when you did it.').waitFor()
  await shot(page, screens, size, 'workout-records')
  // Settled before the check leaves it (its map and its charts: a page load would cut their calls short).
  await workoutSettled(page, extras.records)
  await chartReady(page)
  // A pool swim and a strength session: no route, so no map at all.
  for (const [id, name] of [[extras.swim, 'workout-swim'], [extras.strength, 'workout-strength']]) {
    if ((await openWorkout(page, id)) !== 'none') throw new Error(`${name}: the route isn't "none"`)
    if ((await page.locator('[data-map], [data-route]').count()) !== 0) throw new Error(`${name}: a map is shown`)
    await page.locator('[data-workout-numbers]').waitFor()
    if (name === 'workout-strength') {
      // A strength file's speed of zeros: no speed chart, only heart rate.
      const shown = await (await chartReady(page)).getAttribute('data-channels')
      if (shown !== 'heart_rate') throw new Error(`the strength session charts ${shown}`)
      // The other side of the pool swim's count (lengthsSwim): charts without a pace have no pixel of its colour.
      const blue = await chartPixels(page, SPEED_RGB)
      if (blue !== 0) throw new Error(`the strength session's charts have ${blue} pixels of the pace line's colour`)
    }
    await noSidewaysScroll(page, name) // the swim has the very long name
    await shot(page, screens, size, name)
  }
  await lengthsSwim(page, size, screens)
  // Two workouts entered by hand (no file): marked so, their numbers and "as entered", no map, no charts (none
  // asked for) and no records.
  for (const [id, name] of [[extras.by_hand, 'workout-by-hand'], [extras.by_hand_walk, 'workout-by-hand-walk']]) {
    if ((await openWorkout(page, id)) !== 'none') throw new Error(`${name}: the route isn't "none"`)
    const article = page.locator(`[data-workout-page="${id}"]`)
    await article.locator('[data-by-hand]').waitFor()
    await article.locator('[data-workout-numbers]').waitFor()
    await article.locator('[data-as-entered]').waitFor()
    await article.locator('[data-load-method]').waitFor()
    for (const [selector, what] of [['[data-map], [data-route]', 'a map'], ['[data-chart], #charts-heading', 'charts'],
      ['[data-as-recorded]', '"as recorded"'], ['[data-records]', 'records']]) {
      if ((await article.locator(selector).count()) !== 0) throw new Error(`${name}: ${what} shown`)
    }
    if (appRequests.has(`GET /api/v1/workouts/${id}/chart`)) throw new Error(`${name}: a chart was asked for`)
    await noSidewaysScroll(page, name)
    await shot(page, screens, size, name)
  }
  // A pending workout: no numbers, and says why.
  await openWorkout(page, extras.pending)
  await page.locator('[data-workout-state="pending"]').waitFor()
  if ((await page.locator('[data-workout-numbers]').count()) !== 0) throw new Error('the pending workout shows numbers')
  await shot(page, screens, size, 'workout-pending')
  // The name with markup, as text.
  await openWorkout(page, extras.markup)
  await markupIsText(page, page.locator('main'), 'the workout page')
  await noSidewaysScroll(page, 'the workout page')
  await shot(page, screens, size, 'workout-markup')
  await workoutSettled(page, extras.markup) // its map and its charts drawn before the next page load
  await chartReady(page)
  // An address with no workout (the API's 404), and one that is no workout's at all (nothing asked).
  try {
    expected = [{ status: 404, path: '/api/v1/workouts/987654321' }]
    await go(page, '/workouts/987654321')
    await page.locator('[data-workout-missing]').waitFor()
  } finally {
    expected = []
  }
  await go(page, '/workouts/abc')
  await page.locator('[data-workout-missing]').waitFor()
  await shot(page, screens, size, 'workout-missing')
}

/** A route not worked out, and no recompute waiting (the engine refused the line, or a recompute failed): the page
 * says the map is made at the next update, nothing says "updating", and the route is not asked for again (review
 * of 7b, M1: it was "pending" forever, asked every 5 s). The run's line is made again at the end, whatever
 * happened (later steps need it). */
async function missingRoute(page, size, screens) {
  fixture('noroute', extras.run)
  try {
    if ((await openWorkout(page, extras.run)) !== 'missing') throw new Error('the route without a recompute is not "missing"')
    await page.locator('[data-route="missing"]').waitFor()
    const routeKey = `GET /api/v1/workouts/${extras.run}/route`
    const asked = appRequests.get(routeKey) ?? 0
    await page.waitForTimeout(7_000) // more than a poll's 5 s
    const again = (appRequests.get(routeKey) ?? 0) - asked
    if (again !== 0) throw new Error(`the missing route was asked for again (${again} times in 7 s)`)
    if ((await page.locator('[data-freshness]').count()) !== 0) throw new Error('a missing route says "updating"')
    await shot(page, screens, size, 'workout-route-missing')
  } finally {
    await go(page, '/workouts').catch(() => undefined) // no page asking for the route while its line is made again
    fixture('reroute', extras.run)
  }
}

/** A route not worked out yet, with a recompute waiting: the page says "updating" and the map comes soon; when the
 * worker has made the line, the map appears by itself (no page load). */
async function pendingRoute(page, size, screens) {
  fixture('unroute', extras.run)
  let loads = 0
  let rerouted = false
  const counted = (request) => {
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) loads += 1
  }
  page.on('request', counted)
  try {
    if ((await openWorkout(page, extras.run)) !== 'pending') throw new Error('the route is not pending')
    await page.locator('[data-route="pending"]').waitFor()
    await page.locator('[data-freshness="pending"]').waitFor({ timeout: 20_000 })
    await shot(page, screens, size, 'workout-route-pending')
    const before = loads
    fixture('reroute', extras.run)
    rerouted = true
    await page.locator('[data-map="ready"]').waitFor({ timeout: 60_000 })
    await page.locator('[data-freshness]').waitFor({ state: 'detached', timeout: 20_000 })
    if (loads !== before) throw new Error('the page was loaded again for the map to appear')
  } finally {
    page.off('request', counted)
    if (!rerouted) fixture('reroute', extras.run) // later steps need the run's line
  }
}

// --- step 7c: the form chart -------------------------------------------------------------------------------

// The usual level's colour (src/chart/colours.ts, amber-500): no other line of the chart has it, so its pixels on
// the chart's canvas say whether the line was drawn (what ECharts rendered, not what the page gave it).
const USUAL_RGB = [245, 158, 11]
// Where the form plot is inside the chart (src/chart/FitnessChart.tsx: TOP_PX, the upper plot, GAP_PX, the lower
// plot; the plots' left and right margins), at each size (the chart is "wide" from 640 px).
const FORM_PLOT = {
  desktop: { left: 52, right: 22, top: 32 + 170 + 52, height: 140 },
  phone: { left: 52, right: 22, top: 32 + 130 + 52, height: 110 },
}

/** The form chart, once drawn for `scope`. */
async function fitnessReady(page, scope) {
  const chart = page.locator(`[data-fitness-page] [data-chart="ready"][data-scope="${scope}"]`)
  await chart.waitFor({ timeout: 60_000 })
  return chart
}

/** How many pixels of the chart's canvas have the usual level's colour. */
async function usualPixels(page) {
  return page.evaluate((rgb) => {
    let count = 0
    for (const canvas of document.querySelectorAll('[data-fitness-page] [data-chart] canvas')) {
      const context = canvas.getContext('2d')
      if (context === null || canvas.width === 0) continue
      const { data } = context.getImageData(0, 0, canvas.width, canvas.height)
      for (let i = 0; i < data.length; i += 4) {
        if (data[i + 3] > 200 && Math.abs(data[i] - rgb[0]) < 10 && Math.abs(data[i + 1] - rgb[1]) < 10
          && Math.abs(data[i + 2] - rgb[2]) < 10) count += 1
      }
    }
    return count
  }, USUAL_RGB)
}

/** Step 7c, phase A: the form chart with the made-up athlete. The classic number (no usual line: its usual level
 * is the zero line) and a sport (its usual level drawn: counted on the canvas), the ranges in the address, the
 * days still building up said, a click (a tap on the phone) on a day explains it with links to its workouts, a
 * zoom that asks the server for nothing, and the page saying when the numbers are outdated or may change. */
async function fitnessPage(page, size, screens) {
  fixture('clear')
  await go(page, '/fitness')
  let chart = await fitnessReady(page, 'all')
  if ((await page.locator('[data-fitness-page]').getAttribute('data-fitness-range')) !== '1y') throw new Error('the default range is not a year')
  if (await usualPixels(page) !== 0) throw new Error('the classic number has a usual line in the usual level\'s colour')
  await page.locator('[data-legend="zero"]').waitFor()
  // The year holds the history's first 126 days: still building up, said with the day they settle.
  const settles = await page.locator('[data-building-up]').getAttribute('data-building-up')
  if (!/^\d{4}-\d{2}-\d{2}$/.test(settles ?? '')) throw new Error(`the days still building up are not said (${settles})`)
  await noSidewaysScroll(page, 'the form chart')
  await shot(page, screens, size, 'fitness')
  // A sport, from the picker: the address says it, its usual level is drawn.
  await page.locator('select[name="sport"]').selectOption('sport:run')
  await page.waitForURL(/\/fitness\?sport=run$/)
  chart = await fitnessReady(page, 'sport:run')
  const pixels = await usualPixels(page)
  if (pixels < 40) throw new Error(`the run's usual level is not drawn (${pixels} pixels of its colour)`)
  notes.push(`${size}: the run's usual level drawn: ${pixels} pixels of its colour on the canvas, 0 for the classic number`)
  await page.locator('[data-legend="usual"]').waitFor()
  await shot(page, screens, size, 'fitness-run')
  // Three months, from the range's link: the address keeps the sport.
  await page.locator('[data-ranges] [data-choice="3m"]').click()
  await page.waitForURL(/\/fitness\?sport=run&range=3m$/)
  await page.locator('[data-fitness-page] [data-chart="ready"][data-scope="sport:run"][data-days="91"]').waitFor({ timeout: 60_000 })
  // A zoom: the wheel over the chart narrows the zoom window ECharts holds (read before and after: a zoom that
  // didn't happen fails, review of 7c, C7), redraws the days the page has, and asks the server for nothing.
  const charts = () => appRequests.get('GET /api/v1/fitness') ?? 0
  const before = charts()
  chart = await fitnessReady(page, 'sport:run')
  await chart.scrollIntoViewIfNeeded()
  const window0 = (await chart.getAttribute('data-zoom')) ?? ''
  if (window0 !== '0 100') throw new Error(`the zoom window before the zoom is not every day (${window0})`)
  let box = await chart.boundingBox()
  const plot = FORM_PLOT[size]
  await page.mouse.move(box.x + box.width / 2, box.y + plot.top + plot.height / 2)
  for (let i = 0; i < 3; i += 1) await page.mouse.wheel(0, -300)
  await page.waitForFunction((was) => {
    const zoom = document.querySelector('[data-fitness-page] [data-chart="ready"]')?.getAttribute('data-zoom')
    return typeof zoom === 'string' && zoom !== was
  }, window0, { timeout: 10_000 }).catch(() => undefined)
  await fitnessReady(page, 'sport:run')
  const [start, end] = ((await chart.getAttribute('data-zoom')) ?? '').split(' ').map(Number)
  if (!(Number.isFinite(start) && Number.isFinite(end) && end - start < 100 && end - start > 0)) {
    throw new Error(`the wheel didn't zoom: the zoom window is ${start} to ${end}`)
  }
  if (charts() !== before) throw new Error('the zoom asked the server again')
  notes.push(`${size}: the wheel zoomed the form chart to ${Math.round(end - start)} % of its days, with no call`)
  await page.mouse.move(box.x + box.width / 2, box.y - 40) // off the chart
  // Reset the zoom (the page again): a day near the end is clicked, wherever the zoom left it.
  await go(page, '/fitness?sport=run&range=3m')
  chart = await fitnessReady(page, 'sport:run')
  // The tooltip, drawn in the canvas (an HTML tooltip would be refused by the policy, and fail the step).
  await chart.scrollIntoViewIfNeeded()
  box = await chart.boundingBox()
  const x = box.x + plot.left + (box.width - plot.left - plot.right) * 0.85
  const y = box.y + plot.top + plot.height / 2
  await page.mouse.move(x, y)
  await page.waitForTimeout(300)
  if (screens) await page.screenshot({ path: join(screens, `${size}-fitness-tooltip.png`), fullPage: true })
  // A click, or on the phone a tap, on a day: its explanation, with links to the workouts that moved it.
  if (size === 'phone') await page.touchscreen.tap(x, y)
  else await page.mouse.click(x, y)
  const panel = page.locator('[data-fitness-day] [data-day-ready]')
  await panel.waitFor({ timeout: 30_000 })
  const chosen = await page.locator('[data-fitness-day]').getAttribute('data-fitness-day')
  if ((await chart.getAttribute('data-chosen')) !== chosen) throw new Error(`the chart marks ${await chart.getAttribute('data-chosen')}, not ${chosen}`)
  for (const what of ['fitness', 'fatigue']) {
    const links = page.locator(`[data-share-list="${what}"] [data-share] a`)
    const count = await links.count()
    if (count === 0) throw new Error(`the ${what} of ${chosen} names no workout`)
    for (let i = 0; i < count; i += 1) {
      const href = await links.nth(i).getAttribute('href')
      if (!/^\/workouts\/\d+$/.test(href ?? '')) throw new Error(`a workout of the ${what} links to ${href}`)
    }
  }
  // What each workout adds is on the screen, at both sizes (on a phone the table keeps two columns).
  const adds = await page.locator('[data-share-list="fitness"] [data-share-adds]').first().boundingBox()
  const width = await page.evaluate(() => window.innerWidth)
  if (adds === null || adds.x < 0 || adds.x + adds.width > width) throw new Error(`what a workout adds is off the screen (${JSON.stringify(adds)} in ${width} px)`)
  const usual = await page.locator('[data-fitness-day] [data-usual-value]').getAttribute('data-usual-value')
  if (!Number.isFinite(Number.parseFloat(usual ?? ''))) throw new Error(`the run's usual level of ${chosen} is not given (${usual})`)
  notes.push(`${size}: ${size === 'phone' ? 'a tap' : 'a click'} on the chart explained ${chosen}`)
  await noSidewaysScroll(page, 'the explanation of a day')
  await shot(page, screens, size, 'fitness-day')
  // The day before, from its button: the chart marks it.
  await page.locator('[data-day-step="-1"]').click()
  await page.waitForFunction((was) => {
    const day = document.querySelector('[data-fitness-day]')?.getAttribute('data-fitness-day')
    return day !== was && document.querySelector('[data-fitness-page] [data-chart]')?.getAttribute('data-chosen') === day
  }, chosen, { timeout: 15_000 })
  await page.locator('[data-fitness-day] [data-day-ready]').waitFor({ timeout: 30_000 })
  // A workout of it: its page.
  const first = page.locator('[data-share-list="fitness"] [data-share] a').first()
  const id = (await first.getAttribute('href')).split('/').at(-1)
  await first.click()
  await workoutSettled(page, id)
  // All: the form axis runs over the settled days (review of 7c, S3), read back from what ECharts drew,
  // against the answer itself: every settled value of the form and its usual level inside it, the start-up's
  // depth not, and the page says the start-up is cut off.
  const everything = page.waitForResponse((response) => response.url().includes('/api/v1/fitness?')
    && response.url().includes('scope=sport%3Arun'))
  await go(page, '/fitness?sport=run&range=all')
  const answer = await (await everything).json()
  chart = await fitnessReady(page, 'sport:run')
  await page.waitForFunction(() => (document.querySelector('[data-fitness-page] [data-chart="ready"]')
    ?.getAttribute('data-form-axis') ?? '') !== '', null, { timeout: 15_000 })
  const [axisLow, axisHigh] = ((await chart.getAttribute('data-form-axis')) ?? '').split(' ').map(Number)
  const from = answer.settled_from.form ?? (answer.settled_from.fitness === null ? null : daysAfter(answer.settled_from.fitness, 1))
  if (from === null) throw new Error('the made-up athlete\'s run never settles: the form axis can\'t be checked')
  const settledValues = answer.days.flatMap((day, i) => (day >= from ? [answer.form[i], answer.usual[i]] : []))
    .filter((value) => value !== null)
  const startUp = answer.days.flatMap((day, i) => (day < from && answer.form[i] !== null ? [answer.form[i]] : []))
  const outside = settledValues.filter((value) => value < axisLow - 0.05 || value > axisHigh + 0.05).length
  if (outside > 0) throw new Error(`${outside} settled values of the run's form are outside the form axis`)
  const deepest = Math.min(...startUp)
  if (!(axisLow > deepest)) throw new Error('the form axis runs down to the start-up\'s deepest value')
  if ((await page.locator('[data-form-clipped]').count()) !== 1) throw new Error('the page doesn\'t say the start-up is cut off')
  notes.push(`${size}: the run's form axis over everything holds its ${settledValues.length} settled values; `
    + `${startUp.filter((value) => value < axisLow || value > axisHigh).length} start-up values cut off, said`)
  await shot(page, screens, size, 'fitness-everything')
  if (size === 'phone') {
    // The phone turned (review of 7c, C6): the chart takes the wide heights, and back.
    const height = async () => (await chart.boundingBox()).height
    const upright = await height()
    await page.setViewportSize({ width: 844, height: 390 })
    await page.waitForFunction((was) => {
      const found = document.querySelector('[data-fitness-page] [data-chart]')
      return found !== null && found.getBoundingClientRect().height > was + 40
    }, upright, { timeout: 10_000 }).catch(() => undefined)
    const turned = await height()
    await page.setViewportSize(SIZES.phone.viewport)
    if (!(turned > upright + 40)) throw new Error(`the chart kept its height when the phone was turned (${upright} px, then ${turned})`)
    notes.push(`phone: turned, the chart went from ${upright} to ${turned} px high`)
  }
  // Pending: a fitness mark with its job waiting. The page says the numbers may change; cleared, it goes. The
  // day's explanation says it itself too (review of 7c, S2: on a phone the page's notice is far above it).
  fixture('fitness-pending')
  await go(page, '/fitness?sport=run')
  await page.locator('[data-fitness-state="pending"]').waitFor({ timeout: 30_000 })
  await page.locator('[data-explain-last]').click()
  await page.locator('[data-fitness-day] [data-day-ready] [data-day-state="pending"]').waitFor({ timeout: 30_000 })
  await shot(page, screens, size, 'fitness-pending')
  fixture('clear')
  await page.locator('[data-fitness-state="pending"]').waitFor({ state: 'detached', timeout: 30_000 })
  // Outdated: rows of another engine version. Said on the page; no usual level from them.
  fixture('outdated')
  try {
    await go(page, '/fitness?sport=run')
    await page.locator('[data-fitness-state="outdated"]').waitFor({ timeout: 30_000 })
    await fitnessReady(page, 'sport:run')
    const outdated = await usualPixels(page)
    if (outdated !== 0) throw new Error(`a usual level is drawn from outdated rows (${outdated} pixels)`)
    await page.locator('[data-explain-last]').click()
    await page.locator('[data-fitness-day] [data-day-ready] [data-day-state="outdated"]').waitFor({ timeout: 30_000 })
    await shot(page, screens, size, 'fitness-outdated')
  } finally {
    fixture('current')
  }
}

// --- step 7c, phase B: the records page --------------------------------------------------------------------

/** The attribute `name` of every element `selector` finds, read in the page. */
function attributes(page, selector, name) {
  return page.evaluate(([where, what]) => [...document.querySelectorAll(where)].map((e) => e.getAttribute(what)), [selector, name])
}

/** Waits for `selector`, failing with what was waited for (a bare timeout says nothing of which wait). */
async function seen(page, selector, what, options = {}) {
  try {
    await page.locator(selector).first().waitFor({ timeout: 30_000, ...options })
  } catch (error) {
    throw new Error(`waited 30 s for ${what} (${error.message.split('\n')[0]})`)
  }
}

/** Swim records fix, part 1: the swim's records explain the two clocks (and no other sport's do), and the pool swim
 * with lengths (scripts/browser_fixture.py, lengths-swim) has entries with both: its made-up known answers, each
 * with a link to it. A made-up pool swim without lengths in the same list keeps its one time. */
async function twoClocks(page, where) {
  await seen(page, '[data-record-sport="swim"] [data-two-clocks]', `${where}: the two clocks explained`)
  if ((await page.locator('[data-record-sport]:not([data-record-sport="swim"]) [data-two-clocks]').count()) !== 0) {
    throw new Error(`${where}: another sport's records explain two clocks`)
  }
  await seen(page, '[data-record-sport="swim"] [data-record-entry] [data-record-clocks="both"]', `${where}: an entry with both clocks`)
  for (const effort of Object.keys(extras.lengths_answers)) {
    const entries = page.locator(`[data-record-sport="swim"] [data-record-effort="${effort}"] [data-record-entry]`)
    const own = entries.filter({ has: page.locator(`a[href="/workouts/${extras.lengths}"]`) })
    if ((await own.count()) !== 1) throw new Error(`${where}: the pool swim with lengths is not among the best of ${effort}`)
    const value = (await own.locator('[data-record-clocks="both"]').innerText()).replace(/\s+/g, ' ')
    if (value !== bothClocks(effort)) throw new Error(`${where}: its ${effort} reads ${JSON.stringify(value)}, not ${JSON.stringify(bothClocks(effort))}`)
  }
  // The made-up athlete's own pool swims have no lengths: their entries keep their one time.
  const plain = page.locator('[data-record-sport="swim"] [data-record-effort="distance:100m"] [data-record-entry]')
    .filter({ hasNot: page.locator('[data-record-clocks]') })
  if ((await plain.count()) === 0) throw new Error(`${where}: no pool swim without lengths is left in the best 100 m`)
}

/** Step 7c, phase B: the records page with the made-up athlete. All sports, then one (the address says it), a
 * year, the totals by weeks; each effort's best three with their links (one followed to its workout); what is
 * new; the page saying when the records may change (pending) or come from older maths (outdated). */
async function recordsPage(page, size, screens) {
  fixture('clear')
  await go(page, '/records')
  await seen(page, '[data-records-page="all"] [data-streaks] [data-streak-numbers]', 'the streaks')
  await seen(page, '[data-records-of="all:all"] [data-record-sport] [data-record-entry]', 'all sports\' records')
  await seen(page, '[data-totals="month"] [data-totals-rows="12"]', 'the 12 months of totals')
  const sports = await attributes(page, '[data-record-sport]', 'data-record-sport')
  if (!sports.includes('run') || !sports.includes('ride')) throw new Error(`all sports' records are of ${sports}`)
  const fresh = Number(await page.locator('[data-new-records]').getAttribute('data-new-records'))
  for (const href of await attributes(page, '[data-new-record] a', 'href')) {
    if (!/^\/workouts\/\d+$/.test(href ?? '')) throw new Error(`a new record links to ${href}`)
  }
  notes.push(`${size}: the records page lists ${sports.join(', ')}; ${fresh} new records in the last 7 days`)
  await twoClocks(page, 'all sports\' records')
  await noSidewaysScroll(page, 'the records page')
  await shot(page, screens, size, 'records')
  // One sport, from the picker: the address says it, only its records show, each effort its best three at most.
  await page.locator('select[name="sport"]').selectOption('run')
  await page.waitForURL(/\/records\?sport=run$/)
  await seen(page, '[data-records-of="run:all"] [data-record-sport="run"] [data-record-entry]', 'the run\'s records')
  if ((await page.locator('[data-record-sport]').count()) !== 1) throw new Error('another sport\'s records show with the run\'s')
  const ranks = await page.evaluate(() => [...document.querySelectorAll('[data-record-effort]')].map((effort) =>
    [...effort.querySelectorAll('[data-record-entry]')].map((entry) => entry.getAttribute('data-record-entry')).join(',')))
  if (ranks.length === 0 || ranks.some((list) => !['1', '1,2', '1,2,3'].includes(list))) throw new Error(`the run's efforts list ranks ${ranks.join(' / ')}`)
  for (const href of await attributes(page, '[data-record-entry] a', 'href')) {
    if (!/^\/workouts\/\d+$/.test(href ?? '')) throw new Error(`a record links to ${href}`)
  }
  // A year, from its picker: the address keeps the sport.
  const year = (await attributes(page, 'select[name="year"] option', 'value')).find((value) => value !== '')
  if (year === undefined) throw new Error('the year picker offers no year')
  // Its answer held back a moment: meanwhile the heading names the answer shown (all-time), never the new choice
  // over it (review of 7c, C6), and says a new one is loading.
  const yearAsked = (url) => url.pathname === '/api/v1/records' && url.searchParams.get('year') === year
  const heldBack = async (route) => {
    await new Promise((resolve) => { setTimeout(resolve, 4_000) })
    // Gone meanwhile (the step went on, or failed): nothing to send on.
    await route.continue().catch(() => undefined)
  }
  await page.route(yearAsked, heldBack)
  try {
    await page.locator('select[name="year"]').selectOption(year)
    await page.waitForURL(new RegExp(`/records\\?sport=run&year=${year}$`))
    // The page has rendered the new choice once it says a new answer is loading (the old one still shown).
    await page.waitForFunction(() => (document.querySelector('[data-records-heading]')?.textContent ?? '')
      .includes('Loading'), null, { timeout: 3_000 }).catch(() => undefined)
    const during = await page.evaluate(() => ({
      of: document.querySelector('[data-records-of]')?.getAttribute('data-records-of'),
      heading: document.querySelector('[data-records-heading]')?.textContent ?? '',
    }))
    if (during.of !== 'run:all') throw new Error(`the year's records came before the check could see the old ones (${during.of})`)
    if (during.heading.includes(year) || !during.heading.includes('all-time') || !during.heading.includes('Loading')) {
      throw new Error(`while the year's records load, the heading says "${during.heading}"`)
    }
  } finally {
    await page.unroute(yearAsked, heldBack)
  }
  await seen(page, `[data-records-of="run:${year}"] [data-record-entry]`, 'the run\'s records of the year')
  const heading = await page.locator('[data-records-heading]').textContent()
  if (!heading.includes(year) || heading.includes('Loading')) throw new Error(`the year's records are headed "${heading}"`)
  await shot(page, screens, size, 'records-run-year')
  // The totals by weeks, from the period's link: the address keeps the rest.
  await page.locator('[data-periods] [data-choice="week"]').click()
  await page.waitForURL(new RegExp(`/records\\?sport=run&year=${year}&period=week$`))
  await seen(page, '[data-totals="week"] [data-totals-rows="12"]', 'the 12 weeks of totals')
  await noSidewaysScroll(page, 'the records page, by weeks')
  await shot(page, screens, size, 'records-weeks')
  // A record: its workout's page.
  const link = page.locator('[data-record-sport="run"] [data-record-entry] a').first()
  const id = (await link.getAttribute('href')).split('/').at(-1)
  await link.click()
  await seen(page, `[data-workout-page="${id}"]`, 'a record\'s workout page')
  await workoutSettled(page, id)
  // Pending: the records job waits. Said on the page; once nothing waits, it goes.
  fixture('pending')
  await go(page, '/records')
  await seen(page, '[data-records-state="pending"]', 'the records said to be pending')
  await shot(page, screens, size, 'records-pending')
  fixture('clear')
  await seen(page, '[data-records-state="pending"]', 'the pending notice to go', { state: 'detached' })
  // Outdated: entries of other record settings. Said on the page.
  // The swim's records alone: the pool swim with lengths, both clocks.
  await go(page, '/records?sport=swim')
  await seen(page, '[data-records-of="swim:all"] [data-record-sport="swim"] [data-record-entry]', 'the swim\'s records')
  await twoClocks(page, 'the swim\'s records')
  await noSidewaysScroll(page, 'the swim\'s records')
  await shot(page, screens, size, 'records-swim')
  fixture('records-outdated')
  try {
    await go(page, '/records')
    await seen(page, '[data-records-state="outdated"]', 'the records said to be outdated')
    await shot(page, screens, size, 'records-outdated')
  } finally {
    fixture('records-current')
  }
}

// A made-up long history, for the section's words and widths: long numbers, a step with a name, a ladder that ended, a
// best month that is this one, nothing yet this month, and a sport of three workouts.
const MANY_YEARS = (() => {
  const step = (goal, day, name = null) => ({ goal, name, day, workout_id: 1 })
  const next = (goal, missing, name = null) => ({ goal, name, missing })
  const best = (measure, month, year, thisMonth, thisYear) => ({
    measure, month: { first_day: month[0], value: month[1] }, year: { first_day: year[0], value: year[1] },
    this_month: { first_day: '2026-12-01', value: thisMonth }, this_year: { first_day: '2026-01-01', value: thisYear },
  })
  return {
    today: '2026-12-30', pending: false, outdated: false,
    sports: [
      { sport: null, eddington: null, best: null, ladders: [
        { measure: 'workouts', total: 1732, next: next(2500, 768),
          steps: [step(10, '2015-05-02'), step(25, '2015-06-20'), step(50, '2015-09-12'), step(100, '2016-03-05'), step(250, '2017-04-22'), step(500, '2018-12-01'), step(1000, '2021-08-14')] },
        { measure: 'moving_time', total: 6_480_000, next: next(9_000_000, 2_520_000), steps: [step(3_600_000, '2020-02-29'), step(3_600_000 * 1.5, '2024-02-29')] },
        { measure: 'squares', total: 1204, next: null, steps: [step(100, '2016-04-02'), step(250, '2018-07-14'), step(500, '2021-05-22'), step(1000, '2026-12-27')] },
      ] },
      { sport: 'ride', eddington: { number: 71, unit_m: 1000, days_missing: 14 },
        best: best('distance', ['2019-07-01', 1_204_300], ['2019-01-01', 5_812_900], 0, 1_020_400), ladders: [
          { measure: 'workouts', total: 412, next: next(500, 88), steps: [step(100, '2017-06-17'), step(250, '2020-05-09')] },
          { measure: 'distance', total: 24_100_000, next: next(25_000_000, 900_050), steps: [step(5_000_000, '2017-09-02'), step(10_000_000, '2019-07-20')] },
          { measure: 'climb', total: 251_000, next: next(500_000, 249_000), steps: [step(8849, '2016-05-15', 'everest'), step(10_000, '2016-05-29'), step(250_000, '2026-10-04')] },
        ] },
      { sport: 'walk_hike', eddington: { number: 17, unit_m: 1000, days_missing: 1 },
        best: best('distance', ['2026-12-01', 88_000], ['2026-01-01', 402_000], 88_000, 402_000), ladders: [
          { measure: 'climb', total: 9100, next: next(10_000, 900), steps: [step(5000, '2024-08-10'), step(8849, '2026-12-27', 'everest')] },
        ] },
      { sport: 'swim', eddington: { number: 31, unit_m: 100, days_missing: 6 },
        best: best('distance', ['2022-01-01', 41_250], ['2022-01-01', 268_400], 12_000, 190_100), ladders: [
          { measure: 'distance', total: 1_004_000, next: null, steps: [step(1_000_000, '2026-11-19')] },
        ] },
      { sport: 'run', eddington: { number: 1, unit_m: 1000, days_missing: 1 }, best: best('distance', ['2023-05-01', 9000], ['2023-01-01', 14_000], 0, 0), ladders: [
        { measure: 'workouts', total: 3, next: next(10, 7), steps: [] },
        { measure: 'distance', total: 14_000, next: next(50_000, 36_000), steps: [] },
        { measure: 'climb', total: 60, next: next(1000, 940), steps: [] },
      ] },
    ],
  }
})()

/** The section "Milestones" of the records page: what the server has, at the last step of each measure, the rest behind
 * the fold, a step's link to its workout, the sport from the address; and a made-up long history in it. */
async function milestonesSection(page, size, screens) {
  fixture('clear')
  await go(page, '/records')
  await seen(page, '[data-milestones="all"] [data-milestones-of="all"] [data-milestone]', 'the milestones of all sports')
  const answer = await page.evaluate(async () => (await fetch('/api/v1/records/milestones')).json())
  const reached = (one) => one.ladders.filter((ladder) => ladder.steps.length > 0)
  const shown = () => page.evaluate(() => [...document.querySelectorAll('[data-milestones-of]')].map((part) => ({
    sport: part.getAttribute('data-milestones-of'),
    rows: [...part.querySelectorAll('[data-milestone]')].map((row) => [row.getAttribute('data-milestone'), Number(row.getAttribute('data-milestone-goal')),
      row.querySelector('a')?.getAttribute('href'), row.querySelector('[data-milestone-next]') !== null]),
    earlier: Number(part.querySelector('[data-milestones-earlier]')?.getAttribute('data-milestones-earlier') ?? 0),
    listed: part.querySelectorAll('[data-milestone-earlier]').length,
    eddington: part.querySelector('[data-eddington]')?.getAttribute('data-eddington') ?? null,
    best: part.querySelectorAll('[data-best]').length,
    waiting: part.querySelector('[data-milestones-waiting]') !== null,
  })))
  const expected = (sports) => sports.map((one) => {
    const ladders = reached(one)
    const earlier = ladders.reduce((sum, ladder) => sum + ladder.steps.length - 1, 0)
    return {
      sport: one.sport ?? 'all',
      rows: ladders.map((ladder) => [ladder.measure, ladder.steps.at(-1).goal, `/workouts/${ladder.steps.at(-1).workout_id}`, ladder.next !== null]),
      earlier, listed: earlier,
      eddington: ladders.length > 0 && (one.eddington?.number ?? 0) >= 2 ? String(one.eddington.number) : null,
      best: ladders.length > 0 && one.best !== null ? 2 : 0,
      waiting: ladders.length === 0,
    }
  })
  const holds = async (sports, what) => {
    const [is, want] = [JSON.stringify(await shown()), JSON.stringify(expected(sports))]
    if (is !== want) throw new Error(`${what}: the milestones show ${is}, not ${want}`)
  }
  if (!answer.sports.some((one) => one.sport !== null && reached(one).length > 0)) throw new Error('the made-up athlete has reached no step in any sport')
  await holds(answer.sports, 'all sports')
  // The earlier steps: shut at first, open with a click.
  const fold = page.locator('[data-milestones-earlier]').first()
  if (await fold.locator('[data-milestone-earlier]').first().isVisible()) throw new Error('the earlier milestones are open at first')
  await fold.locator('summary').click()
  await fold.locator('[data-milestone-earlier]').first().waitFor({ state: 'visible' })
  await noSidewaysScroll(page, 'the milestones')
  // One sport, as the page's picker has it: the section is only that sport's.
  await page.locator('select[name="sport"]').selectOption('swim')
  await seen(page, '[data-milestones="swim"]', 'the swim\'s milestones')
  await holds(answer.sports.filter((one) => one.sport === 'swim'), 'the swim')
  // A sport without workouts: nothing at all.
  if (answer.sports.some((one) => one.sport === 'row')) throw new Error('the made-up athlete rows: choose another sport for this')
  await go(page, '/records?sport=row')
  await seen(page, '[data-streaks]', 'the page of a sport without workouts')
  await seen(page, '[data-totals="month"] [data-totals-rows]', 'its totals')
  if ((await page.locator('[data-milestones]').count()) !== 0) throw new Error('a sport without workouts has milestones')
  // A step's link leads to its workout.
  await go(page, '/records?sport=swim')
  const link = page.locator('[data-milestone] [data-milestone-workout]').first()
  const id = await link.getAttribute('data-milestone-workout')
  await link.click()
  await seen(page, `[data-workout-page="${id}"]`, 'the workout that reached a step')
  await workoutSettled(page, id)
  // The made-up long history.
  const asked = (url) => url.pathname === '/api/v1/records/milestones'
  const made = (route) => route.fulfill({ json: MANY_YEARS })
  await page.route(asked, made)
  try {
    await go(page, '/records')
    await seen(page, '[data-milestones-of="walk_hike"] [data-milestone="climb"]', 'the long history\'s milestones')
    await holds(MANY_YEARS.sports, 'the long history')
    const words = (await page.locator('[data-milestones]').innerText()).replace(/\s+/g, ' ')
    for (const text of ['8,849 m, the height of Everest', 'Next: 2,500 workouts, 768 to go', 'Next: 25,000 km, 900.1 km to go',
      '71 days with at least 71 km each. 14 more days of 72 km or more make it 72.', '31 days with at least 3,100 m each.',
      'One more day of 18 km or more makes it 18.', 'This month: nothing yet', 'It is this month', '3 workouts so far; the first step is 10.']) {
      if (!words.includes(text)) throw new Error(`the long history doesn't say "${text}"`)
    }
    await unfold(page, '[data-milestones]')
    await noSidewaysScroll(page, 'the long history')
    const section = page.locator('[data-milestones]')
    if (screens) {
      await section.screenshot({ path: join(screens, `${size}-records-milestones-open.png`) })
      await page.emulateMedia({ colorScheme: 'dark' })
      await go(page, '/records')
      await seen(page, '[data-milestones-of="walk_hike"] [data-milestone="climb"]', 'the long history in the dark')
      await section.screenshot({ path: join(screens, `${size}-records-milestones-dark.png`) })
      await page.emulateMedia({ colorScheme: 'light' })
      await go(page, '/records')
      await seen(page, '[data-milestones-of="walk_hike"] [data-milestone="climb"]', 'the long history in the light')
      await section.screenshot({ path: join(screens, `${size}-records-milestones.png`) })
    }
  } finally {
    await page.unroute(asked, made)
    await page.emulateMedia({ colorScheme: 'light' })
  }
  notes.push(`${size}: the milestones are the server's, of ${answer.sports.map((one) => one.sport ?? 'all').join(', ')}`)
}

/** Swim records fix, part 2: the check of the records, with the old-style pool swim the fixture planted
 * (scripts/browser_fixture.py, suspect-swim). Leave out, the next holder, put back, it's fine; on its page, "It's
 * fine" taken back and the switch. Ends as it began (nothing said, the records worked out), for the next size. */
async function recordsCheck(page, size, screens) {
  const id = extras.suspect
  const entry = `[data-records-check] [data-check-workout="${id}"]`
  const best100 = '[data-record-sport="swim"] [data-record-effort="distance:100m"] [data-record-entry="1"] a'
  const holder = async () => (await page.locator(best100).getAttribute('href')).split('/').at(-1)
  fixture('clear')
  await go(page, '/records')
  // The records first: the check is one line, shut, over them (report B, B5).
  await seen(page, '[data-check-fold] summary', 'the line of the workouts to check')
  if (await page.locator(entry).isVisible()) throw new Error('the workouts to check are open at first')
  const line = await page.locator('[data-check-fold] summary').first().innerText()
  if (!/^\d+ workouts? to check$/.test(line.trim())) throw new Error(`the line of the check reads ${JSON.stringify(line)}`)
  const places = await page.evaluate(() => ['[data-check-fold]', '[data-record-entry]', '[data-streaks]', '[data-milestones]', '[data-totals]']
    .map((where) => document.querySelector(where).getBoundingClientRect().top))
  if (places.join() !== [...places].sort((a, b) => a - b).join()) throw new Error('the records page: not check, records, streaks, milestones, totals')
  await page.locator('[data-check-fold] summary').first().click()
  await seen(page, entry, 'the old-style pool swim on the list to check')
  if (await page.locator(`${entry} [data-check-record]`).first().isVisible()) throw new Error('its records are open at first')
  await unfold(page, '[data-check-workout]')
  const reasons = await attributes(page, `${entry} [data-check-reason]`, 'data-check-reason')
  if (reasons.join(',') !== 'watch_distance,far_ahead') throw new Error(`it is listed for ${reasons.join(', ')}`)
  const words = (await page.locator(entry).innerText()).replace(/\s+/g, ' ')
  for (const text of ['Pool distance from the watch, not its lengths', 'Far ahead of your next best', '100 m, record:', 'your next best']) {
    if (!words.includes(text)) throw new Error(`its entry doesn't say "${text}": ${JSON.stringify(words)}`)
  }
  if ((await page.locator(`${entry} a[href="/workouts/${id}"]`).count()) !== 1) throw new Error('its entry has no link to it')
  if ((await holder()) !== String(id)) throw new Error('it doesn\'t hold the 100 m')
  // The mixed pairs, like with like: its 100 m far ahead of the lengths swim's race clock (both clocks shown)...
  const far = page.locator(`${entry} [data-check-record="${extras.pair_far.effort}"]`)
  const farReasons = (await far.getAttribute('data-check-record-reasons')) ?? ''
  const farText = (await far.innerText()).replace(/\s+/g, ' ')
  if (!farReasons.split(' ').includes('far_ahead') || !/your next best swim time .*; race clock /.test(farText) || !farText.includes('far ahead')) {
    throw new Error(`its 100 m reads ${JSON.stringify(farText)} (${farReasons})`)
  }
  // ... and the lengths swim's 800 m, ahead on its swim time but not on its race clock: the lengths swim isn't listed.
  const notFar = extras.pair_not_far
  const best800 = `[data-record-sport="swim"] [data-record-effort="${notFar.effort}"] [data-record-entry="1"] a`
  if ((await page.locator(best800).getAttribute('href')) !== `/workouts/${notFar.holder}`) throw new Error('the lengths swim doesn\'t hold the 800 m')
  if ((await page.locator(`[data-records-check] [data-check-workout="${notFar.holder}"]`).count()) !== 0) {
    throw new Error('the lengths swim is on the list (its swim time against a watch swim\'s time?)')
  }
  // The watch swim second there is listed for that place: "800 m, 2nd" (the watch's distance).
  const second = page.locator(`[data-records-check] [data-check-workout="${notFar.second}"] [data-check-record="${notFar.effort}"]`)
  const secondText = (await second.innerText()).replace(/\s+/g, ' ')
  if ((await second.getAttribute('data-check-record-reasons')) !== 'watch_distance' || !secondText.includes('800 m, 2nd:')) {
    throw new Error(`the watch swim second on the 800 m reads ${JSON.stringify(secondText)}`)
  }
  await noSidewaysScroll(page, 'the check of the records')
  await shot(page, screens, size, 'records-check')
  // Leave out: off the list and on the left-out one at once; the records wait for the worker.
  await page.locator(`${entry} [data-check-leave-out]`).click()
  await unfold(page, `[data-left-out="${id}"]`)
  await seen(page, `[data-left-out="${id}"]`, 'it in the left-out list')
  await seen(page, entry, 'it off the list to check', { state: 'detached' })
  if (await page.evaluate(() => document.activeElement === document.body)) throw new Error('"Leave out" lost the focus')
  await seen(page, '[data-records-state="pending"]', 'the records said to be pending')
  await seen(page, '[data-records-check] [data-check-pending]', 'the check saying the records are being worked out')
  await shot(page, screens, size, 'records-check-left-out')
  fixture('work')
  await seen(page, '[data-records-state="pending"]', 'the pending notice to go', { state: 'detached' })
  await seen(page, '[data-check-pending]', 'the check\'s pending line to go', { state: 'detached' })
  await page.waitForFunction(([where, next]) => document.querySelector(where)?.getAttribute('href') === `/workouts/${next}`,
    [best100, extras.suspect_next], { timeout: 30_000 })
  if ((await page.locator(`[data-records-check] [data-check-workout="${extras.suspect_next}"]`).count()) !== 0) {
    throw new Error(`the next holder ${extras.suspect_next}, a lengths swim, is on the list to check`)
  }
  notes.push(`${size}: left out, the 100 m went to ${extras.suspect_next} (not listed)`)
  await shot(page, screens, size, 'records-check-next-holder')
  // Put back: the holder again, and on the list again.
  await page.locator(`[data-left-out="${id}"] [data-put-back]`).click()
  await seen(page, '[data-records-state="pending"]', 'the records said to be pending again')
  fixture('work')
  await seen(page, entry, 'it on the list to check again')
  await page.waitForFunction(([where, back]) => document.querySelector(where)?.getAttribute('href') === `/workouts/${back}`,
    [best100, id], { timeout: 30_000 })
  if ((await page.locator(`[data-left-out="${id}"]`).count()) !== 0) throw new Error('it is still in the left-out list')
  // It's fine: off the list, the record still, nothing to work out.
  await page.locator(`${entry} [data-check-fine]`).click()
  await seen(page, entry, 'it off the list to check (fine)', { state: 'detached' })
  if ((await page.locator('[data-records-state="pending"]').count()) !== 0) throw new Error('"It\'s fine" made the records pending')
  if ((await holder()) !== String(id)) throw new Error('"It\'s fine" took the 100 m away from it')
  // Its page: "It's fine", taken back there.
  await openWorkout(page, id)
  await seen(page, `[data-workout-page="${id}"] [data-records-choice="fine"] [data-fine-note]`, '"It\'s fine" on its page')
  await shot(page, screens, size, 'workout-records-fine')
  await page.locator('[data-take-back]').click()
  await seen(page, `[data-workout-page="${id}"] [data-records-choice="none"]`, '"It\'s fine" taken back')
  // The switch: left out, said so; then off again, the records worked out each time.
  const toggle = page.locator('[data-left-out-switch]')
  if ((await toggle.getAttribute('aria-checked')) !== 'false') throw new Error('the switch is on for a workout in the records')
  await toggle.focus()
  await page.keyboard.press('Space')
  await seen(page, '[data-records-choice="left_out"] [data-left-out-note]', 'the page saying it is left out')
  if ((await page.evaluate(() => document.activeElement?.getAttribute('role'))) !== 'switch') throw new Error('the switch lost the focus')
  if ((await toggle.getAttribute('aria-checked')) !== 'true') throw new Error('the switch is off for a left-out workout')
  await noSidewaysScroll(page, 'a left-out workout')
  await shot(page, screens, size, 'workout-records-left-out')
  fixture('work')
  await toggle.click()
  await seen(page, '[data-records-choice="none"]', 'the switch off again')
  fixture('work')
  await workoutSettled(page, id)
  await chartReady(page)
  // Back on the list: taken back from "fine", it is checked again.
  await go(page, '/records')
  await unfold(page, entry)
  await seen(page, entry, 'it on the list to check after "It\'s fine" was taken back')
  await page.waitForFunction(([where, back]) => document.querySelector(where)?.getAttribute('href') === `/workouts/${back}`,
    [best100, id], { timeout: 30_000 })
}

// --- step 7c: the heatmap ---------------------------------------------------------------------------------------

/** The pixels of a PNG (8 bits a channel, RGB or RGBA, not interlaced: Chromium's screenshots): a buffer of rows. */
function pngPixels(buffer) {
  let at = 8
  let width = 0
  let height = 0
  let channels = 0
  const parts = []
  while (at < buffer.length) {
    const length = buffer.readUInt32BE(at)
    const type = buffer.toString('ascii', at + 4, at + 8)
    const chunk = buffer.subarray(at + 8, at + 8 + length)
    if (type === 'IHDR') {
      width = chunk.readUInt32BE(0)
      height = chunk.readUInt32BE(4)
      if (chunk[8] !== 8 || ![2, 6].includes(chunk[9]) || chunk[12] !== 0) throw new Error('a screenshot in a PNG form this check doesn\'t read')
      channels = chunk[9] === 6 ? 4 : 3
    } else if (type === 'IDAT') {
      parts.push(chunk)
    } else if (type === 'IEND') {
      break
    }
    at += 12 + length
  }
  const raw = inflateSync(Buffer.concat(parts))
  const stride = width * channels
  const out = Buffer.alloc(height * stride)
  for (let y = 0; y < height; y += 1) {
    const filter = raw[y * (stride + 1)]
    for (let x = 0; x < stride; x += 1) {
      const left = x >= channels ? out[y * stride + x - channels] : 0
      const up = y > 0 ? out[(y - 1) * stride + x] : 0
      const corner = x >= channels && y > 0 ? out[(y - 1) * stride + x - channels] : 0
      let value = raw[y * (stride + 1) + 1 + x]
      if (filter === 1) value += left
      else if (filter === 2) value += up
      else if (filter === 3) value += (left + up) >> 1
      else if (filter === 4) {
        const guess = left + up - corner
        const [a, b, c] = [Math.abs(guess - left), Math.abs(guess - up), Math.abs(guess - corner)]
        value += a <= b && a <= c ? left : b <= c ? up : corner
      }
      out[y * stride + x] = value & 0xff
    }
  }
  return { width, height, channels, pixels: out }
}

/** What the heatmap's map says it drew for `drawnFor` ("<year>:<sport or all>"; HeatmapMap.tsx): each workout's id with
 * how many of its segments are in view, and how many workouts the map was given. Ids and counts only. That they really
 * are in the picture: heatmapColours. */
async function heatmapDrawn(page, drawnFor, what) {
  const selector = `[data-heatmap-page] [data-map="ready"][data-drawn-for="${drawnFor}"]`
  await seen(page, selector, what, { timeout: 60_000 })
  const map = page.locator(selector)
  const text = (await map.getAttribute('data-drawn')) ?? ''
  const drawn = new Map(text === '' ? [] : text.split(',').map((pair) => pair.split(':').map(Number)))
  return { drawn, lines: Number(await map.getAttribute('data-lines')) }
}

/** The ids `drawn` holds are exactly `ids` (numbers): what differs is counted and named by id, never a place. */
function sameIds(drawn, ids, what) {
  const want = new Set(ids)
  const extra = [...drawn.keys()].filter((id) => !want.has(id))
  const lacking = [...want].filter((id) => !drawn.has(id))
  if (extra.length > 0 || lacking.length > 0) {
    throw new Error(`${what}: drew ${drawn.size} workouts, not the ${want.size} it should (more: ${extra.join(' ') || 'none'}; not drawn: ${lacking.join(' ') || 'none'})`)
  }
}

/** The page's address holds the year, the sport and what is shown at most (no hash: MapLibre's is off), and nothing the browser
 * keeps for the page (its stores, the history entry) holds a number like a position (four decimals or more).
 * What is found is counted, never printed. */
async function noPositionKept(page, what) {
  const url = new URL(page.url())
  const keys = [...url.searchParams.keys()]
  if (url.pathname !== '/heatmap' || url.hash !== '' || keys.some((key) => !['year', 'sport', 'show'].includes(key))) {
    throw new Error(`${what}: the address holds more than the year, the sport and what is shown (${keys.join(', ')}${url.hash ? ', a hash' : ''})`)
  }
  const kept = await page.evaluate(() => {
    const entries = [JSON.stringify(window.history.state)]
    for (const store of [window.localStorage, window.sessionStorage]) {
      for (let i = 0; i < store.length; i += 1) entries.push(`${store.key(i)}=${store.getItem(store.key(i))}`)
    }
    return { count: entries.length, positions: entries.filter((entry) => /\d\.\d{4,}/.test(entry ?? '')).length }
  })
  if (kept.positions !== 0) throw new Error(`${what}: ${kept.positions} of the ${kept.count} things the browser keeps hold a number like a position`)
}

/** The middle pixels of the heatmap's lines: redder than green and blue together, and nowhere next to them a pixel that
 * is further from the map's own colour (so not a line's soft edge). `count` of them, spread over the colours that are
 * there, with the map's own colour (the plain stand-in tiles). Pixels and colours, never a place. */
async function linePixels(page, count) {
  const map = page.locator('[data-heatmap-page] [data-map="ready"]')
  await map.scrollIntoViewIfNeeded()
  const box = await map.boundingBox()
  const image = pngPixels(await map.screenshot())
  const scale = image.width / box.width
  const at = (x, y) => {
    const i = (y * image.width + x) * image.channels
    return [image.pixels[i], image.pixels[i + 1], image.pixels[i + 2]]
  }
  const seenColours = new Map()
  for (let i = 0; i < image.pixels.length; i += image.channels * 97) {
    const key = image.pixels.subarray(i, i + 3).join()
    seenColours.set(key, (seenColours.get(key) ?? 0) + 1)
  }
  const ground = [...seenColours].sort((a, b) => b[1] - a[1])[0][0].split(',').map(Number)
  const away = ([r, g, b]) => Math.abs(r - ground[0]) + Math.abs(g - ground[1]) + Math.abs(b - ground[2])
  const middles = new Map() // pixel number -> what is there
  const edge = Math.round(6 * scale)
  for (let y = edge; y < image.height - edge; y += 1) {
    for (let x = edge; x < image.width - edge; x += 1) {
      const colour = at(x, y)
      if (colour[0] - (colour[1] + colour[2]) / 2 < 25) continue
      const far = away(colour)
      let middle = true
      for (let i = 0; i < 9 && middle; i += 1) middle = away(at(x - 1 + (i % 3), y - 1 + Math.floor(i / 3))) <= far
      if (middle) middles.set(y * image.width + x, { x: (x + 0.5) / scale, y: (y + 0.5) / scale, colour, far })
    }
  }
  // Only where the line goes on in the same colour: at a crossing the count changes from pixel to pixel.
  const found = []
  const near = Math.round(3 * scale)
  for (const [i, one] of middles) {
    let alike = 0
    for (let dy = -near; dy <= near; dy += 1) {
      for (let dx = -near; dx <= near; dx += 1) {
        const other = middles.get(i + dy * image.width + dx)
        if (other !== undefined && other !== one && Math.abs(other.far - one.far) <= 12) alike += 1
      }
    }
    if (alike >= 2) found.push(one)
  }
  found.sort((a, b) => a.far - b.far)
  // Spread over the colours, not over the pixels, the darkest first; each a place of its own, a few pixels from the others
  // (else a picture of few colours gave one pixel a colour, and how many there were depended on the day's workouts).
  const picked = []
  let left = found
  for (let i = count - 1; i >= 0 && left.length > 0; i -= 1) {
    const aim = found[0].far + ((found.at(-1).far - found[0].far) * i) / Math.max(1, count - 1)
    const next = left.reduce((best, one) => (Math.abs(one.far - aim) < Math.abs(best.far - aim) ? one : best))
    picked.unshift(next)
    left = left.filter((one) => Math.hypot(one.x - next.x, one.y - next.y) >= 6)
  }
  return { box, ground, picked }
}

/** Heatmap round 3: the colours are the counts. On pixels in the middle of lines, read from a screenshot: the pointer put
 * there, the map says how many workouts pass (data-under, worked out apart from the picture: heatLines.ts), and the
 * pixel has that count's colour on the scale (heatScale.ts), over the map's own. A place passed once or twice and one
 * passed often are both among them, and look very different. The legend names the same scale. `often`: from how many on. */
async function heatmapColours(page, size, what, often) {
  const map = page.locator('[data-heatmap-page] [data-map="ready"]')
  await map.waitFor({ timeout: 30_000 })
  const said = await map.evaluate((element) => ({ ...element.dataset }))
  const top = Number(said.scaleTop)
  if (said.colour !== 'count') throw new Error(`${what}: the lines are drawn as "${said.colour}", not by count`)
  if (top !== topOf(Number(said.lines))) throw new Error(`${what}: the scale ends at ${top} for ${said.lines} workouts`)
  const legend = await page.locator('[data-heatmap-legend]').getAttribute('data-heatmap-legend')
  if (legend !== legendOf(top).map((tick) => tick.label).join(' ')) throw new Error(`${what}: the legend says "${legend}" for a scale up to ${top}`)
  const { box, ground, picked } = await linePixels(page, 24)
  const read = []
  for (const pixel of picked) {
    // The browser gives the page whole numbers for the pointer's place, half a pixel off the pixel's middle: read round it.
    const around = []
    for (const [dx, dy] of [[0, 0], [1, 0], [0, 1], [1, 1]]) {
      await page.mouse.move(Math.floor(box.x + pixel.x) + dx, Math.floor(box.y + pixel.y) + dy)
      around.push(Number((await map.getAttribute('data-under')) || 0))
    }
    // A line hardly wider than a pixel may cover its middle one not quite: the count's colour, from 70 % of it on.
    const off = (count) => {
      const [r, g, b, a] = colourOf(count, top)
      return Math.min(...[1, 0.9, 0.8, 0.7].map((covered) => Math.max(...[r, g, b].map((part, i) => (
        Math.abs(part * a * covered + ground[i] * (1 - a * covered) - pixel.colour[i]))))))
    }
    // One more or less is let through: the picture counts at whole pixels, the pointer exactly.
    const [least, most] = [Math.max(1, Math.min(...around) - 1), Math.max(...around) + 1]
    const offs = Array.from({ length: most - least + 1 }, (_, i) => off(least + i))
    read.push({ under: Math.max(...around), off: most === 1 ? 255 : Math.min(...offs), red: pixel.colour[0] })
  }
  const wrong = read.filter((one) => one.off > 20)
  const list = read.map((one) => `${one.under}:${one.red}${one.off > 20 ? `(off by ${Math.round(one.off)})` : ''}`).join(' ')
  // A pixel in eight may be wrong: near a crossing a place's count changes within a pixel.
  if (read.length < 8 || wrong.length > read.length / 8) throw new Error(`${what}: ${wrong.length} of ${read.length} pixels don't have their count's colour (count:red ${list})`)
  const few = top > 5 ? 2 : 1 // on the shortest scale 2 are nearly half way
  const once = read.filter((one) => one.under > 0 && one.under <= few && one.off <= 20)
  const usual = read.filter((one) => one.under >= often && one.off <= 20)
  if (once.length === 0 || usual.length === 0) throw new Error(`${what}: no place passed ${once.length === 0 ? 'once or twice' : `${often} times or more`} among the pixels (${list})`)
  const apart = Math.min(...once.map((one) => one.red)) - Math.max(...usual.map((one) => one.red))
  if (!(apart > 40)) throw new Error(`${what}: a place passed often looks like one passed once (count:red ${list})`)
  notes.push(`${size}: ${what}: ${read.length} pixels of lines have the colour of their count (${Math.min(...read.map((one) => one.under))} to `
    + `${Math.max(...read.map((one) => one.under))} workouts, darkest from ${top} on; legend "${legend}")`)
  return top
}

/** The map takes the height the window has (his window: 2000 x 1400), with the legend still in it and nothing under it;
 * it is never lower than it was, and in a low window and on a phone the page still scrolls over it. */
async function heatmapHeight(page, size, screens) {
  const read = () => page.evaluate(() => {
    const box = (selector) => document.querySelector(selector).getBoundingClientRect()
    const map = box('[data-heatmap-page] [data-map]')
    return { map: Math.round(map.height), canvas: Math.round(box('[data-heatmap-page] canvas.maplibregl-canvas').height),
      legend: Math.round(box('[data-heatmap-legend]').bottom + scrollY), page: document.documentElement.scrollHeight, window: innerHeight }
  })
  const problems = []
  const holds = (found, ok, what) => { if (!ok || found.canvas !== found.map) problems.push(`${what}: ${JSON.stringify(found)}`) }
  const { viewport } = SIZES[size]
  if (size === 'phone') {
    const found = await read()
    holds(found, found.map === 448, 'on a phone')
    const touch = await page.locator('[data-heatmap-page] .maplibregl-canvas-container').evaluate((element) => getComputedStyle(element).touchAction)
    if (!touch.includes('pan-y')) problems.push(`on a phone one finger doesn't scroll the page over the map (${touch})`)
  } else {
    try {
      await page.setViewportSize({ width: 2000, height: 1400 })
      await page.waitForTimeout(700)
      const big = await read()
      holds(big, big.map > 900 && big.legend < big.window && big.page <= big.window, 'in a big window')
      await shot(page, screens, size, 'heatmap-big-window')
      await page.setViewportSize({ width: 1280, height: 560 })
      await page.waitForTimeout(700)
      const low = await read()
      holds(low, low.map === 576, 'in a low window')
      await page.mouse.move(700, 450) // on the map
      await page.mouse.wheel(0, 200)
      await page.waitForTimeout(500)
      if ((await page.evaluate(() => scrollY)) === 0) problems.push('in a low window the wheel over the map doesn\'t scroll the page')
      notes.push(`${size}: the heatmap's map is ${big.map} px high in a window of ${big.window}, ${low.map} in one of ${low.window}`)
    } finally {
      await page.evaluate(() => window.scrollTo(0, 0))
      await page.setViewportSize(viewport)
      await page.waitForTimeout(700)
    }
  }
  if (problems.length > 0) throw new Error(`the heatmap's height: ${problems.join('; ')}`)
}

/** The colours of one sport. The made-up athlete's few rides lie elsewhere each day the check runs, and on some days too
 * few pixels of them were fit to read (27 December). So the page gets an answer that is the same every day: rides
 * on streets of its own in open sea, 1, 2, 3, 4, 5, 7, 10 and 45 of them on a street, and more runs on the same
 * streets, which must not count. The page, its map and its colours are the real ones; that the rides of the made-up
 * athlete are drawn, and only they, is checked before. */
async function heatmapOneSport(page, size, screens) {
  const RIDES = 45
  const RUNS = 60
  const street = (n) => Array.from({ length: 21 }, (_, i) => {
    const along = i / 20
    return [-30 + 0.4 * along, 10 - 0.05 * n + 0.03 * along + 0.008 * Math.sin(5 * along + n)]
  })
  const passed = [1, 2, 3, 4, 5, 7, 10, RIDES]
  const lines = [
    ...Array.from({ length: RIDES }, (_, i) => ({ sport: 'ride', segments: passed.flatMap((rides, n) => (i < rides ? [street(n)] : [])) })),
    ...Array.from({ length: RUNS }, () => ({ sport: 'run', segments: passed.map((_, n) => street(n)) })),
  ].map((line, i) => ({ workout_id: i + 1, ...line }))
  const isHeatmap = (url) => url.pathname === '/api/v1/heatmap'
  const same = async (route) => {
    const answer = await route.fetch()
    await route.fulfill({ response: answer, json: { ...(await answer.json()), lines, points: lines.length * 21, pending: false, missing: false, outdated: false, capped: false } })
  }
  await page.route(isHeatmap, same)
  try {
    await go(page, '/heatmap?sport=ride')
    const map = page.locator('[data-heatmap-page] [data-map="ready"][data-drawn-for$=":ride"]')
    await map.waitFor({ timeout: 60_000 })
    if ((await map.getAttribute('data-lines')) !== String(RIDES)) throw new Error('one sport: the map was not given the rides of the fixed answer')
    const top = await heatmapColours(page, size, 'one sport', 10)
    if (top !== topOf(RIDES) || top === topOf(RIDES + RUNS)) throw new Error(`one sport: the scale ends at ${top}, the runs' too`)
    await shot(page, screens, size, 'heatmap-one-sport')
  } finally {
    await page.unroute(isHeatmap, same)
  }
}

/** Heatmap round 3: zoomed in on the place most workouts pass (the wheel on the darkest pixel) until the detailed lines are
 * drawn, then turned and tilted: the colours are the counts there too, on the same scale. */
async function heatmapNear(page, size, screens) {
  const ready = (detail) => (found) => found.map === 'ready' && found.detail === detail
  const scale = await attribute(page, '[data-heatmap-page] [data-map]', 'data-scale-top')
  for (let i = 0; i < 30 && Number((await heatmapState(page)).zoom) < 13.2; i += 1) {
    const { box, picked } = await linePixels(page, 24)
    await page.mouse.move(box.x + picked.at(-1).x, box.y + picked.at(-1).y)
    await page.keyboard.down('Control') // the wheel alone scrolls the page (map/setup.ts)
    await page.mouse.wheel(0, -300)
    await page.keyboard.up('Control')
    await page.waitForTimeout(500)
    await heatmapUntil(page, (found) => found.map === 'ready' && found.detail !== 'loading', 30_000, 'the map zoomed in')
  }
  await heatmapUntil(page, ready('ready'), 30_000, 'the detailed lines near home')
  await heatmapColours(page, size, 'zoomed in, the detailed lines', 8)
  await shot(page, screens, size, 'heatmap-near')
  await page.locator('[data-heatmap-page] canvas.maplibregl-canvas').focus()
  await page.keyboard.press('Shift+ArrowLeft') // 15 degrees
  await page.waitForTimeout(700)
  await page.keyboard.press('Shift+ArrowUp') // and tilted
  await page.waitForTimeout(1_000)
  await heatmapUntil(page, ready('ready'), 30_000, 'the turned view')
  const after = await heatmapColours(page, size, 'turned and tilted', 8)
  if (String(after) !== scale) throw new Error(`the scale changed with the view: ${scale}, then ${after}`)
  await shot(page, screens, size, 'heatmap-turned')
}

/** Heatmap round 3: the graphics context lost and given back (a phone that slept does it): the page says so, the map
 * comes back by itself, the lines with it. */
async function heatmapLost(page, size, often) {
  const context = (action) => page.locator('[data-heatmap-page] canvas.maplibregl-canvas').evaluate((canvas, name) => {
    globalThis.__lose ??= canvas.getContext('webgl2').getExtension('WEBGL_lose_context')
    globalThis.__lose[name]()
  }, action)
  await context('loseContext')
  await seen(page, '[data-heatmap-state="map-lost"]', 'the lost map said')
  await context('restoreContext')
  await seen(page, '[data-heatmap-state="map-lost"]', 'the lost map\'s notice to go', { state: 'detached' })
  await heatmapColours(page, size, 'the graphics context lost and back', often)
}

/** Heatmap round 3: a graphics card that can't draw into the count's picture: the plain lines, no legend, no error. */
async function heatmapPlain(page, size, screens, drawnFor) {
  const other = await page.context().newPage()
  tracked(other)
  await workersListen(other)
  try {
    await other.addInitScript(() => {
      const { prototype } = WebGL2RenderingContext
      const real = prototype.texStorage2D
      prototype.texStorage2D = function texStorage2D(...given) {
        if (given[2] === this.R8) throw new Error('not on this graphics card')
        return real.apply(this, given)
      }
    })
    await go(other, '/heatmap')
    const { drawn } = await heatmapDrawn(other, drawnFor, 'the heatmap without the count')
    const said = await other.locator('[data-heatmap-page] [data-map]').getAttribute('data-colour')
    if (said !== 'lines') throw new Error(`without the count's picture the lines are drawn as "${said}"`)
    if ((await other.locator('[data-heatmap-legend]').count()) !== 0) throw new Error('the plain lines have a legend of the count')
    if (drawn.size === 0 || (await linePixels(other, 8)).picked.length === 0) throw new Error('the plain lines are not in the picture')
    await shot(other, screens, size, 'heatmap-plain')
    const opened = await openALine(other, size)
    if (!drawn.has(opened)) throw new Error(`a plain line opened workout ${opened}, which the map didn't say it drew`)
    await workoutSettled(other, opened)
    notes.push(`${size}: a graphics card that can't count: ${drawn.size} workouts drawn as plain lines, a line opens its workout`)
  } finally {
    await other.close()
  }
}

/** A click (on the phone a tap) on a pixel of a drawn line, the reddest one on the map (a line few workouts pass, over the
 * plain stand-in tiles): the workout page it opens. The pixel is used, never printed. */
async function openALine(page, size) {
  const { best, box, scale } = await reddest(page)
  if (best.x < 0) throw new Error('no pixel of a line was found on the heatmap')
  const at = { x: box.x + best.x / scale, y: box.y + best.y / scale }
  if (size === 'phone') await page.touchscreen.tap(at.x, at.y)
  else await page.mouse.click(at.x, at.y)
  await page.waitForURL(/\/workouts\/\d+$/, { timeout: 20_000 })
  return Number(new URL(page.url()).pathname.split('/').at(-1))
}

/** The pixel of the heatmap that is most likely a line's; ``best.x`` below 0: none is in view. */
async function reddest(page) {
  const map = page.locator('[data-heatmap-page] [data-map="ready"]')
  const image = pngPixels(await map.screenshot())
  const box = await map.boundingBox()
  const scale = image.width / box.width
  const edge = Math.round(4 * scale)
  let best = { red: 40, x: -1, y: -1 } // at least this much redder than green and blue together
  for (let y = edge; y < image.height - edge; y += 1) {
    for (let x = edge; x < image.width - edge; x += 1) {
      const i = (y * image.width + x) * image.channels
      const red = image.pixels[i] - (image.pixels[i + 1] + image.pixels[i + 2]) / 2
      if (red > best.red) best = { red, x, y }
    }
  }
  return { best, box, scale }
}

/** Step 7c, phase C: the heatmap with the made-up athlete. The first view (the year of the last workout, where most
 * lines are: the trip abroad is counted as away), the lines in view read from what the map says: never the
 * indoor virtual ride (which has a stored line) and of the car drive only its training segments (it has a cut
 * one); a sport and a year from the pickers changing what is drawn (the year: two workouts moved back a year for
 * the step); a click or a tap on a line opening its workout; pending (asked again as a poll: a failed one reloads
 * nothing, and the line appears by itself) and missing (not asked again) said; the address holding the year and the
 * sport at most, and nothing kept in the browser; every call for the heatmap asking for a year and nothing else. */
async function heatmapPage(page, size, screens) {
  fixture('clear')
  const facts = JSON.parse(fixture('heatmap-facts', extras.start, extras.days, extras.car, extras.virtual).trim().split('\n').at(-1))
  if (!facts.virtual_line || !facts.car_cut || !(facts.car_route_segments > 0)) {
    throw new Error(`the made-up athlete can't show what the heatmap leaves out (${JSON.stringify({ ...facts, years: undefined })})`)
  }
  const lineYears = Object.keys(facts.years).sort()
  const of = (y, sport = null) => Object.entries(facts.years[y] ?? {})
    .filter(([, found]) => sport === null || found === sport).map(([id]) => Number(id))
  // The years each part of the step needs, from the facts (a span across New Year moves them apart): the page's
  // default (that of the newest workout with a line), the car drive's, the run's (pending and missing), and one with lines for the
  // sport and the click (the default, else the car drive's).
  const year = String(facts.last_year)
  const yearOf = (id) => lineYears.find((y) => of(y).includes(id))
  const carYear = yearOf(extras.car)
  const runYear = yearOf(extras.run)
  if (carYear === undefined || runYear === undefined) throw new Error('the car drive or the run has no line on the heatmap')
  const busy = of(year).length > 0 ? year : carYear
  // The colours need places passed often: in January the default year has one line or two (2 Jan 2027).
  const fullest = lineYears.reduce((most, y) => (of(y).length > of(most).length ? y : most), year)
  const sport = of(busy, 'ride').length > 0 ? 'ride' : facts.years[busy][String(of(busy)[0])]
  const atYear = (y, chosen = null) => `/heatmap${y === year ? '' : `?year=${y}`}${chosen === null ? '' : `${y === year ? '?' : '&'}sport=${chosen}`}`
  const trip = new Set(facts.trip)
  const home = (ids) => ids.filter((id) => !trip.has(id))
  if (lineYears.some((y) => of(y).includes(extras.virtual))) throw new Error('the reader gives the indoor virtual ride a line')
  const calls = []
  const asked = (request) => {
    const url = new URL(request.url())
    if (url.pathname === '/api/v1/heatmap') calls.push(url.search)
  }
  page.on('request', asked)
  const workerChecks = () => policySeen.get(`${size}: the map worker`) ?? 0
  try {
    // The first view: the last workout's year, all sports, where most lines are.
    const workersBefore = workerChecks()
    await go(page, '/heatmap')
    const first = await heatmapDrawn(page, `${year}:all`, 'the heatmap of the last workout\'s year')
    if ((await page.locator('select[name="year"]').inputValue()) !== year) throw new Error('the year picker doesn\'t show the last workout\'s year')
    if (first.lines !== of(year).length) throw new Error(`the map was given ${first.lines} workouts, not the year's ${of(year).length}`)
    sameIds(first.drawn, home(of(year)), 'the first view')
    const away = Number(await page.locator('[data-heatmap-away]').getAttribute('data-heatmap-away'))
    if (away !== of(year).length - home(of(year)).length) throw new Error(`the page says ${away} workouts are away, not the trip's`)
    const viewSaid = await page.locator('[data-heatmap-view]').getAttribute('data-heatmap-view')
    if (viewSaid !== 'most') throw new Error(`the first view is said to be "${viewSaid}", not where most of the lines are`)
    if (first.drawn.has(extras.virtual)) throw new Error('the indoor virtual ride is drawn')
    if (carYear === year && first.drawn.get(extras.car) !== facts.car_route_segments) {
      throw new Error(`the car drive has ${first.drawn.get(extras.car) ?? 0} segments drawn, not its ${facts.car_route_segments} training ones`)
    }
    await Promise.all(policyChecks.splice(0))
    if (!(workerChecks() > workersBefore)) throw new Error('the heatmap\'s map worker was not seen: its policy was not checked')
    await noPositionKept(page, 'the first view')
    await heatmapNewYear(page, size, screens, year, first.lines)
    await go(page, '/heatmap')
    await heatmapDrawn(page, `${year}:all`, 'the heatmap after the made-up New Year')
    await northArrow(page, '[data-heatmap-page]', size, 'the heatmap')
    await noSidewaysScroll(page, 'the heatmap')
    notes.push(`${size}: the heatmap of ${year} drew ${first.drawn.size} of its ${first.lines} workouts in the first view `
      + `(${away} on the trip are away from it); the car drive's ${facts.car_route_segments} training segments, its cut one not`)
    await shot(page, screens, size, 'heatmap')
    await heatmapHeight(page, size, screens)
    if (size === 'desktop') {
      // A drag pans the map: the address stays as it was.
      const box = await page.locator('[data-heatmap-page] [data-map="ready"]').boundingBox()
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
      await page.mouse.down()
      await page.mouse.move(box.x + box.width / 2 + 120, box.y + box.height / 2 + 60, { steps: 8 })
      await page.mouse.up()
      await page.waitForTimeout(500)
      await noPositionKept(page, 'a pan')
      if (new URL(page.url()).search !== '') throw new Error('a pan changed the address')
    }
    if (fullest !== year) {
      await go(page, atYear(fullest))
      await heatmapDrawn(page, `${fullest}:all`, 'the year with the most lines')
    }
    await heatmapColours(page, size, size === 'desktop' && fullest === year ? 'the heatmap, panned' : `the heatmap of ${fullest}`, 8)
    await heatmapLost(page, size, 8)
    await heatmapNear(page, size, screens)
    if (size === 'desktop') await heatmapPlain(page, size, screens, `${year}:all`)
    // The year the car drive is in, when that is another one: its training segments only.
    if (carYear !== year) {
      await go(page, `/heatmap?year=${carYear}`)
      const car = await heatmapDrawn(page, `${carYear}:all`, 'the car drive\'s year')
      if (car.drawn.get(extras.car) !== facts.car_route_segments) throw new Error('the car drive\'s cut segment is drawn, or a training one not')
      if (car.drawn.has(extras.virtual)) throw new Error('the indoor virtual ride is drawn')
      await go(page, '/heatmap')
    }
    // One sport, from the picker: the address says it, and only its workouts are drawn.
    if (busy !== year) await go(page, atYear(busy))
    await heatmapDrawn(page, `${busy}:all`, 'a year with lines')
    await page.locator('select[name="sport"]').selectOption(sport)
    await page.waitForURL((url) => url.pathname + url.search === atYear(busy, sport))
    const one = await heatmapDrawn(page, `${busy}:${sport}`, 'one sport of the year')
    sameIds(one.drawn, home(of(busy, sport)), 'one sport')
    if (one.lines !== of(busy, sport).length) throw new Error(`the map was given ${one.lines} workouts of the sport, not ${of(busy, sport).length}`)
    // A count behind a filter names it, with the whole and the way back: it was read as all there is.
    const count = await page.locator('[data-heatmap-count]').innerText()
    const label = await page.locator('select[name="sport"] option:checked').innerText()
    const whole = `Only ${label}: ${one.lines} of ${of(busy).length} workout${of(busy).length === 1 ? '' : 's'} in ${busy}.`
    if (!count.startsWith(whole)) throw new Error(`one sport's count reads "${count}", not "${whole}"`)
    if ((await page.locator('[data-all-sports]').getAttribute('href')) !== atYear(busy)) throw new Error('"Show all sports" leads elsewhere')
    await noPositionKept(page, 'one sport')
    await shot(page, screens, size, 'heatmap-ride')
    await heatmapOneSport(page, size, screens)
    await go(page, atYear(busy, sport))
    await heatmapDrawn(page, `${busy}:${sport}`, 'one sport of the year again')
    await page.locator('select[name="sport"]').selectOption('')
    await page.waitForURL((url) => url.pathname + url.search === atYear(busy))
    const again = await heatmapDrawn(page, `${busy}:all`, 'all sports again')
    // A line clicked (tapped): its workout's page.
    const opened = await openALine(page, size)
    if (!again.drawn.has(opened)) throw new Error(`a line opened workout ${opened}, which the map didn't say it drew`)
    await seen(page, `[data-workout-page="${opened}"]`, 'the page of a line\'s workout')
    await workoutSettled(page, opened)
    // Another year, from the picker (two workouts moved back a year for it): its lines only.
    const moved = JSON.parse(fixture('heatmap-lastyear').trim().split('\n').at(-1))
    try {
      await go(page, '/heatmap') // the year list comes from "me": a page load reads it again
      await heatmapDrawn(page, `${year}:all`, 'the heatmap with two workouts moved back a year')
      await page.locator('select[name="year"]').selectOption(String(moved.year))
      await page.waitForURL(new RegExp(`/heatmap\\?year=${moved.year}$`))
      const earlier = await heatmapDrawn(page, `${moved.year}:all`, 'the earlier year')
      sameIds(earlier.drawn, moved.moved, 'the earlier year')
      await noPositionKept(page, 'the earlier year')
      await shot(page, screens, size, 'heatmap-year')
      // Every year, from the picker (heatmap round 2): the address says `all`, and the map is given every year's lines.
      const every = lineYears.flatMap((y) => of(y))
      await page.locator('select[name="year"]').selectOption('all')
      await page.waitForURL(/\/heatmap\?year=all$/)
      const all = await heatmapDrawn(page, 'all:all', 'every year')
      if (all.lines !== every.length) throw new Error(`the map was given ${all.lines} workouts for every year, not ${every.length}`)
      sameIds(all.drawn, home(every), 'every year')
      const said = await page.locator('[data-heatmap-count]').innerText()
      if (!said.includes(`${every.length} workouts in all years`)) throw new Error(`every year's count reads ${JSON.stringify(said.slice(0, 80))}`)
      await noPositionKept(page, 'every year')
      notes.push(`${size}: every year from the picker: the map was given all ${every.length} workouts, two of them a year back`)
      await shot(page, screens, size, 'heatmap-all-years')
      await page.locator('select[name="year"]').selectOption(year)
      await page.waitForURL(new RegExp(`/heatmap\\?year=${year}$`))
      const back = await heatmapDrawn(page, `${year}:all`, 'the last year again')
      if (moved.moved.some((id) => back.drawn.has(id))) throw new Error('a workout of the earlier year is drawn in the last one')
    } finally {
      fixture('heatmap-restore', ...moved.moved)
    }
    await heatmapPending(page, size, screens, runYear, atYear(runYear))
    await heatmapMissing(page, size, screens, runYear, atYear(runYear), calls)
    const wrong = calls.filter((search) => !/^(\?year=\d{4})?$/.test(search)).length
    if (calls.length === 0 || wrong > 0) throw new Error(`${wrong} of the ${calls.length} calls for the heatmap asked for more than a year`)
    if (!calls.includes('')) throw new Error('no call for the heatmap asked for every year')
    notes.push(`${size}: ${calls.length} calls for the heatmap, each asking for a year (or none: every year) and nothing else`)
  } finally {
    page.off('request', asked)
  }
}

// A made-up long history of explored squares round a place at sea: a full block, a wider patch with holes, a ride out
// and back, and a trip.
const MANY_SQUARES = (() => {
  const [c, r] = [7300, 6100]
  const found = new Map()
  const add = (x, y, workouts) => found.set(`${x}:${y}`, [c + x, r + y, workouts])
  for (let x = -9; x <= 9; x += 1) for (let y = -8; y <= 8; y += 1) if ((x * 7 + y * 13) % 5 !== 0 && Math.abs(x) + Math.abs(y) < 14) add(x, y, 2)
  for (let x = -3; x <= 3; x += 1) for (let y = -3; y <= 3; y += 1) add(x, y, 1206 - 90 * (Math.abs(x) + Math.abs(y)))
  for (let n = 0; n < 60; n += 1) add(9 + n, Math.round(4 * Math.sin(n / 7)), 1)
  for (let n = 0; n < 14; n += 1) add(700 + n, 260 + (n % 3), 1)
  const squares = [...found.values()].sort((a, b) => a[0] - b[0] || a[1] - b[1])
  return {
    year: 2026, sport: null, total: squares.length, new: 38, block: 7, sports: ['ride', 'run', 'walk_hike'],
    capped: false, pending: false, missing: false,
    squares: {
      column: squares.map(([x]) => x), row: squares.map(([, y]) => y), workouts: squares.map(([, , n]) => n),
      in_year: squares.map(([, , n]) => Math.ceil(n / 9)), first: squares.map(() => 0), newest: squares.map(([, , n]) => (n === 1 ? 0 : 1)),
    },
    visits: [{ workout_id: 1, day: '2017-05-03' }, { workout_id: 2, day: '2026-12-27' }],
  }
})()

/** The explored map, drawn for `drawnFor` ("<year>:<sport or all>"): how many squares it drew, and the line over it. */
async function exploredDrawn(page, drawnFor, what) {
  const selector = `[data-heatmap-show="explored"] [data-map="ready"][data-drawn-for="${drawnFor}"]`
  await seen(page, selector, what, { timeout: 60_000 })
  return { squares: Number(await page.locator(selector).getAttribute('data-squares')),
    said: (await page.locator('[data-explored]').getAttribute('data-explored')).split(':') }
}

/** A place on the explored map in the middle of some violet (`violet`), or with none near it, away from its corners.
 * Pixels and colours, never a place of the world. */
async function exploredPixel(page, violet) {
  const map = page.locator('[data-heatmap-show="explored"] [data-map="ready"]')
  await map.scrollIntoViewIfNeeded()
  const box = await map.boundingBox()
  const image = pngPixels(await map.screenshot())
  const scale = image.width / box.width
  const isViolet = (x, y) => {
    const i = (y * image.width + x) * image.channels
    return image.pixels[i + 2] - image.pixels[i + 1] > 30 && image.pixels[i] - image.pixels[i + 1] > 5
  }
  const near = Math.round(3 * scale)
  const [edgeX, top, bottom] = [Math.round(20 * scale), Math.round(190 * scale), Math.round(60 * scale)]
  for (let y = top; y < image.height - bottom; y += 3) {
    for (let x = edgeX; x < image.width - edgeX; x += 3) {
      if ([[0, 0], [near, 0], [-near, 0], [0, near], [0, -near], [near, near], [-near, -near]].every(([dx, dy]) => isViolet(x + dx, y + dy) === violet)) {
        return { x: box.x + x / scale, y: box.y + y / scale }
      }
    }
  }
  throw new Error(`no ${violet ? 'violet' : 'bare'} place on the explored map`)
}

async function press(page, size, at) {
  if (size === 'phone') await page.touchscreen.tap(at.x, at.y)
  else await page.mouse.click(at.x, at.y)
}

/** The words of the square picked are those of a square of `answer`. */
async function squareSaid(page, answer, what) {
  const open = answer.pending || answer.missing ? ' so far' : ''
  const top = answer.sport === null ? '' : `Only ${{ ride: 'Ride' }[answer.sport]} `
  const words = page.locator('[data-square="visited"]')
  await words.waitFor({ timeout: 10_000 })
  const [workouts, inYear] = (await page.locator('[data-picked]').getAttribute('data-picked')).split('/').map(Number)
  const links = await words.locator('a').evaluateAll((found) => found.map((a) => Number(a.getAttribute('href').split('/').at(-1))))
  const text = (await words.innerText()).replace(/\s+/g, ' ')
  const { squares, visits } = answer
  const fits = squares.column.filter((_, i) => squares.workouts[i] === workouts && squares.in_year[i] === inYear
    && visits[squares.first[i]].workout_id === links[0] && visits[squares.newest[i]].workout_id === links.at(-1)).length
  if (!(fits > 0)) throw new Error(`${what}: no square of the answer has ${workouts} workouts, ${inYear} in the year, and these links`)
  if (!text.startsWith(`${top}First visit${open}: `) || (links.length === 2) !== text.includes(`Newest visit${open}: `)
    || !text.includes(`${workouts.toLocaleString('en-GB')} workout${workouts === 1 ? '' : 's'} passed here${open}`)) throw new Error(`${what}: a square reads "${text}"`)
  return links
}

/** The heatmap's "Explored" (see the top of this file). */
async function exploredPage(page, size, screens) {
  fixture('clear')
  const spread = JSON.parse(fixture('heatmap-years').trim().split('\n').at(-1))
  const calls = []
  const asked = (request) => {
    const url = new URL(request.url())
    if (/^\/api\/v1\/(explored|heatmap)/.test(url.pathname)) calls.push(url.pathname + url.search)
  }
  const answerOf = (search) => page.evaluate(async (query) => (await fetch(`/api/v1/explored${query}`)).json(), search)
  try {
    await go(page, '/heatmap')
    await seen(page, '[data-heatmap-show="lines"] [data-map="ready"]', 'the lines')
    const year = (await page.locator('[data-heatmap-page]').getAttribute('data-heatmap-page')).split(':')[0]
    await page.waitForTimeout(500)
    calls.length = 0
    page.on('request', asked)
    await page.locator('[data-choice="explored"]').click()
    await page.waitForURL(/\/heatmap\?show=explored$/)
    const first = await exploredDrawn(page, `${year}:all`, 'the squares of the last year')
    await page.waitForTimeout(300)
    if (calls.join() !== `/api/v1/explored?year=${year}`) throw new Error(`the squares were asked for with ${calls.join(', ')}`)
    const answer = await answerOf(`?year=${year}`)
    if (first.squares !== answer.total || first.said.join(':') !== `${answer.total}:${answer.new}:${answer.block}`) throw new Error('the map and its line are not the answer\'s')
    const line = await page.locator('[data-explored]').innerText()
    if (!line.includes(`Largest block: ${answer.block} x ${answer.block}.`)) throw new Error(`the line over the map reads "${line}"`)
    await noPositionKept(page, 'the squares')
    await noSidewaysScroll(page, 'the explored map')
    await shot(page, screens, size, 'explored')

    // A tap on a square, and on a place without one. Neither asks for anything.
    calls.length = 0
    await press(page, size, await exploredPixel(page, true))
    await squareSaid(page, answer, 'a square tapped')
    await shotHere(page, screens, size, 'explored-square')
    await page.locator('[data-square-close]').click()
    await page.locator('[data-square]').waitFor({ state: 'detached' })
    await press(page, size, await exploredPixel(page, false))
    await page.locator('[data-square="none"]').waitFor()
    const nobody = await page.locator('[data-square]').innerText()
    if (nobody.trim() !== `No workout was in this square in ${year}.`) throw new Error(`a bare square reads "${nobody}"`)
    await page.keyboard.press('Escape')
    await page.locator('[data-square]').waitFor({ state: 'detached' })
    if (calls.length > 0) throw new Error('a tap asked the server for something')
    await noPositionKept(page, 'a square tapped')

    // The keyboard alone: from the sport to the map, Enter on its middle, the words' link next in the order.
    if (size === 'desktop') {
      await page.locator('select[name="sport"]').focus()
      await page.keyboard.press('Tab')
      await page.locator('[data-map-cross]').waitFor()
      for (let n = 0; n < 12 && (await page.locator('[data-square="visited"]').count()) === 0; n += 1) {
        await page.keyboard.press('Enter')
        await page.locator('[data-square]').waitFor()
        if ((await page.locator('[data-square="visited"]').count()) === 0) await page.keyboard.press(['ArrowLeft', 'ArrowUp', 'ArrowRight', 'ArrowRight', 'ArrowDown', 'ArrowDown', 'ArrowLeft', 'ArrowLeft'][n % 8])
        await page.waitForTimeout(600)
      }
      const links = await squareSaid(page, answer, 'a square picked by the keyboard')
      await shotHere(page, screens, size, 'explored-keyboard')
      let reached = ''
      for (let n = 0; n < 8 && reached !== `/workouts/${links[0]}`; n += 1) {
        await page.keyboard.press('Tab')
        reached = await page.evaluate(() => document.activeElement?.getAttribute('href') ?? '')
      }
      if (reached !== `/workouts/${links[0]}`) throw new Error('the keyboard doesn\'t come to the first visit\'s link')
      await page.keyboard.press('Enter')
      await workoutSettled(page, links[0])
      await page.goBack()
      await exploredDrawn(page, `${year}:all`, 'the squares again, back from a workout')
    }

    // Every year, then one sport: its own numbers, in the address too.
    await page.locator('select[name="year"]').selectOption('all')
    await page.waitForURL(/\/heatmap\?year=all&show=explored$/)
    const every = await exploredDrawn(page, 'all:all', 'every year')
    if (!(every.squares >= first.squares) || every.said[1] !== '') throw new Error('every year has fewer squares than one, or new ones')
    await shot(page, screens, size, 'explored-all-years')
    await page.locator('select[name="sport"]').selectOption('ride')
    await page.waitForURL(/\/heatmap\?year=all&sport=ride&show=explored$/)
    const rides = await exploredDrawn(page, 'all:ride', 'the rides\' squares')
    if (rides.squares !== (await answerOf('?sport=ride')).total) throw new Error('the rides\' squares are not the answer\'s')
    if (!(await page.locator('[data-explored]').innerText()).startsWith('Only Ride: ')) throw new Error('the line doesn\'t name the sport')
    await noPositionKept(page, 'one sport\'s squares')
    await shot(page, screens, size, 'explored-ride')
    await press(page, size, await exploredPixel(page, true))
    await squareSaid(page, await answerOf('?sport=ride'), 'a square of the rides')
    await shotHere(page, screens, size, 'explored-ride-square')
    await page.locator('[data-square-close]').click()
    await page.locator('[data-square]').waitFor({ state: 'detached' })
    await page.locator('[data-all-sports]').click()
    await page.waitForURL(/\/heatmap\?year=all&show=explored$/)
    // The switch back keeps the year.
    await page.locator('[data-choice="lines"]').click()
    await page.waitForURL(/\/heatmap\?year=all$/)
    await heatmapDrawn(page, 'all:all', 'the lines again')

    // A year without any, and the squares still being worked out: said, and there by themselves.
    await go(page, '/heatmap?year=1990&show=explored')
    await exploredDrawn(page, '1990:all', 'a year without a square')
    if ((await page.locator('[data-explored]').innerText()).trim() !== 'No squares in 1990.') throw new Error('an empty year isn\'t said')
    fixture('explored-pending')
    await go(page, '/heatmap?year=all&show=explored')
    await exploredDrawn(page, 'all:all', 'the map while the squares are worked out')
    await seen(page, '[data-heatmap-state="pending"]', 'the squares said to be coming')
    await press(page, size, await exploredPixel(page, false))
    await page.locator('[data-square="none"]').waitFor()
    const open = (await page.locator('[data-square]').innerText()).trim()
    if (open !== 'No workout found in this square so far.') throw new Error(`a square still to come reads "${open}"`)
    await page.locator('[data-square-close]').click()
    if ((await page.locator('[data-explored]').innerText()).trim() !== 'No squares so far.') throw new Error('squares still to come are said to be none')
    await shot(page, screens, size, 'explored-pending')
    fixture('work')
    await seen(page, `[data-explored^="${every.squares}:"]`, 'the squares to come by themselves', { timeout: 60_000 })
    await seen(page, '[data-heatmap-state="pending"]', 'the notice to go', { state: 'detached' })

    const wrong = calls.filter((call) => !/^\/api\/v1\/(explored(\?(year=\d{4}|sport=\w+|year=\d{4}&sport=\w+))?|heatmap(\?year=\d{4})?)$/.test(call)).length
    if (wrong > 0) throw new Error(`${wrong} calls asked for more than a year and a sport`)

    // A workout that was first somewhere: its own line, and the way to the map.
    const newest = await answerOf('')
    const firstId = newest.visits[newest.squares.first[0]].workout_id
    await go(page, `/workouts/${firstId}`)
    await workoutSettled(page, firstId)
    const own = page.locator('[data-new-squares]')
    await own.waitFor()
    if (!/^[\d,]+ new squares? on your explored map\.$/.test((await own.innerText()).trim())) throw new Error(`a workout's line reads "${await own.innerText()}"`)
    await shot(page, screens, size, 'explored-workout')
    await own.locator('a').click()
    await page.waitForURL(/\/heatmap\?year=\d{4}&show=explored$/)
    await seen(page, '[data-heatmap-show="explored"] [data-map="ready"]', 'the explored map of the workout\'s year')
  } finally {
    page.off('request', asked)
    fixture('heatmap-years-restore', spread.back1.join(','), spread.back2.join(','))
    fixture('clear')
  }
  await exploredMany(page, size, screens)
}

/** The made-up long history: the words with large numbers, the pictures, and more squares than one map shows. */
async function exploredMany(page, size, screens) {
  const isExplored = (url) => url.pathname === '/api/v1/explored'
  let found = MANY_SQUARES
  const made = (route) => route.fulfill({ json: found })
  const reached = { sport: null, measure: 'squares', goal: 500, name: null, day: '2026-12-27', workout_id: extras.run }
  const withSquares = async (route) => {
    const answer = await route.fetch()
    const json = await answer.json()
    await route.fulfill({ response: answer, json: { ...json, milestones: [...json.milestones.slice(0, 2), reached] } })
  }
  await page.route(isExplored, made)
  await page.route('**/api/v1/home', withSquares)
  try {
    for (const scheme of ['light', 'dark']) {
      await page.emulateMedia({ colorScheme: scheme })
      await go(page, '/heatmap?year=2026&show=explored')
      await exploredDrawn(page, '2026:all', `the long history, ${scheme}`)
      const line = (await page.locator('[data-explored]').innerText()).replace(/\s+/g, ' ')
      if (!line.startsWith(`${found.total} squares, 38 of them new in 2026. Largest block: 7 x 7. The map starts where you pass most: 14 squares are far from there`)) throw new Error(`the long history reads "${line}"`)
      await shot(page, screens, size, `explored-many-${scheme}`)
      await press(page, size, await exploredPixel(page, true))
      await squareSaid(page, found, 'a square of the long history')
      await noSidewaysScroll(page, 'a square of the long history')
      await shotHere(page, screens, size, `explored-many-square-${scheme}`)
      await go(page, '/')
      await seen(page, '[data-home-milestone="all:squares:500"]', 'the milestone on Home')
      const words = (await page.locator('[data-home-milestone="all:squares:500"]').innerText()).trim()
      if (!words.startsWith('All sports: 500 squares explored, ')) throw new Error(`the milestone on Home reads "${words}"`)
      if (screens) await page.locator('[data-home="milestones"]').screenshot({ path: join(screens, `${size}-explored-home-${scheme}.png`) })
    }
    await page.emulateMedia({ colorScheme: 'light' })
    found = { ...MANY_SQUARES, year: null, new: null, total: 21_412, capped: true, missing: true }
    await go(page, '/heatmap?year=all&show=explored')
    await exploredDrawn(page, 'all:all', 'more squares than one map shows')
    for (const state of ['capped', 'missing']) await seen(page, `[data-heatmap-state="${state}"]`, `the squares said to be ${state}`)
    await unfold(page, '[data-heatmap-page]')
    await noSidewaysScroll(page, 'the explored map with every note')
    await shot(page, screens, size, 'explored-notes')
    await press(page, size, await exploredPixel(page, true))
    await squareSaid(page, found, 'a square while some workouts are missing')
    await shotHere(page, screens, size, 'explored-so-far-square')
  } finally {
    await page.emulateMedia({ colorScheme: 'light' })
    await page.unroute(isExplored, made)
    await page.unroute('**/api/v1/home', withSquares)
  }
}

/** After New Year with only an indoor workout so far (1 Jan 2027: the page opened on an empty map): the page still opens
 * on the last year with a line, and the new year is in the list. */
async function heatmapNewYear(page, size, screens, year, lines) {
  const next = Number(year) + 1
  const isMe = (url) => url.pathname === '/api/v1/me'
  const later = async (route) => {
    const answer = await route.fetch()
    const body = await answer.json()
    return route.fulfill({ response: answer, json: { ...body, last_workout_day: `${next}-01-02` } })
  }
  await page.route(isMe, later)
  try {
    await go(page, '/heatmap')
    const found = await heatmapDrawn(page, `${year}:all`, 'the heatmap after New Year, before the first outdoor workout')
    if (found.lines !== lines) throw new Error(`after New Year the map was given ${found.lines} workouts, not ${lines}`)
    const choices = await page.locator('select[name="year"] option').evaluateAll((all) => all.map((one) => one.value))
    if (!choices.includes(String(next))) throw new Error('the new year is not in the list of years')
    await shot(page, screens, size, 'heatmap-new-year')
  } finally {
    await page.unroute(isMe, later)
  }
}

/** A line not worked out yet, with a recompute waiting: the page says so and asks again by itself, as a poll every
 * half minute (review of 7c, S4: two polls answered with an HTML 502, at least 25 s apart; neither reloads anything,
 * the map stays); when the worker has made the line it is drawn, with no page load. */
async function heatmapPending(page, size, screens, year, path) {
  fixture('unroute', extras.run)
  let rerouted = false
  let loads = 0
  const counted = (request) => {
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) loads += 1
  }
  const isHeatmap = (url) => url.pathname === '/api/v1/heatmap'
  let refused = 0
  const refusedAt = []
  const tunnelError = (route) => {
    refused += 1
    refusedAt.push(Date.now())
    return route.fulfill({ status: 502, contentType: 'text/html', body: '<!doctype html><title>502 Bad Gateway</title><h1>Bad gateway</h1>' })
  }
  try {
    await go(page, path)
    page.on('request', counted)
    await seen(page, '[data-heatmap-state="pending"]', 'a line said to be pending')
    const { drawn } = await heatmapDrawn(page, `${year}:all`, 'the heatmap while a line is pending')
    if (drawn.has(extras.run)) throw new Error('the pending workout is drawn')
    await shot(page, screens, size, 'heatmap-pending')
    await page.route(isHeatmap, tunnelError)
    try {
      expected = [{ status: 502, path: '/api/v1/heatmap' }]
      await until(() => refused >= 2, 80_000, 'two heatmap polls answered with the tunnel\'s error page')
      const apart = refusedAt[1] - refusedAt[0]
      if (apart < 25_000) throw new Error(`the heatmap was polled ${Math.round(apart / 1000)} s apart, not every half minute`)
      await page.waitForTimeout(500)
      if (loads !== 0) throw new Error(`a failed poll of the heatmap loaded the page again (${loads} loads)`)
      await seen(page, '[data-heatmap-state="pending"]', 'the pending notice kept after a failed poll')
      if ((await page.locator('[data-heatmap-page] [data-map="ready"]').count()) !== 1) throw new Error('the map went with a failed poll')
    } finally {
      await page.unroute(isHeatmap, tunnelError)
      expected = []
    }
    fixture('reroute', extras.run)
    rerouted = true
    const end = Date.now() + 60_000
    for (;;) {
      const text = await page.evaluate(() => document.querySelector('[data-heatmap-page] [data-map="ready"]')?.getAttribute('data-drawn') ?? '')
      if (text.split(',').some((pair) => pair.startsWith(`${extras.run}:`))) break
      if (Date.now() > end) throw new Error('the line worked out was not drawn within 60 s')
      await page.waitForTimeout(500)
    }
    await seen(page, '[data-heatmap-state="pending"]', 'the pending notice to go', { state: 'detached' })
    if (loads !== 0) throw new Error('the page was loaded again for the line to appear')
    notes.push(`${size}: the heatmap asked again while a line was pending, ${Math.round((refusedAt[1] - refusedAt[0]) / 1000)} s apart; `
      + `${refused} polls answered with an HTML 502 reloaded nothing`)
  } finally {
    page.off('request', counted)
    if (!rerouted) fixture('reroute', extras.run) // later steps need the run's line
  }
}

/** A line not worked out, and nothing waiting to make it: the page says it comes with the next update, the rest
 * is drawn, and the heatmap is not asked for again. */
async function heatmapMissing(page, size, screens, year, path, calls) {
  fixture('noroute', extras.run)
  try {
    await go(page, path)
    await seen(page, '[data-heatmap-state="missing"]', 'a line said to be missing')
    const { drawn } = await heatmapDrawn(page, `${year}:all`, 'the heatmap with a line missing')
    if (drawn.has(extras.run)) throw new Error('the missing workout is drawn')
    if ((await page.locator('[data-heatmap-state="pending"]').count()) !== 0) throw new Error('a missing line is said to be pending')
    const before = calls.length
    await page.waitForTimeout(35_000) // more than a poll's half minute
    if (calls.length !== before) throw new Error(`the heatmap was asked for again with a line missing (${calls.length - before} times in 35 s)`)
    await shot(page, screens, size, 'heatmap-missing')
  } finally {
    await go(page, '/workouts').catch(() => undefined) // no page asking for the heatmap while the line is made again
    fixture('reroute', extras.run)
  }
}

/** The heatmap map's own words (HeatmapMap.tsx): what it drew and where the detailed lines are. Counts only. */
async function heatmapState(page) {
  return page.evaluate(() => {
    const map = document.querySelector('[data-heatmap-page] [data-map]')
    const names = ['map', 'zoom', 'detail', 'detail-drawn', 'detail-points', 'light-replaced', 'detail-answers', 'drawn']
    return Object.fromEntries(names.map((name) => [name, map?.getAttribute(`data-${name}`) ?? null]))
  })
}

/** Waits (at most `ms`) until the heatmap map's state passes `test`; the last state read. */
async function heatmapUntil(page, test, ms, what) {
  const end = Date.now() + ms
  for (;;) {
    const found = await heatmapState(page)
    if (test(found)) return found
    if (Date.now() > end) throw new Error(`waited ${ms} ms for ${what}: the map says ${JSON.stringify({ ...found, drawn: undefined, 'detail-drawn': undefined })}`)
    await page.waitForTimeout(150)
  }
}

/** How many workouts drawn in detail also have a light line in view (each one's count in data-drawn, both layers,
 * against its count in data-detail-drawn): 0 when the light lines are cut where the detailed ones are drawn. */
function lightUnderDetail(state) {
  const parse = (text) => new Map((text ?? '') === '' ? [] : text.split(',').map((pair) => pair.split(':').map(Number)))
  const both = parse(state.drawn)
  return [...parse(state['detail-drawn'])].filter(([id, count]) => both.get(id) !== count).length
}

/** A click (on the phone a tap) on one of the map's zoom buttons, and the zoom it then says. */
async function zoomBy(page, size, button, what) {
  const before = (await heatmapState(page)).zoom
  const control = page.locator(`[data-heatmap-page] .maplibregl-ctrl-zoom-${button}`)
  if (size === 'phone') await control.tap()
  else await control.click()
  const found = await heatmapUntil(page, (state) => state.zoom !== before && state.map === 'ready', 15_000, what)
  return Number(found.zoom)
}

/** Heatmap round 2: the detailed lines. The made-up routes spread over three years (heatmap-years: every third
 * workout a year back, every third two), "All years" chosen. Zoomed in near home with the zoom button to DETAIL_ZOOM
 * (13) or more: the page asks for the view's box with a POST (the box in its body: never its address, never a query
 * string) and draws the detailed lines in place of the light ones (more points than the light ones they replaced).
 * Panned with the arrow keys until the view leaves what the answer covers: asked again, and the new answer drawn;
 * one call is held back on the way and the page cancels it when the map moves on (a stale request). Zoomed out below
 * 13: the light lines only. Zoomed in again, a click (a tap) on a line opens its workout. No position in the address,
 * the history state or the browser's storage, and none in the URL of any request to the app. */
async function heatmapDetail(page, size, screens) {
  fixture('clear')
  const years = JSON.parse(fixture('heatmap-years').trim().split('\n').at(-1))
  if (!(years.detail_points > years.light_points)) {
    throw new Error(`the made-up routes have ${years.detail_points} detail points and ${years.light_points} light ones: nothing finer to show`)
  }
  const urls = []
  const posted = []
  const listen = (request) => {
    const url = new URL(request.url())
    if (!url.pathname.startsWith('/')) return
    if (url.hostname === TILE_HOST) return // tiles are z/x/y by nature: the tile host is checked elsewhere
    urls.push(`${url.pathname}${url.search}`)
    if (url.pathname === DETAIL_CALL && request.method() === 'POST') posted.push(request)
  }
  page.on('request', listen)
  const cancelledBefore = cancelledDetail.get(size) ?? 0
  try {
    await go(page, '/heatmap?year=all')
    await heatmapDrawn(page, 'all:all', 'every year (three of them)')
    let state = await heatmapUntil(page, (found) => found.detail !== null, 15_000, 'the map\'s first view')
    if (state.detail !== 'off' || Number(state.zoom) >= 13) throw new Error(`the first view of every year is at zoom ${state.zoom}, detail ${state.detail}`)
    // Zoomed in near home: the button zooms in at the middle of the view, where most lines are.
    let zoom = Number(state.zoom)
    for (let i = 0; i < 8 && zoom < 13; i += 1) zoom = await zoomBy(page, size, 'in', 'a zoom in')
    state = await heatmapUntil(page, (found) => found.map === 'ready' && found.detail === 'ready', 30_000, 'the detailed lines')
    const drawnDetail = state['detail-drawn'] === '' ? 0 : state['detail-drawn'].split(',').length
    const points = Number(state['detail-points'])
    const replaced = Number(state['light-replaced'])
    if (drawnDetail === 0) throw new Error('zoomed in, no detailed line is drawn')
    if (!(replaced > 0 && points > replaced)) throw new Error(`zoomed in, the detailed lines hold ${points} points for the ${replaced} light ones they replaced`)
    if (posted.length === 0) throw new Error('zoomed in, nothing asked for the detailed lines')
    if (lightUnderDetail(state) > 0) throw new Error(`zoomed in, ${lightUnderDetail(state)} workouts drawn in detail have a light line drawn too`)
    for (const request of posted) {
      const sent = Object.keys(JSON.parse(request.postData() ?? '{}')).sort().join(',')
      if (sent !== 'east,north,south,sport,west,year') throw new Error(`a call for the detailed lines sent ${sent}`)
      if (JSON.parse(request.postData()).year !== null) throw new Error('every year\'s detailed lines asked for one year')
    }
    await noPositionKept(page, 'zoomed in')
    notes.push(`${size}: zoomed in to ${state.zoom}: ${drawnDetail} workouts drawn in detail, ${points} points in place of `
      + `${replaced} light ones (the made-up routes: ${years.detail_points} detail points, ${years.light_points} light)`)
    await shot(page, screens, size, 'heatmap-detail')
    // Panned with the arrow keys until the view leaves the answer: asked again. The first call on the way is held
    // back, and the map moves on before it is answered: the page cancels it.
    const box = await page.locator('[data-heatmap-page] [data-map]').boundingBox()
    const presses = Math.ceil((box.width * 0.4) / 100) + 1 // MapLibre pans 100 pixels a press; the answer covers a quarter more each side
    const answers = Number(state['detail-answers'])
    let held = 0
    const holdFirst = async (route) => {
      held += 1
      if (held === 1) await new Promise((resolve) => setTimeout(resolve, 3_000))
      await route.continue().catch(() => undefined) // a call the page cancelled meanwhile has nothing to continue
    }
    const isDetail = (url) => url.pathname === DETAIL_CALL
    await page.route(isDetail, holdFirst)
    try {
      const canvas = page.locator('[data-heatmap-page] canvas.maplibregl-canvas')
      const pan = async () => {
        await canvas.focus()
        for (let i = 0; i < presses; i += 1) {
          await page.keyboard.press('ArrowRight')
          await page.waitForTimeout(350) // each press's own glide done before the next
        }
      }
      const before = posted.length
      await pan()
      await until(() => posted.length > before, 10_000, 'a call for the panned view')
      await pan()
      state = await heatmapUntil(page, (found) => found.map === 'ready' && found.detail === 'ready'
        && Number(found['detail-answers']) > answers, 30_000, 'the detailed lines of the panned view')
    } finally {
      await page.unroute(isDetail, holdFirst)
    }
    const cancelled = (cancelledDetail.get(size) ?? 0) - cancelledBefore
    if (cancelled === 0) throw new Error('the call held back was not cancelled when the map moved on')
    if (state['detail-drawn'] === '') throw new Error('panned, no detailed line is drawn')
    if (lightUnderDetail(state) > 0) throw new Error(`panned, ${lightUnderDetail(state)} workouts drawn in detail have a light line drawn too`)
    await noPositionKept(page, 'panned')
    notes.push(`${size}: panned: ${posted.length} calls for the detailed lines in all, ${cancelled} cancelled by the page `
      + `when the map moved on; ${Number(state['detail-answers'])} answers drawn`)
    await shot(page, screens, size, 'heatmap-detail-panned')
    // Zoomed out below 13: the light lines only.
    zoom = Number(state.zoom)
    for (let i = 0; i < 8 && zoom >= 13; i += 1) zoom = await zoomBy(page, size, 'out', 'a zoom out')
    state = await heatmapUntil(page, (found) => found.map === 'ready' && found.detail === 'off', 15_000, 'the light lines again')
    if (state['detail-drawn'] !== '' || Number(state['light-replaced']) !== 0 || state.drawn === '') {
      throw new Error(`zoomed out, the map still draws detailed lines or no light ones (${state['detail-drawn'] === '' ? 'no' : 'some'} detailed, ${state['light-replaced']} replaced)`)
    }
    await noPositionKept(page, 'zoomed out')
    await shot(page, screens, size, 'heatmap-detail-zoomed-out')
    // Zoomed in fast to street level (16 or more: Shift and "+" on the focused map, twice, 2 zoom steps a press,
    // the next press before the map has stood still: one call, for the small box), panned out of it: there too no
    // light line of a workout drawn in detail (a light piece is longer than the box is wide), and a line clicked
    // (tapped) opens its workout.
    const before = Number(state['detail-answers'] ?? 0)
    const canvas = page.locator('[data-heatmap-page] canvas.maplibregl-canvas')
    await canvas.focus()
    await page.keyboard.press('Shift+Equal')
    await page.waitForTimeout(200)
    await page.keyboard.press('Shift+Equal')
    state = await heatmapUntil(page, (found) => found.map === 'ready' && found.detail === 'ready' && Number(found.zoom) >= 15.5
      && Number(found['detail-answers']) > before, 30_000, 'the detailed lines at street level')
    if (lightUnderDetail(state) > 0) throw new Error(`at street level, ${lightUnderDetail(state)} workouts drawn in detail have a light line drawn too`)
    const streetAnswers = Number(state['detail-answers'])
    for (let i = 0; i < presses; i += 1) {
      await page.keyboard.press('ArrowLeft')
      await page.waitForTimeout(350)
    }
    state = await heatmapUntil(page, (found) => found.map === 'ready' && found.detail === 'ready'
      && Number(found['detail-answers']) > streetAnswers, 30_000, 'the detailed lines at street level, panned')
    if (lightUnderDetail(state) > 0) throw new Error(`at street level panned, ${lightUnderDetail(state)} workouts drawn in detail have a light line drawn too`)
    notes.push(`${size}: at street level (zoom ${state.zoom}), panned: ${state['detail-drawn'] === '' ? 0 : state['detail-drawn'].split(',').length} `
      + 'workouts drawn in detail, none of them with a light line drawn too')
    await noPositionKept(page, 'at street level')
    // The made-up year ends today, so the middle of the map lies elsewhere every day, and at street level there may be no
    // line in view: on in a square that grows (right, down, left, left, up, up, ...) until there is one.
    const way = []
    for (let side = 0; way.length < 40; side += 1) {
      for (let i = 0; i <= Math.floor(side / 2); i += 1) way.push(['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp'][side % 4])
    }
    let moves = 0
    while ((await reddest(page)).best.x < 0) {
      if (moves === way.length) throw new Error(`at street level no line came into view, ${moves} moves around the middle`)
      await canvas.focus()
      for (let i = 0; i < 3; i += 1) {
        await page.keyboard.press(way[moves])
        await page.waitForTimeout(350)
      }
      moves += 1
      state = await heatmapUntil(page, (found) => found.map === 'ready' && found.detail === 'ready', 30_000, 'the detailed lines at street level, further on')
    }
    notes.push(`${size}: at street level a line was in view after ${moves} moves`)
    if (lightUnderDetail(state) > 0) throw new Error(`at street level further on, ${lightUnderDetail(state)} workouts drawn in detail have a light line drawn too`)
    await shot(page, screens, size, 'heatmap-detail-street')
    const opened = await openALine(page, size)
    await seen(page, `[data-workout-page="${opened}"]`, 'the page of a detailed line\'s workout')
    await workoutSettled(page, opened)
    // No request to the app carried a position in its address; the detailed lines' calls none in a query string.
    const withPlace = urls.filter((url) => /\d\.\d{4,}/.test(url)).length
    const detailQuery = urls.filter((url) => url.startsWith(DETAIL_CALL) && url !== DETAIL_CALL).length
    if (withPlace > 0 || detailQuery > 0) throw new Error(`${withPlace} requests to the app had a number like a position in their address, ${detailQuery} detail calls a query string`)
    notes.push(`${size}: ${urls.length} requests to the app during the step: none with a position in its address`)
  } finally {
    page.off('request', listen)
    fixture('heatmap-years-restore', years.back1.join(','), years.back2.join(','))
  }
}

/** Home, the first dashboard: its numbers against the pages they come from, and what it says when something waits. */
async function homePage(page, size, screens) {
  const text = async (where) => (await page.locator(where).innerText()).replace(/\s+/g, ' ').trim()
  const cell = (section, key) => text(`[data-home="${section}"] [data-stat="${key}"] dd >> nth=0`)
  fixture('clear')
  await go(page, '/')
  await seen(page, '[data-home="week"]', 'this week')
  for (const part of ['fitness', 'latest', 'records', 'streak', 'notes']) await seen(page, `[data-home="${part}"]`, `home's ${part}`)
  const parts = await attributes(page, '[data-home]', 'data-home')
  // Milestones only when a round number was reached in the last 30 days: the day decides, so the answer says it.
  const reached = await page.evaluate(async () => (await (await fetch('/api/v1/home')).json()).milestones)
  if (parts.join() !== `notes,week,fitness,${reached.length > 0 ? 'milestones,' : ''}latest,records,streak`) throw new Error(`home's parts stand in the order ${parts.join()}`)
  const lines_ = await attributes(page, '[data-home-milestone]', 'data-home-milestone')
  if (lines_.join() !== reached.map((m) => `${m.sport ?? 'all'}:${m.measure}:${m.goal}`).join()) throw new Error(`the milestones: ${lines_.join()}`)
  await settle(page)
  // Plain SVG: neither ECharts nor the map's library is loaded for the first page.
  const heavy = await page.evaluate(() => performance.getEntriesByType('resource').map((entry) => new URL(entry.name).pathname)
    .filter((path) => /\/(setup|FitnessChart|maplibre)[^/]*\.m?js$/.test(path)))
  if (heavy.length > 0) throw new Error(`home loads ${heavy.join(', ')}`)
  const today = await page.locator('[data-page="home"]').getAttribute('data-today')
  const week = await page.locator('[data-home="week"]').getAttribute('data-week-start')
  const own = {
    time: await cell('week', 'time'), load: await cell('week', 'load'), workouts: await cell('week', 'workouts'),
    fitness: await cell('fitness', 'fitness'), fatigue: await cell('fitness', 'fatigue'), form: await cell('fitness', 'form'),
  }
  if (await page.locator('[data-home="week"] [data-usual]').getAttribute('data-usual') !== '8') throw new Error('the usual week is not of 8 weeks')
  if ((await page.locator('[data-home="week"] [data-stat-note]').count()) < 4) throw new Error('the usual numbers are missing')
  const latest = await attributes(page, '[data-home="latest"] [data-workout]', 'data-workout')
  const newest = page.locator(`[data-home="latest"] [data-workout="${extras.pending}"]`)
  if ((await newest.getAttribute('data-pending', { timeout: 5_000 })) === null) throw new Error('the pending workout is not marked pending')
  // A row per workout, at most four; "To check" on the one the records page doubts.
  const rows = await attributes(page, '[data-home="records"] [data-record-workout]', 'data-record-workout')
  if (rows.length === 0 || rows.length > 4 || new Set(rows).size !== rows.length) throw new Error(`the records' workouts: ${rows.join()}`)
  for (const id of rows) {
    const href = await page.locator(`[data-record-workout="${id}"] a`).getAttribute('href')
    if (href !== `/workouts/${id}`) throw new Error(`the records of ${id} link to ${href}`)
  }
  if ((await page.locator('[data-record-workout] [data-record-to-check]').count()) === 0) throw new Error('no workout with records is marked to check')
  const records = rows.length
  const notes_ = await attributes(page, '[data-home="notes"] [data-note]', 'data-note')
  if (!notes_.includes('records-check')) throw new Error('the records to check are not said')
  const toCheck = Number((await text('[data-note="records-check"]')).match(/\d+/)?.[0])
  const squares = await page.evaluate(() => [...document.querySelectorAll('[data-day-squares] [data-day]')]
    .map((day) => [day.getAttribute('data-day'), day.getAttribute('data-day-state'), day.getAttribute('aria-current')]))
  if (squares.length !== 28 || squares.filter(([day, , current]) => current === 'date' && day === today).length !== 1) {
    throw new Error(`the day squares: ${squares.length}, today not marked once`)
  }
  await noSidewaysScroll(page, 'home')
  await shot(page, screens, size, 'home')
  await page.emulateMedia({ colorScheme: 'dark' })
  await shot(page, screens, size, 'home-dark')
  await page.emulateMedia({ colorScheme: 'light' })
  // The small line: a building-up part and a settled one or the one, the day under the pointer said, a click leads on.
  const lines = await page.locator('[data-home-chart] path[data-line]').count()
  if (lines < 2) throw new Error(`the small chart draws ${lines} lines`)
  const chart = page.locator('[data-home-chart]')
  await chart.scrollIntoViewIfNeeded()
  if (size === 'desktop') {
    const day = () => page.locator('[data-chart-day]').getAttribute('data-chart-day')
    const last = await day()
    const box = await chart.boundingBox()
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
    await page.waitForFunction((was) => document.querySelector('[data-chart-day]')?.getAttribute('data-chart-day') !== was, last, { timeout: 5_000 })
    await shotHere(page, screens, size, 'home-pointer')
    await page.mouse.move(box.x + box.width / 2, box.y - 30)
    if ((await day()) !== last) throw new Error('the pointer gone, the small chart still says its day')
  }
  await chart.click()
  await seen(page, '[data-fitness-page="all"]', 'the Fitness page behind the small line')
  // Today on the Fitness page: the same words, the same digits.
  await fitnessReady(page, 'all')
  const form = page.locator('[data-fitness-page] [data-chart="ready"]')
  await form.scrollIntoViewIfNeeded()
  const area = await form.boundingBox()
  const plot = FORM_PLOT[size]
  const [x, y] = [area.x + area.width - plot.right - 1, area.y + plot.top + plot.height / 2]
  if (size === 'phone') await page.touchscreen.tap(x, y)
  else await page.mouse.click(x, y)
  await seen(page, '[data-fitness-day] [data-day-ready]', 'a day explained on the Fitness page')
  // A pixel is more than a day on a phone: on to today with the panel's own button.
  for (let i = 0; i < 4 && (await page.locator('[data-fitness-day]').getAttribute('data-fitness-day')) !== today; i += 1) {
    await page.locator('[data-fitness-day] [data-day-step="1"]').click()
  }
  await seen(page, `[data-fitness-day="${today}"] [data-day-ready]`, 'today explained on the Fitness page')
  for (const key of ['fitness', 'fatigue', 'form']) {
    const theirs = await text(`[data-fitness-day] [data-day-numbers] [data-stat="${key}"] dd:not([data-stat-note])`)
    if (theirs !== own[key]) throw new Error(`home's ${key} is ${own[key]}, the Fitness page's ${theirs}`)
  }
  // The calendar's week, on a large screen, where it has a column of its own.
  await go(page, '/calendar')
  await seen(page, '[data-month-view]', 'the calendar')
  if (size === 'desktop') {
    const totals = await text(`[data-week="${week}"]`)
    for (const [key, wanted] of [['time', own.time], ['load', `Load ${own.load}`]]) {
      if (own.workouts !== '0' && !totals.includes(wanted)) throw new Error(`home's ${key} ${wanted} is not in the calendar's week: ${totals}`)
    }
  }
  await go(page, '/workouts')
  await seen(page, '[data-workouts-page="1"] [data-workout]', 'the list')
  const first = (await attributes(page, '[data-workout]', 'data-workout')).slice(0, 5)
  if (first.join() !== latest.join()) throw new Error(`home's latest are ${latest}, the list's ${first}`)
  // Home's note leads to the list itself, open.
  await go(page, '/')
  await page.locator('[data-note="records-check"] a').click()
  await seen(page, '[data-records-check] [data-check-workout]', 'the records to check')
  const listed = await page.locator('[data-records-check] [data-check-workout]').count()
  if (listed !== toCheck) throw new Error(`home counts ${toCheck} workouts to check, the records page lists ${listed}`)
  notes.push(`${size}: home: ${own.workouts} workouts this week, ${own.time}; fitness ${own.fitness}, fatigue ${own.fatigue}, form `
    + `${own.form}, as on their pages; ${records} workouts with records of 30 days; ${toCheck} workouts to check`)
  // Suggestions open: counted as their page counts them; when they can't be had, no note and no reload.
  const taken = fixture('thresholds-bare').trim().split('\n').at(-1)
  try {
    const open = JSON.parse(fixture('threshold-facts').trim().split('\n').at(-1)).open.length
    await go(page, '/')
    await seen(page, '[data-note="threshold-offers"]', 'the open suggestions said')
    const said = await text('[data-note="threshold-offers"] a')
    if (!said.startsWith(`${open} threshold suggestion`)) throw new Error(`home says "${said}", there are ${open}`)
    await shot(page, screens, size, 'home-notes')
    const offers = (url) => url.pathname === '/api/v1/thresholds/offers'
    // Held back, then let through: the note comes into the place kept for it, and nothing on the page moves; also
    // when it is the only note (the records to check taken out of home's answer).
    for (const alone of [false, true]) {
      let release
      const held = new Promise((resolve) => { release = resolve })
      const without = (url) => url.pathname === '/api/v1/home'
      await page.route(offers, async (route) => { await held; await route.continue() })
      if (alone) {
        await page.route(without, async (route) => {
          const answer = await route.fetch()
          await route.fulfill({ response: answer, json: { ...await answer.json(), records_to_check: 0 } })
        })
      }
      const places = () => page.evaluate(() => [...document.querySelectorAll('main h1, [data-home]:not([data-home="notes"]), [data-note="records-check"]')]
        .map((one) => `${one.getAttribute('data-home') ?? one.getAttribute('data-note') ?? 'day'} ${one.getBoundingClientRect().top + window.scrollY}`).join())
      try {
        await go(page, '/')
        await seen(page, '[data-home="streak"]', 'home while the suggestions are asked')
        if ((await page.locator('[data-home="notes"]').count()) !== (alone ? 0 : 1)) throw new Error('the notes before the suggestions came')
        const before = await places()
        await shotHere(page, screens, size, `home-before-the-note${alone ? '-alone' : ''}`)
        release()
        await seen(page, '[data-note="threshold-offers"]', 'the suggestions, let through')
        const after = await places()
        if (after !== before) throw new Error(`the page moved when the suggestions came: ${before} to ${after}`)
        const lines = await page.evaluate(() => [...document.querySelectorAll('[data-note]')].map((note) => note.scrollHeight))
        if (lines.some((height) => height > 32)) throw new Error(`a note is higher than its line: ${lines.join()}`)
        await shotHere(page, screens, size, `home-after-the-note${alone ? '-alone' : ''}`)
      } finally {
        release()
        await page.unroute(offers)
        await page.unroute(without)
      }
    }
    notes.push(`${size}: home: the suggestions held back, then in: no part of the page moved`)
    const loads = documents(page)
    expected = [{ status: 502, path: '/api/v1/thresholds/offers' }]
    await page.route(offers, (route) => route.fulfill({ status: 502, contentType: 'text/html', body: '<!doctype html><title>502</title>' }))
    try {
      await go(page, '/')
      await seen(page, '[data-home="week"]', 'home without the suggestions')
      await page.waitForTimeout(1_500) // a reload would have started by now
      if (loads.length !== 1) throw new Error(`the suggestions out of reach loaded home ${loads.length} times`)
      if ((await page.locator('[data-note="threshold-offers"]').count()) !== 0) throw new Error('a note without an answer')
    } finally {
      await page.unroute(offers)
      expected = []
    }
  } finally {
    fixture('thresholds-restore', taken)
  }
  // Older maths, and numbers still being worked out: said.
  fixture('outdated')
  try {
    await go(page, '/')
    await seen(page, '[data-home-outdated]', 'the older maths said')
    await shot(page, screens, size, 'home-outdated')
  } finally {
    fixture('current')
  }
  fixture('pending')
  await go(page, '/')
  await seen(page, '[data-freshness="pending"]', 'home while something waits')
  await seen(page, '[data-home="week"]', 'home\'s numbers meanwhile')
  fixture('clear')
  await seen(page, '[data-freshness]', 'the notice to go', { state: 'detached' })
}

/** Home's cards and the suggestion about them: with none, one and four cards; what he presses, and that nothing moves. */
async function homeCards(page, size, screens) {
  const HOME_PATH = '/api/v1/home'
  // The page, and its cards alone: on a phone the page with four is too long for one picture.
  const picture = async (name) => {
    await shot(page, screens, size, name)
    if (screens) await page.locator('[data-home-cards]').screenshot({ path: join(screens, `${size}-${name}-alone.png`) })
  }
  const pictures = async (name) => {
    await noSidewaysScroll(page, `home, ${name}`)
    await picture(`home-${name}`)
    await page.emulateMedia({ colorScheme: 'dark' })
    await picture(`home-${name}-dark`)
    await page.emulateMedia({ colorScheme: 'light' })
  }
  const cards = async () => (await page.locator('[data-home-cards]').getAttribute('data-home-cards'))
  const open = async () => {
    await go(page, '/')
    await seen(page, '[data-home-cards]', 'the end of home')
    await settle(page)
  }
  // Where everything on Home stands, the switches' button too: the same before and after an answer.
  const places = (without = '') => page.evaluate((left) => [...document.querySelectorAll('main h1, [data-home], [data-home-card], [data-suggestion-place], [data-cards-open]')]
    .filter((one) => one.getAttribute('data-home-card') !== left || left === '')
    .map((one) => {
      const box = one.getBoundingClientRect()
      return `${one.getAttribute('data-home') ?? one.getAttribute('data-home-card') ?? one.textContent.slice(0, 20)} ${Math.round(box.top + window.scrollY)},${Math.round(box.left)}`
    }), without)
  const same = async (before, what, without = '') => {
    const after = await places(without)
    const moved = after.filter((place, i) => place.split(' ').at(-1) !== before[i]?.split(' ').at(-1))
    if (after.length !== before.length || moved.length > 0) throw new Error(`${what}: the page moved: ${before.join('; ')} to ${after.join('; ')}`)
  }
  const focused = (selector) => page.evaluate((where) => document.activeElement?.matches(where) ?? false, selector)
  fixture('clear')
  fixture('home-cards', '-')
  let idle = []
  try {
    // No card: the fixed parts, one suggestion, and the button. Its words are of the calendar's weeks.
    await open()
    if ((await cards()) !== '' || (await page.locator('[data-suggestion]').count()) !== 1) throw new Error('not one suggestion alone')
    const first = await page.locator('[data-suggestion]').getAttribute('data-suggestion')
    const words = await page.locator('[data-suggestion] p').first().innerText()
    if (!/^You .+ in (each|[3-6]) of the last 6 weeks\. Show .+ on Home\?$/.test(words)) throw new Error(`the suggestion says "${words}"`)
    await pictures('0-cards')
    // "Not now": a line in its place, nothing moves, the focus is there, and no other suggestion comes in its place.
    await page.locator('[data-suggestion-not-now]').scrollIntoViewIfNeeded()
    const height = (await page.locator('[data-suggestion-place]').boundingBox()).height
    let before = await places()
    await page.locator('[data-suggestion-not-now]').click()
    await seen(page, '[data-suggestion-answered="not-now"]', 'the answer to "Not now"')
    await settle(page)
    await same(before, '"Not now"')
    if (Math.abs((await page.locator('[data-suggestion-place]').boundingBox()).height - height) > 1) throw new Error('the place changed its height')
    if (!(await focused('[data-suggestion-place]'))) throw new Error('the focus left the suggestion\'s place')
    await shotHere(page, screens, size, 'home-not-now')
    // The next time: the next one. "Show it": the card comes into that very place.
    await open()
    const second = await page.locator('[data-suggestion]').getAttribute('data-suggestion')
    if (second === first) throw new Error('"Not now" is suggested again')
    before = await places()
    await page.locator('[data-suggestion-do]').click()
    await seen(page, `[data-suggestion-place] [data-home-card="${second}"]`, 'the new card')
    await settle(page)
    const after = await places()
    // Everything up to the place, and the place itself: only the button below it goes down, for a card is higher.
    const stand = (list) => list.slice(0, before.length - 1).map((place) => place.split(' ').at(-1)).join('; ')
    if (stand(after) !== stand(before)) throw new Error(`the page above the new card moved: ${stand(before)} to ${stand(after)}`)
    if ((await cards()) !== second) throw new Error(`the cards are ${await cards()}`)
    if (!(await focused('[data-suggestion-place]'))) throw new Error('the focus left the new card')
    await shotHere(page, screens, size, 'home-shown')
    // One card, and its numbers: the newest of the sport is the list's, the bars are twelve.
    fixture('home-cards', 'swim')
    await open()
    if ((await page.locator('[data-home-card="swim"] [data-bar]').count()) !== 12) throw new Error('not twelve bars')
    const newest = await page.locator('[data-home-card="swim"] [data-workout]').getAttribute('data-workout')
    await pictures('1-card')
    await page.locator('[data-home-card="swim"] a[href="/workouts?sport=swim"]').click()
    await seen(page, '[data-workouts-page="1"] [data-workout]', 'the swims')
    const listed = (await attributes(page, '[data-workout]', 'data-workout'))[0]
    if (listed !== newest) throw new Error(`the card's last swim is ${newest}, the list's ${listed}`)
    // A suggestion that comes after the page waits for the next time.
    let without = true
    const asksHome = (url) => url.pathname === HOME_PATH
    await page.route(asksHome, async (route) => {
      const answer = await route.fetch()
      const home = await answer.json()
      await route.fulfill({ response: answer, json: without ? { ...home, cards: { ...home.cards, suggestion: null } } : home })
    })
    try {
      await open()
      if ((await page.locator('[data-suggestion-place]').count()) !== 0) throw new Error('a place without a suggestion')
      without = false
      before = await places()
      const asked = appRequests.get(`GET ${HOME_PATH}`)
      await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange', { bubbles: true })))
      await until(() => appRequests.get(`GET ${HOME_PATH}`) > asked, 5_000, 'home to be asked again')
      await settle(page)
      await page.waitForTimeout(500)
      await same(before, 'a suggestion that came late')
      if ((await page.locator('[data-suggestion]').count()) !== 0) throw new Error('a suggestion came into an open page')
    } finally {
      await page.unroute(asksHome)
    }
    // The dialog, with the keyboard: a switch keeps the focus; the cards stand in the order they were added.
    fixture('home-cards', 'swim')
    await open()
    await page.locator('[data-cards-open]').click()
    await seen(page, '[data-card-switches]', 'the switches')
    for (const key of ['weight', 'run', 'ride']) {
      await page.locator(`[data-card-switch="${key}"]`).focus()
      await page.keyboard.press('Space')
      await seen(page, `[data-card-switch="${key}"][aria-checked="true"]:not([aria-disabled="true"])`, `the switch of ${key}`)
      if (!(await focused(`[data-card-switch="${key}"]`))) throw new Error(`the switch of ${key} lost the focus`)
    }
    await shotHere(page, screens, size, 'home-cards-dialog')
    await page.emulateMedia({ colorScheme: 'dark' })
    await shotHere(page, screens, size, 'home-cards-dialog-dark')
    await page.emulateMedia({ colorScheme: 'light' })
    await page.locator('[data-cards-done]').click()
    await page.locator('[data-card-switches]').waitFor({ state: 'detached' })
    await seen(page, '[data-home-cards="swim weight run ride"]', 'the four cards')
    await open()
    await pictures('4-cards')
    // The weight's card has the page Weight's last weight.
    const last = JSON.parse(fixture('weight-facts').trim().split('\n').at(-1))
    const said = await page.locator('[data-home-card="weight"] [data-stat="last-weight"] dd').first().innerText()
    if (!said.startsWith(last.last.toFixed(1))) throw new Error('the weight on Home is not the last one')
    // A save that doesn't get through: said, and the switch and the suggestion stay as they were.
    fixture('home-cards', '-')
    await open()
    expectedConsole = [/502/]
    const refused = (url) => url.pathname.startsWith(`${HOME_PATH}/`)
    await page.route(refused, (route) => route.fulfill({ status: 502, contentType: 'text/html', body: '<!doctype html><title>502</title>' }))
    expected = ['swim', 'run', 'ride', 'walk_hike', 'strength'].map((key) => ({ status: 502, path: `${HOME_PATH}/cards/${key}` }))
    try {
      const loads = documents(page)
      await page.locator('[data-suggestion-do]').click()
      await seen(page, '[data-suggestion] [role="alert"]', 'the failed save said')
      if (loads.length > 0 || (await page.locator('[data-suggestion-do]').count()) !== 1) throw new Error('a failed save changed the page')
      await shotHere(page, screens, size, 'home-suggestion-failed')
    } finally {
      await page.unroute(refused)
      expected = []
      expectedConsole = []
    }
    // To hide: a sport he had none of for weeks. Hidden through the suggestion, its place stays empty: nothing moves.
    idle = JSON.parse(fixture('home-idle', 'walk_hike').trim().split('\n').at(-1))
    fixture('home-cards', 'walk_hike,swim,run,ride,strength,weight,sleep')
    await open()
    if ((await page.locator('[data-suggestion="walk_hike"][data-suggestion-show="false"]').count()) !== 1) throw new Error('hiding the hikes is not suggested')
    await page.locator('[data-suggestion-do]').scrollIntoViewIfNeeded()
    await shotHere(page, screens, size, 'home-hide')
    before = await places('walk_hike')
    await page.locator('[data-suggestion-do]').click()
    await seen(page, '[data-suggestion-answered="hide"]', 'the answer to "Hide it"')
    await seen(page, '[data-home-cards="swim run ride strength weight sleep"]', 'the cards without the hikes')
    await settle(page)
    await same(before, '"Hide it"', 'walk_hike')
    await shotHere(page, screens, size, 'home-hidden')
    // Switched on again, as the line says: the line is not true any more and goes; its place stays.
    await page.locator('[data-cards-open]').click()
    await page.locator('[data-card-switch="walk_hike"]').click()
    await seen(page, '[data-card-switch="walk_hike"][aria-checked="true"]:not([aria-disabled="true"])', 'the switch of the hikes')
    await page.locator('[data-cards-done]').click()
    await page.locator('[data-card-switches]').waitFor({ state: 'detached' })
    if (await page.locator('[data-suggestion-answered="hide"]').isVisible()) throw new Error('"its card is hidden" beside the card')
    await page.locator('[data-cards-open]').click()
    await page.locator('[data-card-switch="walk_hike"]').click()
    await seen(page, '[data-card-switch="walk_hike"][aria-checked="false"]:not([aria-disabled="true"])', 'the switch of the hikes, off')
    await page.locator('[data-cards-done]').click()
    await page.locator('[data-card-switches]').waitFor({ state: 'detached' })
    if (!(await page.locator('[data-suggestion-answered="hide"]').isVisible())) throw new Error('hidden again, and not said')
    await open()
    if ((await page.locator('[data-card-gone], [data-suggestion="walk_hike"]').count()) !== 0) throw new Error('the hidden card left something behind')
    notes.push(`${size}: home's cards: "${words}"; not now, shown, hidden and switched on with nothing else moving`)
  } finally {
    if (idle.length > 0) fixture('home-idle-over', 'walk_hike', idle.join())
    fixture('home-cards', 'run,weight,sleep')
  }
}

/** A workout of the list's first page from a file, with a route and charts, that nobody gave a name: a run. */
async function unnamed(page) {
  await go(page, '/workouts')
  await seen(page, '[data-workout]', 'the list')
  const own = new Set(Object.values(extras).map(String))
  const runs = await page.locator('[data-workout]').evaluateAll((rows) => rows
    .filter((row) => row.querySelector('a').textContent === 'Run').map((row) => row.getAttribute('data-workout')))
  const id = runs.find((one) => !own.has(one))
  if (id === undefined) throw new Error('no unnamed run on the first page')
  return id
}

/** Report B, B1: an open page and what changes behind its back (a name typed on another device; a sync brings a workout
 * the same way): he comes back to the tab and sees it, with no page load and an open form's text kept. A hidden tab asks
 * for nothing. */
async function comesBack(page, size, screens) {
  fixture('clear')
  const turned = (on) => page.evaluate((visible) => {
    // Visible is the browser's own word again (else the tab would "come back" while it leaves for another page).
    if (visible) delete document.visibilityState
    else Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' })
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))
  }, on)
  const name = 'Named on the phone'
  const id = await unnamed(page)
  const asked = () => appRequests.get('GET /api/v1/freshness') ?? 0
  let loads = 0
  const counted = (request) => {
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) loads += 1
  }
  try {
    // The list, scrolled down a little.
    await go(page, '/workouts')
    await seen(page, `[data-workout="${id}"]`, 'the list')
    await settle(page)
    page.on('request', counted)
    await page.evaluate(() => window.scrollTo(0, 240))
    await turned(false)
    const before = asked()
    fixture('name', id, name)
    await page.waitForTimeout(3_000)
    if (asked() !== before) throw new Error('a hidden tab asked the server')
    await turned(true)
    await page.locator(`[data-workout="${id}"]`).getByText(name, { exact: true }).waitFor({ timeout: 10_000 })
    if (asked() !== before + 1) throw new Error(`coming back asked ${asked() - before} times`)
    if ((await page.evaluate(() => window.scrollY)) !== 240) throw new Error('the list jumped')
    if (loads !== 0) throw new Error('coming back loaded the page again')
    page.off('request', counted)
    // The open edit form: what is typed stays, and behind it the name changes.
    await openWorkout(page, id)
    await workoutSettled(page, id)
    await chartReady(page)
    const form = await openEdit(page, 'Half a na', '', '')
    page.on('request', counted)
    await turned(false)
    fixture('name', id, '')
    await turned(true)
    await page.waitForFunction((was) => !document.querySelector('[data-workout-name]')?.textContent.includes(was), name, { timeout: 10_000 })
    if ((await form.locator('input[name="name"]').inputValue()) !== 'Half a na') throw new Error('the open form lost its text')
    if (loads !== 0) throw new Error('the open form\'s page was loaded again')
    await form.getByRole('button', { name: 'Cancel' }).click()
    await form.waitFor({ state: 'detached' })
    await workoutSettled(page, id)
    notes.push(`${size}: a name typed elsewhere came to the open list and behind the open form, with no page load`)
  } finally {
    page.off('request', counted)
    fixture('name', id, '')
    fixture('work')
  }
}

/** Report B, B6 and B21: back from a workout to where he was (the filters, the scroll, the page he came from), and the
 * title of the browser's tab. */
async function wayBack(page, size) {
  const back = page.locator('[data-back-link]')
  await go(page, '/workouts?sport=run&page=2')
  await seen(page, '[data-workouts-page="2"] [data-workout]', 'the second page of the runs')
  if ((await page.title()) !== 'Workouts - Trailden') throw new Error(`the list's title is ${JSON.stringify(await page.title())}`)
  const row = page.locator('[data-workout] a').nth(9)
  await row.scrollIntoViewIfNeeded()
  await page.evaluate(() => window.scrollBy(0, 60))
  const was = await page.evaluate(() => Math.round(window.scrollY))
  if (was < 100) throw new Error(`the list didn't scroll (${was})`)
  const id = (await row.getAttribute('href')).split('/').at(-1)
  await row.click()
  await workoutSettled(page, id)
  if ((await page.evaluate(() => window.scrollY)) !== 0) throw new Error('the workout doesn\'t open at its top')
  if (!/^.+ - Trailden$/.test(await page.title())) throw new Error(`the workout's title is ${JSON.stringify(await page.title())}`)
  if ((await back.innerText()).trim() !== 'Workouts') throw new Error(`the way back says ${JSON.stringify(await back.innerText())}`)
  await chartReady(page)
  await back.click()
  await seen(page, '[data-workouts-page="2"] [data-workout]', 'the list again')
  if (new URL(page.url()).search !== '?sport=run&page=2') throw new Error(`the way back led to ${page.url()}`)
  await page.waitForFunction((y) => Math.abs(window.scrollY - y) <= 2, was, { timeout: 5_000 })
    .catch(async () => { throw new Error(`back at ${await page.evaluate(() => window.scrollY)}, not at ${was}`) })
  // From the records: "Records".
  await go(page, '/records?sport=run')
  const link = page.locator('[data-record-entry] a').first()
  const held = (await link.getAttribute('href')).split('/').at(-1)
  await link.click()
  await workoutSettled(page, held)
  if ((await back.innerText()).trim() !== 'Records' || (await back.getAttribute('href')) !== '/records?sport=run') throw new Error('the way back isn\'t to the records')
  await chartReady(page)
  // Opened directly: the list.
  await openWorkout(page, held)
  await workoutSettled(page, held)
  await chartReady(page)
  notes.push(`${size}: back to the runs' second page, at ${was} px, and to the records`)
}

/** Report B, B7: the list by sport and by name (his own and the source's; no matter the case or the accents), and any page
 * of it; all of it in the address, and one call for a search, however many letters. */
async function workoutSearch(page, size, screens) {
  fixture('clear')
  const id = await unnamed(page)
  fixture('name', id, 'Éjjeli Körút')
  try {
    await go(page, '/workouts')
    await seen(page, '[data-workouts-page="1"]', 'the list')
    await page.locator('select[name="sport"]').selectOption('run')
    await page.waitForURL(/\/workouts\?sport=run$/)
    await page.waitForFunction(() => document.querySelector('[data-workouts-total]')?.textContent.startsWith('Only Run: '))
    // The filter is named, with how many there are in all and the way back to them.
    const of = Number(await page.locator('[data-workouts-total]').getAttribute('data-workouts-total'))
    const words = await page.locator('[data-workouts-total]').innerText()
    if (!new RegExp(`^Only Run: ${of} of [\\d,]+, newest first\\. Show all workouts$`).test(words)) throw new Error(`the runs' count reads "${words}"`)
    const badges = await page.locator('[data-workout]').evaluateAll((rows) => rows.map((row) => row.querySelector('time').previousElementSibling.textContent))
    if (badges.some((badge) => badge !== 'Run')) throw new Error(`the runs list ${badges.join()}`)
    await page.locator('select[name="sport"]').selectOption('')
    await page.waitForURL(/\/workouts$/)
    // What is asked for by name. The list alone may be asked again at any moment, when a workout has just changed.
    const names = []
    let refreshed = false
    page.on('request', (request) => {
      const url = new URL(request.url())
      if (url.pathname === '/api/v1/freshness') refreshed = true
      if (url.pathname === '/api/v1/workouts' && url.searchParams.has('name')) names.push(url.searchParams.get('name'))
    })
    await settle(page)
    const field = page.locator('[data-name-search] input')
    await field.pressSequentially('KORUT', { delay: 40 })
    await page.waitForTimeout(500)
    if (names.length > 0) throw new Error(`typing asked the server for ${names.join()}`)
    refreshed = false
    await field.press('Enter')
    await page.waitForURL(/\/workouts\?name=KORUT$/)
    await page.waitForFunction(() => document.querySelectorAll('[data-workout]').length === 1)
    if (names.some((name) => name !== 'KORUT') || (names.length !== 1 && !refreshed)) throw new Error(`a search asked for ${names.join()}`)
    if ((await attributes(page, '[data-workout]', 'data-workout')).join() !== String(id)) throw new Error('the search found another workout')
    if ((await page.evaluate(() => document.activeElement?.getAttribute('name'))) !== 'name') throw new Error('the search lost the focus')
    await noSidewaysScroll(page, 'a search')
    await shot(page, screens, size, 'workouts-search')
    await go(page, '/workouts?name=there+is+none')
    await seen(page, '[data-empty="filter"] a[href="/workouts"]', 'a search that finds nothing')
    const none = await page.locator('[data-empty="filter"]').innerText()
    if (!/Only named “there is none”: 0 of [\d,]+\./.test(none)) throw new Error(`a search that finds nothing says "${none}"`)
    // Any page, from the choice.
    await go(page, '/workouts')
    await page.locator('select[name="page"]').selectOption('3')
    await seen(page, '[data-workouts-page="3"]', 'the third page')
    if (new URL(page.url()).search !== '?page=3') throw new Error(`the third page is at ${page.url()}`)
    await page.waitForFunction(() => window.scrollY === 0)
  } finally {
    fixture('name', id, '')
    fixture('work')
  }
}

/** Report B, B2: a device without a network. A page whose file isn't here says so, with the menu, and comes by itself once
 * the network is back; on a page that is here its numbers can't be had, which is said in red. And the other pages'
 * files are loaded ahead (the other steps have that off: they say the device saves data). */
async function offline(browser, base, size, screens) {
  const where = `${size}, offline`
  for (const ahead of [false, true]) {
    const context = await browser.newContext({ ...SIZES[size], baseURL: base, serviceWorkers: 'block' })
    await watch(context, base, where, { ahead })
    const page = await context.newPage()
    tracked(page)
    const loads = documents(page)
    const files = new Set()
    page.on('request', (request) => { if (request.url().endsWith('.js')) files.add(new URL(request.url()).pathname) })
    try {
      await go(page, '/')
      await seen(page, '[data-home="week"]', 'home')
      await settle(page)
      const first = files.size
      await page.waitForTimeout(4_000)
      if (ahead ? files.size < first + 8 : files.size !== first) throw new Error(`${files.size - first} files more after a while`)
      if (ahead) notes.push(`${size}: ${files.size - first} files of the other pages loaded ahead`)
      expectedConsole = [/ERR_INTERNET_DISCONNECTED/, /dynamically imported module/i, /React Router caught the following error/i]
      const failing = (request) => refusedByCheck.add(request)
      page.on('request', failing)
      await context.setOffline(true)
      if (size === 'phone') await page.getByRole('button', { name: 'Open navigation' }).click()
      await page.getByRole('link', { name: 'Records', exact: true }).click()
      if (ahead) {
        const problem = '[data-records-page] [role="alert"] p'
        await seen(page, problem, 'the numbers that can\'t be had')
        // Red, as its class asks (7.0 fix round: Catalyst's Text made it grey).
        const colour = await page.evaluate((at) => {
          const red = document.createElement('p')
          red.className = 'text-red-700'
          document.body.append(red)
          const want = getComputedStyle(red).color
          red.remove()
          return { got: getComputedStyle(document.querySelector(at)).color, want }
        }, problem)
        if (colour.got !== colour.want) throw new Error(`the problem's text is ${colour.got}, not red (${colour.want})`)
      } else {
        await seen(page, '[data-route-error="offline"]', 'the page said to be not on this device')
        if ((await page.title()) !== 'Records - Trailden') throw new Error(`its title is ${JSON.stringify(await page.title())}`)
      }
      await page.locator(size === 'phone' ? 'button[aria-label="Open navigation"]' : 'nav a[href="/calendar"]').waitFor()
      await shot(page, screens, size, ahead ? 'offline-numbers' : 'offline')
      await context.setOffline(false)
      page.off('request', failing)
      await seen(page, '[data-records-of="all:all"] [data-record-entry]', 'the records, by themselves')
      // The file it didn't have: the page was loaded afresh, once, by itself. Else no page load at all.
      if (loads.length !== (ahead ? 1 : 2)) throw new Error(`the page loaded ${loads.length} times (${loads})`)
      await settle(page)
      await page.waitForTimeout(ahead ? 3_000 : 500)
    } catch (error) {
      fail(where, error.message.split('\n')[0])
    } finally {
      expectedConsole = []
    }
    for (const v of await violations(page).catch(() => [])) fail(where, `policy violation: ${v}`)
    await Promise.all(policyChecks.splice(0))
    await context.close()
  }
}

async function walk(browser, base, size, screens) {
  const context = await browser.newContext({ ...SIZES[size], baseURL: base, serviceWorkers: 'block' })
  await watch(context, base, size)
  const page = await context.newPage()
  tracked(page)
  await workersListen(page)
  const step = async (name, action) => {
    if (ONLY !== null && !ONLY.includes(name)) return
    currentStep = name
    try {
      await action()
    } catch (error) {
      // With what it waited for (a line of its own in Playwright's message), or a timeout tells nothing.
      const [first, ...rest] = error.message.split('\n')
      const waited = rest.find((line) => line.includes('waiting for'))
      fail(size, `${name}: ${first}${waited === undefined ? '' : ` (${waited.trim()})`}`)
    }
    for (const v of await violations(page)) fail(size, `${name}: policy violation: ${v}`)
    await page.evaluate(() => { globalThis.__cspViolations = [] }).catch(() => undefined)
  }

  await step('home', () => homePage(page, size, screens))
  await step('home cards', () => homeCards(page, size, screens))
  await step('workouts', async () => {
    fixture('clear')
    await go(page, '/workouts')
    await page.locator('[data-workouts-page="1"]').waitFor()
    const rows = await page.locator('[data-workout]').count()
    if (rows !== PAGE_SIZE) throw new Error(`the first page has ${rows} rows, not ${PAGE_SIZE}`)
    const pending = page.locator(`[data-workout="${extras.pending}"]`)
    if ((await pending.getAttribute('data-pending')) === null) throw new Error('the pending workout is not marked pending')
    if ((await pending.locator('dl').count()) !== 0) throw new Error('the pending workout shows numbers')
    await markupIsText(page, page.locator(`[data-workout="${extras.markup}"]`), 'the list')
    // The workouts entered by hand are marked so; one from a file is not.
    for (const id of [extras.by_hand, extras.by_hand_walk]) {
      await page.locator(`[data-workout="${id}"] [data-by-hand]`).waitFor()
      if ((await page.locator(`[data-workout="${id}"] dl`).count()) !== 1) throw new Error('a workout entered by hand shows no numbers')
    }
    if ((await page.locator(`[data-workout="${extras.markup}"] [data-by-hand]`).count()) !== 0) {
      throw new Error('a workout from a file is marked as entered by hand')
    }
    const long = await page.locator(`[data-workout="${extras.long}"]`).boundingBox()
    if (!long || long.height > (size === 'desktop' ? 120 : 200)) throw new Error(`the long name's row is ${long?.height}px high`)
    await noSidewaysScroll(page, 'the list')
    await shot(page, screens, size, 'workouts')
    // Paging: absolute links, the page in the address.
    const next = page.getByRole('link', { name: 'Next page' })
    if ((await next.getAttribute('href')) !== '/workouts?page=2') throw new Error(`"next" links to ${await next.getAttribute('href')}`)
    await next.click()
    await page.locator('[data-workouts-page="2"]').waitFor()
    if (new URL(page.url()).search !== '?page=2') throw new Error(`paging went to ${page.url()}`)
    const previous = await page.getByRole('link', { name: 'Previous page' }).getAttribute('href')
    if (previous !== '/workouts') throw new Error(`"previous" links to ${previous}`)
    await shot(page, screens, size, 'workouts-page-2')
    await go(page, '/workouts?page=99')
    await page.locator('[data-empty="page"]').waitFor()
    await go(page, '/workouts?page=abc')
    await page.locator('[data-workouts-page="1"]').waitFor()
    // A row is a link to the workout's page.
    await page.locator(`[data-workout="${extras.markup}"] a`).click()
    await page.locator(`[data-workout-page="${extras.markup}"]`).waitFor()
    if (new URL(page.url()).pathname !== `/workouts/${extras.markup}`) throw new Error(`the row led to ${page.url()}`)
    // The first workout page of the run (its map's and charts' chunks loaded cold): settled before the next step
    // leaves it, or a page load cuts its map's style fetches and its chart call short.
    await workoutSettled(page, extras.markup)
    await chartReady(page)
  })
  await step('workouts years', () => workoutYears(page, size, screens))
  await step('workouts search', () => workoutSearch(page, size, screens))
  await step('way back', () => wayBack(page, size))
  await step('comes back', () => comesBack(page, size, screens))
  await step('workout pages', () => workoutPages(page, size, screens))
  await step('workout edit', () => editForm(page, size, screens))
  await step('workout edit with a poll that fails', () => pollThatFails(page, size, screens))
  await step('empty fields', () => emptyFields(page, size, screens))
  await step('workout cadence', () => runCadence(page))
  await step('workout without a distance', () => noDistance(page, size, screens))
  await step('workout route missing', () => missingRoute(page, size, screens))
  await step('workout route pending', () => pendingRoute(page, size, screens))
  await step('fitness', () => fitnessPage(page, size, screens))
  await step('records', () => recordsPage(page, size, screens))
  await step('milestones', () => milestonesSection(page, size, screens))
  await step('records check', () => recordsCheck(page, size, screens))
  await step('records left out', () => leftOutRun(page, size, screens))
  await step('not training', () => notTraining(page, size, screens))
  await step('totals back', () => totalsBack(page, size, screens))
  await step('totals without a day', () => totalsWithoutADay(page))
  await step('heatmap', () => heatmapPage(page, size, screens))
  await step('explored', () => exploredPage(page, size, screens))
  await step('heatmap detail', () => heatmapDetail(page, size, screens))
  await step('calendar', async () => {
    const today = todayInBudapest()
    await go(page, '/calendar')
    await page.locator(`[data-calendar="${today.slice(0, 7)}"]`).waitFor()
    await page.locator(`[data-day="${today}"][data-today]:visible`).waitFor() // the server's today, from me
    await gridHolds(page, size)
    await noSidewaysScroll(page, 'the calendar')
    // The made-up athlete's Mondays hold a workout entered by hand: its line in a cell is marked (desktop).
    if (size === 'desktop' && (await page.locator('[data-entry][data-by-hand]').count()) === 0) {
      throw new Error('no workout entered by hand is marked in the calendar')
    }
    // A line has the workout's name (report B, B8); every mark has its sport's word under the grid, and a shape of its own.
    if (size === 'desktop') {
      const names = await page.locator('[data-entry] [data-entry-name]').allInnerTexts()
      if (names.length === 0 || names.some((name) => name.trim() === '')) throw new Error(`the cells' names: ${JSON.stringify(names)}`)
    }
    const marks = await page.evaluate(() => [...document.querySelectorAll('[data-month-view] [data-mark]')].map((mark) => mark.getAttribute('data-mark')))
    const legend = await page.evaluate(() => [...document.querySelectorAll('[data-legend] [data-mark]')]
      .map((mark) => [mark.getAttribute('data-mark'), mark.innerHTML, mark.closest('li').textContent.trim()]))
    const missing = [...new Set(marks)].filter((mark) => !legend.some(([sport, , word]) => sport === mark && word !== ''))
    if (marks.length === 0 || missing.length > 0) throw new Error(`marks without a word: ${missing.join()}`)
    const shapes = legend.filter(([, , word]) => !word.startsWith('Hollow')).map(([, shape]) => shape)
    if (new Set(shapes).size !== shapes.length) throw new Error('two sports have the same mark')
    await shot(page, screens, size, 'calendar')
    // The month is in the address: the previous one, then back.
    await page.locator('[data-month-nav="prev"]').click()
    await page.waitForURL(/\/calendar\?month=\d{4}-\d{2}$/)
    const asked = new URL(page.url()).searchParams.get('month')
    await page.locator(`[data-calendar="${asked}"]`).waitFor()
    if (!(asked < today.slice(0, 7))) throw new Error(`"previous" went to ${asked}`)
    await shot(page, screens, size, 'calendar-previous-month')
    await page.locator('[data-month-nav="current"]').click()
    await page.locator(`[data-calendar="${today.slice(0, 7)}"]`).waitFor()
    if (new URL(page.url()).search !== '') throw new Error(`"this month" went to ${page.url()}`)
    // The day with six workouts: its cell holds, its list shows them all, the markup as text.
    const month = extras.crowded.slice(0, 7)
    await go(page, `/calendar?month=${month}`)
    await page.locator(`[data-calendar="${month}"]`).waitFor()
    await gridHolds(page, size)
    if (size === 'desktop') await page.locator(`[data-more="${extras.crowded}"]`).click()
    else await page.locator(`button[data-day="${extras.crowded}"]`).click()
    const panel = page.locator(`[data-day-panel="${extras.crowded}"]`)
    await panel.waitFor()
    const listed = await panel.locator('[data-panel-workout]').count()
    if (listed !== extras.crowded_count) throw new Error(`the day lists ${listed} workouts, not ${extras.crowded_count}`)
    // The two entered by hand are marked (on a Monday the made-up plan has one more); one from a file is not.
    for (const id of [extras.by_hand, extras.by_hand_walk]) {
      await panel.locator(`[data-panel-workout="${id}"] [data-by-hand]`).waitFor()
    }
    if ((await panel.locator(`[data-panel-workout="${extras.markup}"] [data-by-hand]`).count()) !== 0) {
      throw new Error('the day\'s list marks a workout from a file as entered by hand')
    }
    await markupIsText(page, panel, 'the calendar')
    await noSidewaysScroll(page, 'the calendar')
    await shot(page, screens, size, 'calendar-crowded-day')
    await go(page, '/calendar?month=2026-13')
    await page.locator('[data-problem="month"]').waitFor()
  })
  await step('calendar choices', () => calendarChoices(page, size, screens))
  await step('freshness', async () => {
    // Pending, with a job of this athlete and a worker that answers: "updating".
    fixture('pending')
    await go(page, '/workouts')
    await page.locator('[data-freshness="pending"]').waitFor()
    await page.locator('[data-workouts-page="1"]').waitFor()
    await shot(page, screens, size, 'freshness-updating')
    // It clears: the notice goes, and the page asks for its data again by itself.
    const asked = () => appRequests.get('GET /api/v1/workouts') ?? 0
    const before = asked()
    fixture('clear')
    await page.locator('[data-freshness]').waitFor({ state: 'detached', timeout: 20_000 })
    await until(() => asked() > before, 5_000, 'the list to be asked for again')
    // Stalled: a mark that no job will clear.
    fixture('stalled')
    await go(page, '/workouts')
    await page.locator('[data-freshness="stalled"]').waitFor()
    await page.locator('[data-workouts-page="1"]').waitFor()
    const status = await page.locator('[data-freshness="stalled"] a').getAttribute('href')
    if (status !== '/status') throw new Error(`the "stuck" notice links to ${status}`)
    await shot(page, screens, size, 'freshness-stuck')
    fixture('clear')
  })
  await step('refresh that fails', () => refreshThatFails(page, size, screens))
  await step('settings', async () => {
    await go(page, '/settings')
    const input = page.locator('input[name="home_zone"]')
    await input.waitFor()
    await page.waitForFunction(() => document.querySelector('input[name="home_zone"]')?.value !== '')
    await input.fill('America/New_York')
    // By the keyboard: the focus stays on the button (report B, B11).
    await page.getByRole('button', { name: 'Save' }).focus()
    await page.keyboard.press('Enter')
    await page.locator('[data-saved="America/New_York"]').waitFor()
    if ((await page.evaluate(() => document.activeElement?.textContent)) !== 'Save') throw new Error('Save lost the focus')
    try {
      expected = [{ status: 422, path: '/api/v1/me/home-zone' }]
      await input.fill('Mars/Olympus_Mons')
      await page.getByRole('button', { name: 'Save' }).click()
      await page.locator('[data-error-code="zone_refused"]').waitFor()
      await shot(page, screens, size, 'settings-refused')
    } finally {
      expected = []
    }
    // A job holds the zone's lock: words of its own (batch 5, leftovers E).
    const busy = (route) => unlessPassedOn(route.fulfill({ status: 409, json: { code: 'busy' } }))
    await input.fill('Europe/Budapest')
    try {
      expected = [{ status: 409, path: '/api/v1/me/home-zone' }]
      await page.route('**/api/v1/me/home-zone', busy)
      await page.getByRole('button', { name: 'Save' }).click()
      await page.locator('[data-error-code="busy"]').getByText('Try again in a minute').waitFor()
    } finally {
      await page.unroute('**/api/v1/me/home-zone', busy)
      expected = []
    }
    await page.getByRole('button', { name: 'Save' }).click()
    await page.locator('[data-saved="Europe/Budapest"]').waitFor()
    // The account's facts (Home's until it became the dashboard).
    const facts = await page.locator('[data-account-facts]').innerText()
    for (const text of ['Signed in as', ATHLETE, 'First workout', 'v0.0.0']) {
      if (!facts.includes(text)) throw new Error(`the account's facts don't say "${text}"`)
    }
    if (/Files (waiting|refused)\s+0\b/.test(facts)) throw new Error('the account\'s facts say that there is nothing to say')
    await noSidewaysScroll(page, 'the settings')
    await shot(page, screens, size, 'settings')
    fixture('clear') // a zone change marks the fitness rows: the later pages' notice stays out of the way
  })
  await step('garmin sync', () => garminSync(page, size, screens))
  await step('saves that fail', () => savesThatFail(page, size, screens))
  await step('thresholds', () => thresholdsPage(page, size, screens))
  await step('threshold answers', () => thresholdAnswers(page, size, screens))
  await step('weight', () => weightPage(page, size, screens))
  await step('sleep', () => sleepPage(page, size, screens))
  await step('night', () => nightView(page, size, screens))
  await step('health', () => healthPage(page, size, screens))
  await step('withings', () => withingsSection(page, size, screens))
  for (const name of PLACEHOLDERS) {
    await step(name, async () => {
      await go(page, `/${name}`)
      await page.locator('[data-placeholder]').waitFor()
      await shot(page, screens, size, name)
    })
  }
  await step('navigate', async () => {
    // A click through the app's own navigation (motion's indicator; on the phone, the menu's dialog).
    await go(page, '/')
    await page.locator('[data-home="week"]').waitFor()
    if (size === 'phone') {
      await page.getByRole('button', { name: 'Open navigation' }).click()
      await page.getByRole('dialog').getByRole('link', { name: 'Fitness' }).click()
    } else {
      await page.getByRole('link', { name: 'Fitness', exact: true }).click()
    }
    await page.locator('[data-fitness-page]').waitFor()
    if (new URL(page.url()).pathname !== '/fitness') throw new Error('the link did not lead to /fitness')
    await page.waitForTimeout(500) // the indicator's animation
  })
  await step('not found', async () => {
    await go(page, '/no/such/page')
    await page.getByText('There is no such page.').waitFor()
  })
  await Promise.all(policyChecks.splice(0)) // before the close: the headers are read from the browser
  await context.close()
  for (const what of ['the shell', 'the map worker']) {
    if (!policySeen.get(`${size}: ${what}`)) fail(size, `no answer of ${what} was seen: its policy was never checked`)
  }
}

/** S7 and S3: the workout page's file is taken away (a 404, as the server answers for a file an update
 * removed), once or for good, while the app is open on the home page; then the app's own navigation goes to a
 * workout with a route. Gone once: the page reloads exactly once (vite:preloadError, the reload guard of
 * api/client.ts) and shows the workout with its map drawn, with no error screen in between. Gone for good: one
 * reload, then the reload guard holds back a second one and our error screen shows, with its two plain links
 * (never React Router's screen). */
async function pageFileGone(browser, base, chunk, { forGood }, screens) {
  const where = forGood ? 'a page file gone for good' : 'a page file gone once'
  const context = await browser.newContext({ ...SIZES.desktop, baseURL: base, serviceWorkers: 'block' })
  await watch(context, base, where)
  let refused = 0
  // Registered after watch()'s "**/*": Playwright asks the routes added last first.
  await context.route(`**${chunk.file}`, (route) => {
    if (forGood || refused === 0) {
      refused += 1
      return route.fulfill({ status: 404, contentType: 'text/plain; charset=utf-8', body: 'Not found.' })
    }
    return route.continue()
  })
  // Every error screen that shows, in every document of the page (before and after a reload): ours
  // (data-route-error) or React Router's own. The binding outlives a reload; the observer is put into each
  // document before its scripts run.
  const screensSeen = new Set()
  await context.exposeBinding('__errorScreenSeen', (_source, kind) => { screensSeen.add(kind) })
  await context.addInitScript(() => {
    new MutationObserver(() => {
      if (document.querySelector('[data-route-error="missing"]')) globalThis.__errorScreenSeen('ours')
      if ((document.body?.textContent ?? '').includes('Unexpected Application Error')) {
        globalThis.__errorScreenSeen('React Router\'s')
      }
    }).observe(document, { childList: true, subtree: true, characterData: true })
  })
  const page = await context.newPage()
  await workersListen(page)
  const loads = documents(page)
  const target = `/workouts/${extras.run}`
  try {
    expected = [{ status: 404, path: chunk.file }]
    expectedAborts = new Set(chunk.imports)
    // Gone for good, the error screen shows the error: the browser and React Router log it.
    expectedConsole = forGood ? [/dynamically imported module/i, /React Router caught the following error/i] : []
    await page.goto('/')
    await page.locator('[data-home="week"]').waitFor()
    // The home page's own calls answered first: one still running (the first freshness answer, on a slow run)
    // would be cancelled by the reload this step causes, and that is the reload's doing, not a failed call.
    await page.waitForLoadState('networkidle')
    await navigateInApp(page, target)
    if (forGood) {
      // Inside the frame: the menu is there.
      await page.locator('[data-route-error="missing"]').waitFor({ timeout: 30_000 })
      await page.getByRole('link', { name: 'Calendar', exact: true }).waitFor()
      await page.waitForTimeout(3_000)
      const words = await page.locator('[data-route-error="missing"]').innerText()
      if (!words.includes('This page couldn\u2019t be loaded') ) fail(where, `the error screen says ${JSON.stringify(words)}`)
      const reload = await page.locator('[data-reload-link]').getAttribute('href')
      const status = await page.locator('[data-route-error] a[href="/status"]').getAttribute('href')
      if (reload !== target || status !== '/status') fail(where, `the error screen's links are ${reload} and ${status}`)
      await shot(page, screens, 'desktop', 'page-file-gone')
    } else {
      await page.locator(`[data-workout-page="${extras.run}"]`).waitFor({ timeout: 30_000 })
      await page.locator('[data-map="ready"]').waitFor({ timeout: 60_000 })
    }
    await page.waitForTimeout(1500) // a second reload would have started by now
  } catch (error) {
    fail(where, error.message.split('\n')[0])
  } finally {
    expected = []
    expectedConsole = []
    expectedAborts = new Set()
  }
  for (const v of await violations(page).catch(() => [])) fail(where, `policy violation: ${v}`)
  const reloads = loads.length - 1
  if (reloads !== 1 || loads[0] !== '/' || loads[1] !== target) {
    fail(where, `the page loaded ${JSON.stringify(loads)}: expected "/" and then exactly one reload of "${target}"`)
  }
  if (refused !== (forGood ? 2 : 1)) fail(where, `the page file was refused ${refused} times`)
  const expectedScreens = forGood ? ['ours'] : []
  if (JSON.stringify([...screensSeen].sort()) !== JSON.stringify(expectedScreens)) {
    fail(where, `error screens seen: ${JSON.stringify([...screensSeen])}, expected ${JSON.stringify(expectedScreens)}`)
  }
  notes.push(`${where}: documents ${loads.join(' -> ')}, the page file refused ${refused} time(s), `
    + `error screens seen: ${[...screensSeen].join(', ') || 'none'}`)
  await Promise.all(policyChecks.splice(0))
  await context.close()
}

/** The page "Progress" and Home's lines of it (batch 6): three years of files with a known change (madeup.plan_years:
 * the swims 12 % faster, the rides too little to tell, the hikes the same, a break without swims, five runs), an athlete
 * and a server of their own. */
async function progressPages(browser, env, today, screens) {
  const begun = Date.now()
  run(PYTHON, django(['made_up_athlete', '--email', YEARS_ATHLETE, '--start', today, '--days', '1', '--progress-years', String(PROGRESS_YEARS)]),
    { env, cwd: REPO })
  const as = (mode, ...args) => run(PYTHON, djangoScript(FIXTURE, [mode, YEARS_ATHLETE, ...args]), { env, cwd: REPO })
  as('progress-files', 'read')
  notes.push(`${PROGRESS_YEARS} years for the page Progress made in ${Math.round((Date.now() - begun) / 1000)} s`)
  const { base } = await startServer(env, YEARS_ATHLETE)
  for (const size of Object.keys(SIZES)) {
    currentStep = 'progress'
    const where = `${size}, progress`
    const context = await browser.newContext({ ...SIZES[size], baseURL: base, serviceWorkers: 'block' })
    await watch(context, base, where)
    const page = await context.newPage()
    tracked(page)
    try {
      await progressPage(page, size, screens, as)
    } catch (error) {
      fail(where, error.message.split('\n')[0])
      await shot(page, screens, size, 'progress-failed').catch(() => undefined)
      as('progress-files', 'read')
    }
    for (const v of await violations(page).catch(() => [])) fail(where, `policy violation: ${v}`)
    await Promise.all(policyChecks.splice(0))
    await context.close()
  }
}

/** The pixels of a sport's chart in the level's colour, and those in the range's (the same blue, light). */
async function progressPixels(page, sport) {
  return page.evaluate((name) => {
    const count = { level: 0, range: 0 }
    for (const canvas of document.querySelectorAll(`[data-progress-sport="${name}"] [data-chart] canvas`)) {
      const { data } = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height)
      for (let i = 0; i < data.length; i += 4) {
        if (Math.abs(data[i] - 37) > 12 || Math.abs(data[i + 1] - 99) > 12 || Math.abs(data[i + 2] - 235) > 12) continue
        if (data[i + 3] > 200) count.level += 1
        else if (data[i + 3] > 35 && data[i + 3] < 70) count.range += 1
      }
    }
    return count
  }, sport)
}

async function progressPage(page, size, screens, as) {
  await go(page, '/')
  await seen(page, '[data-progress-line="swim"]', 'the swims\' word on Home')
  const said = (await page.locator('[data-progress-line="swim"]').innerText()).trim()
  if (said !== 'Swim: Faster than a year ago.') throw new Error(`Home says "${said}"`)
  if ((await page.locator('[data-progress-line]').count()) !== 1) throw new Error('Home has a line for a sport without a word')
  await noSidewaysScroll(page, 'home with a line of Progress')
  await shot(page, screens, size, 'home-progress')
  await page.locator('[data-home="progress"] a').click()
  await seen(page, '[data-progress-page="3"]', 'the page Progress')
  if ((await page.title()) !== 'Progress - Trailden') throw new Error(`its title is ${JSON.stringify(await page.title())}`)
  const answer = await page.evaluate(async () => (await fetch('/api/v1/progress')).json())
  const order = await page.evaluate(() => [...document.querySelectorAll('[data-progress-sport]')].map((part) => part.dataset.progressSport))
  // The most trained of the last 365 days first: rides and hikes are level in the made-up plan, so the day decides.
  if ([...order].sort().join() !== 'ride,swim,walk_hike' || order[0] !== 'swim' || order.join() !== answer.sports.map((s) => s.sport).join()) throw new Error(`the sports: ${order}`)
  for (const sport of answer.sports) {
    const part = page.locator(`[data-progress-sport="${sport.sport}"]`)
    await seen(page, `[data-progress-sport="${sport.sport}"] [data-chart="ready"]`, `the chart of ${sport.sport}`)
    if ((await part.locator('[data-headline]').innerText()).trim() !== sport.headline) throw new Error(`${sport.sport}: not its headline`)
    const notes_ = await part.locator('[data-notes] li').allInnerTexts()
    if (notes_.length === 0 || notes_.join() !== sport.notes.join()) throw new Error(`${sport.sport}: its notes are not all shown`)
    const words = await part.locator('[data-against]').evaluateAll((rows) => rows.map((row) => row.querySelector('p').textContent))
    if (words.join() !== sport.comparisons.map((c) => c.words).join()) throw new Error(`${sport.sport}: ${words.join()}`)
    const silent = sport.comparisons.filter((c) => c.why_not !== null).length
    if ((await part.locator('[data-why-not]').count()) !== silent) throw new Error(`${sport.sport}: a "can't say" without its reason`)
    const drawn = await progressPixels(page, sport.sport)
    if (drawn.level < 300 || drawn.range < 2000) throw new Error(`${sport.sport}: drawn ${JSON.stringify(drawn)}`)
  }
  const [swim, ride, hike] = ['swim', 'ride', 'walk_hike'].map((name) => answer.sports.find((s) => s.sport === name))
  // A change is told in words, never with a sign that seems to contradict the chart's; what can't be told has a range only.
  const change = (sport, against) => page.locator(`[data-progress-sport="${sport}"] [data-against="${against}"] [data-comparison-change]`).innerText()
  const [told, open] = [await change('swim', 'a_year'), await change('ride', 'a_year')]
  if (!/^\d+\s% faster than then \(likely \d+\s% to \d+\s%\)$/.test(told)) throw new Error(`the swims' change reads "${told}"`)
  if (!/^Likely between \d+\s% (worse )?and \d+\s% better than then$/.test(open)) throw new Error(`the rides' change reads "${open}"`)
  if (!ride.headline.startsWith("Can't tell if you are better")) throw new Error(`the rides say "${ride.headline}"`)
  if (ride.comparisons[1].why_not !== 'For the same reason.') throw new Error(`the rides' reason stands there twice: ${ride.comparisons[1].why_not}`)
  if (hike.headline !== 'How you walk uphill, over time.') throw new Error(`the hikes say "${hike.headline}"`)
  if (!swim.has_word || ride.has_word || hike.has_word) throw new Error('not the words the made-up years were made for')
  if (Math.abs(swim.comparisons[0].change - 12) > 5) throw new Error(`the swims' change is ${swim.comparisons[0].change}, not about 12`)
  if (Number(await page.locator('[data-progress-sport="swim"] [data-chart]').getAttribute('data-gaps')) < 2) throw new Error('the break is no gap')
  if (hike.comparisons.length !== 0) throw new Error('the hikes are compared')
  if (answer.too_few.length !== 1 || (await page.locator('[data-too-few] p').innerText()) !== answer.too_few[0].text) throw new Error('the runs are not said to be too few')
  await noSidewaysScroll(page, 'the page Progress')
  await shot(page, screens, size, 'progress')
  // The tooltip, drawn in the canvas: the policy holds, and its pace is there.
  const chart = page.locator('[data-progress-sport="swim"] [data-chart]')
  await chart.scrollIntoViewIfNeeded()
  const box = await chart.boundingBox()
  await page.mouse.move(box.x + box.width * 0.7, box.y + box.height / 2)
  await shotHere(page, screens, size, 'progress-tooltip')
  await page.mouse.move(1, 1)
  // What a comparison rests on, folded, with links to workouts.
  const reasons = page.locator('[data-progress-sport="swim"] [data-reasons="a_year"]')
  await reasons.locator('summary').click()
  const links = await reasons.locator('a').evaluateAll((found) => found.map((a) => a.getAttribute('href')))
  if (links.length < 2 || links.some((href) => !/^\/workouts\/\d+$/.test(href))) throw new Error(`the reasons' links: ${links}`)
  await shotHere(page, screens, size, 'progress-reasons')
  await page.locator('[data-how] summary').click()
  await noSidewaysScroll(page, 'the page Progress unfolded')
  await page.emulateMedia({ colorScheme: 'dark' })
  await shot(page, screens, size, 'progress-dark')
  await page.emulateMedia({ colorScheme: 'light' })
  await reasons.locator('a').first().click()
  await seen(page, '[data-workout-numbers]', 'the workout a reason links to')
  // Answers from before a change; then files still to be read: no answer, here or on Home.
  for (const [why, state, text] of [['change', 'updating', 'Something changed.'], ['week', 'new_week', 'New week:'],
    ['failing', 'failing', 'could not be worked out for more than a day']]) {
    as('progress-older', why)
    await go(page, '/progress')
    await seen(page, `[data-progress-state="${state}"]`, `the answers said to be older (${why})`)
    if (!(await page.locator('[data-progress-state]').innerText()).includes(text)) throw new Error(`older answers (${why}) don't say why`)
    await seen(page, '[data-progress-sport="swim"] [data-chart="ready"]', 'the older answers')
    await shotHere(page, screens, size, `progress-${why}`)
    if (why !== 'failing') as('progress-files', 'read')
  }
  // Another pool for some months, and since eight weeks a third one: neither is called "too few swims" or "your last swim".
  as('progress-files', 'read')
  as('progress-pools')
  await go(page, '/progress')
  await seen(page, '[data-progress-sport="swim"] [data-chart="ready"]', 'the swims in a new pool')
  const pools = await page.locator('[data-progress-sport="swim"]').innerText()
  for (const words of [/Too few swims in this pool to say faster or slower yet\./, /Your last front crawl in a 33\.33 m pool was \d+ weeks ago\./]) {
    if (!words.test(pools)) throw new Error(`the swims in a new pool say "${pools}"`)
  }
  await shot(page, screens, size, 'progress-pools')
  as('progress-files', 'again')
  as('progress-older', 'failing')
  // Status says it too: a page of the server's own, with a policy of its own, so it is opened beside the watched ones.
  const beside = await page.context().browser().newContext({ ...SIZES[size], baseURL: new URL(page.url()).origin })
  const status = await beside.newPage()
  await status.goto('/status')
  const row = await status.locator('tr', { hasText: 'Answers of the page Progress' }).innerText()
  if (!/due for 26 h\s+check/.test(row)) throw new Error(`Status says "${row}"`)
  await noSidewaysScroll(status, 'the page Status')
  await shot(status, screens, size, 'progress-status')
  await beside.close()
  for (const state of ['unread', 'reading']) {
    as('progress-files', state)
    await go(page, '/progress')
    await seen(page, `[data-progress-state="${state}"]`, `the files said to be ${state}`)
    if ((await page.locator('[data-progress-sport], [data-too-few]').count()) !== 0) throw new Error(`answers while the files are ${state}`)
    await shot(page, screens, size, `progress-${state}`)
  }
  await go(page, '/')
  await seen(page, '[data-home="week"]', 'home')
  if ((await page.locator('[data-home="progress"]').count()) !== 0) throw new Error('Home has a word while files are read')
  as('progress-files', 'read')
}

/** An athlete without workouts (a second server, signed in as another made-up email): the list's and the
 * calendar's empty states, at both sizes. */
async function noWorkouts(browser, base, screens) {
  for (const size of Object.keys(SIZES)) {
    const where = `${size}, no workouts`
    const context = await browser.newContext({ ...SIZES[size], baseURL: base, serviceWorkers: 'block' })
    await watch(context, base, where)
    const page = await context.newPage()
    tracked(page)
    try {
      await go(page, '/')
      await page.locator('[data-page="home"] [data-empty="workouts"]').waitFor()
      if ((await page.locator('[data-home]').count()) !== 0) throw new Error('home without workouts shows a section of numbers')
      await shot(page, screens, size, 'home-empty')
      await go(page, '/workouts')
      await page.locator('[data-empty="workouts"]').waitFor()
      await shot(page, screens, size, 'workouts-empty')
      await go(page, '/calendar')
      await page.locator('[data-empty="calendar"]').waitFor()
      await page.locator('[data-month-view]').waitFor()
      await shot(page, screens, size, 'calendar-empty')
      await go(page, '/fitness')
      await page.locator('[data-empty="fitness"]').waitFor()
      await shot(page, screens, size, 'fitness-empty')
      await go(page, '/records')
      await page.locator('[data-empty="records"]').waitFor()
      await shot(page, screens, size, 'records-empty')
      await go(page, '/heatmap')
      await page.locator('[data-empty="heatmap"]').waitFor()
      if ((await page.locator('[data-map]').count()) !== 0) throw new Error('the heatmap without workouts shows a map')
      await shot(page, screens, size, 'heatmap-empty')
      await go(page, '/heatmap?show=explored')
      await page.locator('[data-empty="heatmap"]').waitFor()
      if ((await page.locator('[data-map]').count()) !== 0) throw new Error('the explored map without workouts shows a map')
      await noSidewaysScroll(page, 'the explored map without workouts')
      await go(page, '/progress')
      await page.locator('[data-empty="progress"]').waitFor()
      if ((await page.locator('[data-chart]').count()) !== 0) throw new Error('a progress chart without a workout')
      await shot(page, screens, size, 'progress-empty')
      // Values can be typed in before the first workout; there is nothing to suggest, and no list of the past.
      await go(page, '/thresholds')
      await page.locator('[data-offers="open"][data-offers-count="0"]').waitFor()
      await page.locator('[data-threshold="ride.ftp"][data-source="none"]').waitFor()
      if ((await page.locator('#steps-heading').count()) !== 0) throw new Error('steps of the past without workouts')
      await page.locator('[data-change="run"]').click()
      await page.locator('[data-form="thresholds"]').waitFor()
      await shotHere(page, screens, size, 'thresholds-empty')
      await go(page, '/weight')
      await page.locator('[data-empty="weight"]').waitFor()
      if ((await page.locator('[data-chart]').count()) !== 0) throw new Error('a chart without a weight')
      await shot(page, screens, size, 'weight-empty')
      // No night at all: each reason has its sentence, and nothing is drawn.
      const nights = { not_connected: 'Connect it in the settings.', first: 'have not been fetched', never: 'has no nights of a sleep mat', refused: 'that permission was left out' }
      for (const [situation, words] of Object.entries(nights)) {
        await page.route('**/api/v1/sleep', async (route) => {
          const answer = await route.fetch()
          const found = await answer.json()
          if (situation === 'not_connected' && found.now.situation !== situation) throw new Error(`not connected, and the server says ${found.now.situation}`)
          await route.fulfill({ response: answer, json: { ...found, now: { ...found.now, situation } } })
        })
        await go(page, '/sleep')
        await page.locator('[data-empty="sleep"]').getByText(words).waitFor()
        if ((await page.locator('[data-chart], [data-month], [data-ranges]').count()) !== 0) throw new Error('a chart or a list without a night')
        await noSidewaysScroll(page, `the sleep page, ${situation}`)
        await shot(page, screens, size, `sleep-empty-${situation}`)
        await page.unroute('**/api/v1/sleep')
      }
    } catch (error) {
      fail(where, error.message.split('\n')[0])
    }
    for (const v of await violations(page).catch(() => [])) fail(where, `policy violation: ${v}`)
    await Promise.all(policyChecks.splice(0))
    await context.close()
  }
}

// --- main -----------------------------------------------------------------------------------------------------

// What has been started, for the cleanup (also on Ctrl-C or a kill).
const started = { work: null, db: null, servers: [], browser: null, postgres: false }

async function cleanup() {
  const { browser, servers, db, work } = started
  started.browser = null
  started.servers = []
  if (browser) await browser.close().catch(() => undefined)
  for (const server of servers) {
    if (server.exitCode !== null) continue
    server.kill('SIGTERM')
    await new Promise((resolve) => {
      const late = setTimeout(resolve, 5000)
      server.once('exit', () => { clearTimeout(late); resolve(undefined) })
    })
  }
  if (started.postgres) {
    started.postgres = false
    spawnSync(join(PG_BIN, 'pg_ctl'), ['-D', db, '-m', 'immediate', '-w', 'stop'], { stdio: 'ignore' })
  }
  if (work && !KEEP) {
    started.work = null
    await rm(work, { recursive: true, force: true })
  }
}

for (const signal of ['SIGINT', 'SIGTERM', 'SIGHUP']) {
  process.once(signal, () => {
    console.log(`\nstopped (${signal}): cleaning up`)
    cleanup().finally(() => process.exit(130))
  })
}

/** Django's development server on a free port, signed in as `email` (the dev login); its log's end is kept. */
async function startServer(env, email) {
  const port = await freePort()
  const base = `http://127.0.0.1:${port}`
  const server = spawn(PYTHON, django(['runserver', '--noreload', `127.0.0.1:${port}`]), {
    env: { ...env, TRAILDEN_DEV_LOGIN_EMAIL: email, TRAILDEN_DEV_ORIGINS: base }, cwd: REPO, stdio: ['ignore', 'ignore', 'pipe'],
  })
  started.servers.push(server)
  const log = { text: '' }
  server.stderr.on('data', (chunk) => { log.text = (log.text + chunk).slice(-20_000) })
  await waitForServer(base, server)
  return { base, log }
}

async function main() {
  const screens = option('screens', null)
  if (screens) await mkdir(screens, { recursive: true })
  // A short folder: a unix socket's path may be 107 bytes at most.
  const parent = process.env.XDG_RUNTIME_DIR || tmpdir()
  await oldRuns(parent)
  const work = await mkdtemp(join(parent, WORK_PREFIX))
  started.work = work
  const db = join(work, 'db')
  started.db = db
  const socket = join(work, 's')
  try {
    const chunk = await lazyChunk()
    await mkdir(socket)
    await mkdir(join(work, 'data'), { mode: 0o700 })
    await mkdir(join(work, 'results'))
    await writeFile(join(work, 'results', 'release'), 'v0.0.0\n')
    run(join(PG_BIN, 'initdb'), ['-D', db, '-U', 'trailden', '--auth=trust', '-E', 'UTF8', '--locale=C.UTF-8'])
    run(join(PG_BIN, 'pg_ctl'), ['-D', db, '-o', `-k ${socket} -c listen_addresses='' -c fsync=off -c synchronous_commit=off`,
      '-l', join(work, 'pg.log'), '-w', '-t', '60', 'start'])
    started.postgres = true

    const env = {
      PATH: process.env.PATH, HOME: process.env.HOME, LANG: 'C.UTF-8',
      DJANGO_SETTINGS_MODULE: 'trailden_web.settings_dev',
      TRAILDEN_DB_HOST: socket, TRAILDEN_DB_NAME: 'postgres', TRAILDEN_DB_USER: 'trailden',
      TRAILDEN_DATA_DIR: join(work, 'data'), TRAILDEN_RESULT_DIR: join(work, 'results'),
      TRAILDEN_STATE_DIR: join(work, 'state'),
      // Made up: so that Settings offers "Connect Withings". Nothing is ever asked with them.
      WITHINGS_CLIENT_ID: 'made-up-client-id', WITHINGS_CLIENT_SECRET: 'made-up-client-secret',
    }
    fixtureEnv = env
    appPolicy = readAppPolicy(env)
    run(PYTHON, django(['migrate', '--noinput', '-v', '0']), { env, cwd: REPO })
    const today = todayInBudapest()
    const start = daysBefore(today, DAYS - 1)
    const made = run(PYTHON, django(['made_up_athlete', '--start', start, '--days', String(DAYS)]), { env, cwd: REPO })
    notes.push(`made-up athlete: ${DAYS} days up to ${today} (${made.trim().split('\n').at(-1)})`)
    extras = { ...JSON.parse(fixture('setup', start, DAYS).trim().split('\n').at(-1)), start, days: DAYS }
    notes.push(`step 7a extras: ${extras.crowded_count} workouts on ${extras.crowded}, a pending workout on `
      + `${extras.pending_day}, names with markup (${extras.markup}) and very long (${extras.long})`)
    notes.push(`step 7b workouts: a run with a route ${extras.run}, the car drive ${extras.car}, the virtual ride `
      + `${extras.virtual}, a pool swim ${extras.swim}, a strength session ${extras.strength}, the most records `
      + `${extras.records}`)
    notes.push(`importer part 2: workouts entered by hand ${extras.by_hand} (a rating) and ${extras.by_hand_walk} `
      + '(none), on the crowded day')
    // Swim records fix, part 1: one pool swim worked out from its lengths, in this throwaway database only.
    const before = extras.records
    extras = { ...extras, ...JSON.parse(fixture('lengths-swim', start, DAYS).trim().split('\n').at(-1)) }
    notes.push(`swim records fix: a pool swim with lengths ${extras.lengths} on ${extras.lengths_day}; the most `
      + `records after it ${extras.records} (before it ${before})`)
    // Swim records fix, part 2: an old-style pool swim (the watch's distance) holding the 100 m by far.
    extras = { ...extras, ...JSON.parse(fixture('suspect-swim', start, DAYS).trim().split('\n').at(-1)) }
    notes.push(`swim records fix, part 2: an old-style pool swim ${extras.suspect} on ${extras.suspect_day} holds the `
      + `100 m; left out, it goes to ${extras.suspect_next}; mixed pairs: ${extras.pair_far.effort} of ${extras.pair_far.holder} `
      + `far ahead, ${extras.pair_not_far.effort} of ${extras.pair_not_far.holder} against ${extras.pair_not_far.second} not; `
      + `the most records now ${extras.records}`)

    const { base, log } = await startServer(env, ATHLETE)

    const browser = await chromium.launch({
      executablePath: BROWSER, headless: true,
      // WebGL in software (the map); no other change to the browser.
      args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
    })
    started.browser = browser
    for (const size of Object.keys(SIZES)) {
      await walk(browser, base, size, screens)
      if (ONLY === null || ONLY.includes('offline')) await offline(browser, base, size, screens)
    }
    if (ONLY === null || ONLY.includes('progress')) await progressPages(browser, env, today, screens)
    const gone = 'page file gone' // a step of its own: --only 'page file gone' runs it
    if (ONLY === null || ONLY.includes(gone)) {
      await pageFileGone(browser, base, chunk, { forGood: false }, screens)
      await pageFileGone(browser, base, chunk, { forGood: true }, screens)
    }
    if (ONLY !== null) notes.push(`only these steps ran: ${ONLY.join(', ')}`)
    if (ONLY !== null && !ONLY.includes('no workouts')) return
    const empty = await startServer(env, EMPTY_ATHLETE)
    await noWorkouts(browser, empty.base, screens)
    notes.push(`the app policy (headers.py) checked on ${[...policySeen].map(([key, n]) => `${key} x${n}`).join(', ')}`)
    const asked = [...appRequests.keys()].filter((key) => /\/x$/.test(key))
    if (asked.length > 0) fail('the whole run', `the markup's image was asked for: ${asked.join(', ')}`)
    if (failures.length > 0 && log.text) notes.push(`server log (end):\n${log.text.slice(-3000)}`)
    if (failures.length > 0 && empty.log.text) notes.push(`second server's log (end):\n${empty.log.text.slice(-3000)}`)
  } finally {
    await cleanup()
  }
}

let crashed = null
try {
  await main()
} catch (error) {
  crashed = error
}
console.log('\n== requests to the app ==')
for (const [key, count] of [...appRequests].sort()) console.log(`${String(count).padStart(4)}  ${key}`)
console.log(`\n== requests to ${TILE_HOST} (${REAL_TILES ? 'sent to the real host' : 'answered here, never sent'}) ==`)
for (const [key, count] of [...tileRequests].sort()) console.log(`${String(count).padStart(4)}  ${key}`)
for (const note of notes) console.log(`\nnote: ${note}`)
console.log(`\n== console errors a step caused on purpose (not failures) ==${expectedErrors.size === 0 ? '\n  none' : ''}`)
for (const error of [...expectedErrors].sort()) console.log(`  ${error}`)
console.log(`\n== console warnings (not failures) ==${warnings.size === 0 ? '\n  none' : ''}`)
for (const warning of [...warnings].sort()) console.log(`  ${warning}`)
if (crashed) {
  console.log(`\nTHE CHECK COULD NOT RUN: ${crashed.stack ?? crashed}`)
  process.exitCode = 2
} else if (failures.length > 0) {
  console.log(`\nFAILED (${failures.length}):`)
  for (const failure of failures) console.log(`  - ${failure}`)
  process.exitCode = 1
} else if (ONLY !== null) {
  console.log(`\nno failure in the steps run (${ONLY.join(', ')}); the whole check was not run`)
  process.exitCode = 3
} else {
  console.log('\npassed: no policy violation, no console error, no failed request, no other host; the shell and the map worker under the exact app policy; a page file gone once reloaded the page exactly once, gone for good showed our error screen; home with the numbers of the calendar, the Fitness page, the list and the records page, with no chart library, its suggestions asked beside it; home\'s cards shown, hidden and put off with nothing else moving; the list, the calendar and the freshness notices as step 7a asks, a name with markup shown as text, no cell or row broken; the workout page as step 7b asks: its map, the car drive dimmed, no map without a route, a missing route said so and not asked again, a pending route that appeared by itself, its charts (a canvas tooltip, the pointer marked on the route\'s line at two places, a zoom that asked the server for its window), the edit form (a refusal under its field, a name with markup saved and read back as text, updating and then done with the freshness answers held until the worker had run, a failed poll with the dialog open: no reload, the text kept); the form chart as step 7c asks: the classic number with no usual line, the run\'s usual level drawn, the days still building up said, a day explained by a click and a tap with links to its workouts, a zoom with no call, pending and outdated said; the records page as step 7c asks: all sports and one, a year and the weeks in the address, best three with links, one followed to its workout, pending and outdated said; the swim records fix: a pool swim worked out from its lengths with both clocks in the records and on its page, its distance, its moving time and pace with the rests left out, "from lengths" (not cut off) and its pace line drawn; part 2: an old-style pool swim holding the 100 m on the list to check with both reasons, two mixed pairs compared like with like (far ahead of the race clock; ahead of the swim time only, not listed), left out (the next holder took the 100 m, not listed), put back, fine (off the list, still the record), "It\'s fine" taken back and the switch on its page; the heatmap as step 7c asks: the year\'s outdoor lines drawn where most are, never the indoor ride or a cut stretch, a sport and a year from the pickers, a line opening its workout, each place in the colour of how many workouts pass there (also turned, zoomed in and after a lost graphics context; plain lines when the graphics card can\'t count), pending asked again as a poll and drawn by itself, missing not asked again, no position in the address, the browser or a call; heatmap round 2: the north arrow on both maps, turned with the map and turning it back to north, "All years" from the picker, and zoomed in the detailed lines drawn in place of the light ones, asked again when panned (a stale call cancelled), the light lines when zoomed out, a detailed line opening its workout, no position in the address, the browser or any request\'s URL; the page fixes: the empty name and rating said in the edit form, a run\'s cadence in steps, no distance axis on a ride of 0 m, the list by year with its first and last page, the calendar\'s choices, the totals paged back to the first workout, a left-out run listed with its sport, and every page kept (an open edit form with its text) when a refresh fails; the thresholds page: suggestions with reasons and warnings, one accepted, one put off, values typed in, refused, removed, the load worked out again, the swims\' too; the resting heart rate his watch saved suggested with its days and whose load it changes, not while files are still read for it; every answer to a press in view and focused where the press was; a workout marked "Not training" and taken back: counted nowhere, said beside the numbers, then as it was; an open page showing a name typed elsewhere with no page load, also behind an open form, back from a workout to where he was, the list by sport and by name, offline said with the menu there and the page coming by itself, the other pages\' files loaded ahead; a night\'s own view from the list and back, with the mat and the machine on one line, either alone, and one that is not whole; the weight page: the last one, the changes and the chart as stored, one typed in, refused, corrected and removed; the Withings part of the settings in each state, to its sign-in page and back, a forged answer refused; and every form\'s text kept, with no reload, when its save doesn\'t get through')
}
