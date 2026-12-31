# Trailden

Trailden is my own training app, a Strava alternative. It's personal for now and may become a product later.

- All my workouts in one place: the Strava and Garmin history, new Garmin workouts arriving by themselves,
  weight and the nights of my sleep mat from Withings, and the nights of my ResMed machine from its card.
- Load on one scale for all sports, fitness, fatigue and form, records, and a dashboard that follows my routine.
- Later: a recovery number each morning.

The plan is in my Obsidian vault: `Personal/Training App/Training App — Plan.md`.

## Rules

- **No real data in this repo, ever.** No Strava or Garmin exports, workout files, ResMed card files or
  Withings data. Tests use made-up files and public sample files only.
- Real data lives only on the copy that runs on my NAS.
- Secrets are typed on the server, never committed.

## Layout (planned)

| Folder    | What                                                    | Session |
|-----------|---------------------------------------------------------|---------|
| `engine/` | The sports maths in plain Python, with no web code      | 1.1     |
| `connectors/` | Outside services (Garmin first), no web code        | 1.2     |
| `web/`    | The web app: Django, with a typed JSON API (Django Ninja), the login check, the status page and the background worker (see `web/README.md`) | 1.2 |
| `ops/`    | Setup and update scripts and systemd units for the NAS copy (see `ops/README.md`) | 1.2 |
| `ui/`     | React front end; its built files are served by `web/`   | 1.5     |

## Status

- Session 1.1 done: the engine reads FIT, GPX and TCX files into second-by-second data. See
  `engine/README.md`.
- Session 1.2 under way: the NAS container's setup (`ops/bootstrap.sh`), the Garmin key check
  (`ops/garmin-check.sh`), the Django app with its login check, and now the status page, the background
  worker and the systemd units that run both on the NAS. The web address is built: a Cloudflare tunnel
  run by `cloudflared` in the container, with the tunnel token and the Access settings typed on the NAS. It is
  not set up until those steps have been done there (`ops/README.md`, "Web address"). Then updates and
  backups: the status page's Update button (`ops/update.sh`, with a rollback), a nightly database dump
  (`ops/backup.sh`), a monthly restore test (`ops/restore-test.sh`) and a real restore for a disaster
  (`ops/restore.sh`); see `ops/README.md`, "Updates", "Backups" and "After a disaster".
- The archive inventory (step 4) is built: `ops/inventory.sh` unpacks one Strava or Garmin export ZIP on the NAS and
  makes a report of what is in it without any personal value, to paste into the chat before the importers are written
  (`engine/README.md`, "Archives and the inventory"; `ops/README.md`, "Describing an export"). It also describes the SD
  card of a ResMed breathing machine, as one ZIP (`ops/README.md`, "Describing the ResMed card"): the first step of the
  sleep import. The second, the import of the card's nights (`ops/import.sh card`), is built too, and the page "Sleep" shows them.
- Step 5a (engine only) is built: training load per sport on one scale (one hour at threshold = 100 points), the
  thresholds found from my own data with a history, and the cleaning and curves they need. Which method counts
  for the points of one sport is an open question, kept as an input (`engine/README.md`, "Load and thresholds").
- Step 5c is built: best efforts, records, streaks and totals, worked out by the engine and kept in the database
  (records by key, always up to date; streaks and totals read on demand); no pages yet (`web/README.md`).
- Step 7.0, phase A is built: what the pages stand on. The JSON API made once (sign-in, CSRF token, JSON errors,
  the contract in `web/openapi.json`; two endpoints so far: `me` and the home zone), the serving of the built
  pages behind the login (WhiteNoise, a check that stops a release with a broken build), the security headers
  (two content policies), the readers of workouts and of fitness charts, and the test fixtures (`web/README.md`,
  "The API" and "The built pages"). Phase B is built too: the page shell in `ui/` (Catalyst's sidebar layout,
  home and settings, placeholders for the pages of 7a and 7c), its build committed in
  `web/src/trailden_web/frontend/`, and a browser check that runs the built pages under the real content policy
  (`ui/README.md`).
- Step 7a is built: the first two real pages, **Workouts** (the list, newest first, paged) and **Calendar** (a
  month as six weeks with week totals, built by the server), with their endpoints (`workouts`, `calendar`) and
  one freshness answer per athlete (`freshness`: updating, stuck, outdated), shown as a notice on every page.
  The cleaned numbers everywhere; a workout still being worked out is pending, with no numbers. The look waits
  for Ákos' first visual round (`web/README.md`, "The API"; `ui/README.md`).
- The route-line step is built: the engine makes each workout's route line (two simplified lines, 3 m for its
  map and 25 m for the heatmap; a car drive kept as a segment of its own, drawn dimmed, never on the heatmap)
  and thins its streams for charts (`engine/README.md`, "The route line and the chart streams"); the web app
  keeps the lines in the database, one row per workout, always up to date, with plain readers for step 7b and
  7c: one workout's route, the heatmap's lines and a workout's chart; no pages yet (`web/README.md`, "Route
  lines and charts"). The database, and so the nightly dumps, now hold where I train.
- Step 7b, phase A is built: **a workout's own page** (`/workouts/<id>`): its name, sport, day and time, its
  cleaned numbers (with average heart rate and power), its records as they stood when it was done, what its file
  said (apart, "as recorded"), and **its route on a map** (MapLibre, one shared map module; a car drive cut out
  of the training time drawn dimmed; no map for a workout without positions). Three endpoints (`workout`, its
  `route`, its `chart`); the freshness answer now counts the route lines; the probe of 7.0 is gone (the real page
  carries the map). The made-up athlete's routes have shapes now (loops, out-and-backs, a car drive, a virtual
  ride). Phase B is built too: **the charts** (speed or pace by sport, heart rate, power, altitude, cadence, with
  each stretch's lowest-to-highest band; time or distance on the x axis; a zoom asks the server for finer
  buckets), **the pointer's place on the map**, and **the edit form** (name, sport, RPE; `PUT .../edit`)
  (`web/README.md`, "The API"; `ui/README.md`).

## Working on it

```
uv sync                       # creates .venv with the system Python 3.12
.venv/bin/pytest              # tests
.venv/bin/ruff check engine connectors ops web && .venv/bin/mypy
```

Supply chain:
- uv only takes packages published before the date in `pyproject.toml` (`exclude-newer`). Keep that
  date at least two weeks in the past. Move it on purpose when updating, and read what changed.
- `uv.lock` pins every package with hashes. The engine builds with `uv_build`, which is part of uv
  itself, so building downloads nothing.
- uv itself was installed from github.com and checked against the checksum GitHub's API gives.
