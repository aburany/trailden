# trailden-web

The Trailden web app: Django, PostgreSQL, run by gunicorn on the NAS container, with a background worker
(Procrastinate). So far it has the login check, a health check, a placeholder home page that shows who is
signed in, a status page with a report to paste, and the worker with one job (a heartbeat). The JSON API
(Django Ninja is already a dependency) comes later. The systemd units are in `ops/systemd/`; the Cloudflare tunnel
that makes the app reachable is `trailden-tunnel.service` there (see `ops/README.md`, "Web address").

```
Browser -> Cloudflare Access (email one-time code) -> Cloudflare Tunnel -> gunicorn 127.0.0.1:8000
```

Cloudflare Access sits in front, but the app does not trust that. Every request except `GET /healthz`
must carry a valid Access token, and the app checks it itself.

## Login check

Code: `src/trailden_web/access.py`. Reasons for a refusal are fixed codes (below); a token, an email or a
library's error text is never logged or shown.

| Situation                                        | Answer                          | Logged reason               |
|--------------------------------------------------|---------------------------------|-----------------------------|
| `GET /healthz`                                   | open (see Health check)         | -                           |
| Team, audience or allowed emails not set         | 503 "Login not configured yet"  | `access_not_configured`     |
| Cloudflare's keys can't be had                   | 503 "Login check unavailable"   | `access_keys_unavailable`   |
| Database can't make the athlete row              | 503 "Login check unavailable"   | `access_database_unavailable` |
| No token / not a token / too long (8 KiB)        | 403 "Forbidden"                 | `access_missing_token`, `access_malformed` |
| Not RS256 (incl. `none`, HS256)                  | 403                             | `access_bad_algorithm`      |
| No `kid`, or a `kid` that isn't a published key  | 403                             | `access_unknown_kid`        |
| Signature wrong                                  | 403                             | `access_bad_signature`      |
| `exp` past (60 s leeway)                         | 403                             | `access_expired`            |
| `nbf` or `iat` in the future (60 s leeway)       | 403                             | `access_not_yet_valid`      |
| `iss` is not exactly `https://<team>.cloudflareaccess.com` | 403                   | `access_wrong_issuer`       |
| `aud` does not contain our tag                   | 403                             | `access_wrong_audience`     |
| `exp`, `iat`, `iss` or `aud` missing             | 403                             | `access_missing_claim`      |
| `type` is not `app` (e.g. `org`)                 | 403                             | `access_wrong_type`         |
| Service token (empty/missing `sub`, or `common_name`) | 403                        | `access_service_token`      |
| No email in the token                            | 403                             | `access_no_email`           |
| Email not in `TRAILDEN_ALLOWED_EMAILS`           | 403                             | `access_email_not_allowed`  |

Answers are plain text with `Cache-Control: no-store`. They are the same for a path that exists and one
that doesn't: the check runs before the URL is looked up.

How it works:

- The token is read from the header `Cf-Access-Jwt-Assertion` only. The `CF_Authorization` cookie is never
  used.
- Keys come from `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`, through the repo's own HTTPS
  helper (`trailden_connectors.http`: https only, 5 s timeout, 256 KiB cap, no redirects). Only the `keys`
  list is read, never `public_cert` or `public_certs`. A token is checked against the one key its `kid`
  names. Keys must be RSA, `use` `sig`, `alg` `RS256`, at least 2048 bits, and public.
- The keys are cached for 1 hour per process. A `kid` we don't have causes a new download, at most one per
  60 seconds. Every download counts toward that limit, a failed one too. After an hour the keys are
  downloaded again, and if that fails the app answers 503: old keys are not used past their hour.
- On success the request gets `request.athlete` (the `Athlete` row for the lower-cased email, created on
  first sight). Emails are compared in lower case. Only plain ASCII addresses count: some other letters
  lower-case to ASCII ones (the Kelvin sign becomes "k").
- The settings refuse a wrong value at start (a mistyped team domain must not look like "not set up yet").

### What Cloudflare says

As given in the task and read on 4 December 2026. This step had no network and did not read the pages
again, so check them if a rule below ever looks wrong:

- https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/
- https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/application-token/

The facts the code is built on:

- Validate the request header `Cf-Access-Jwt-Assertion`. Don't fall back to the `CF_Authorization` cookie.
- Keys: `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`. The JSON has `keys` (JWKs with `kid`,
  `kty` RSA, `alg` RS256, `use` sig), `public_cert` and `public_certs`. Select the key by the token's `kid`.
  Keys rotate every 6 weeks, and old keys stay valid for 7 days.
- Algorithm RS256 only.
- `iss` must equal `https://<team>.cloudflareaccess.com`. `aud` must contain the application's AUD tag (a
  list in the examples; a string is accepted too). Require `exp`, `iat`, `iss`, `aud`; check `nbf` when
  present; leeway 60 seconds.
- `type` must be `app`. `org` is the global session token and is refused.
- A service token has an empty `sub` and a `common_name`. Only a person may sign in.

## Health check

`GET /healthz` is the only request that needs no login. It answers `200` with the body `ok` when the
database answers `SELECT 1`, and `503` with `not ok` when it doesn't. Nothing else is ever in the body.
Only that exact path and only GET: `HEAD /healthz`, `/healthz/` and every other path need a token. The
`Host` header must still be an allowed host (`127.0.0.1` and `localhost` are by default).

## Settings

`trailden_web.settings` is production. It reads environment variables only (systemd loads them from
`/etc/training/secrets.env`), never files. DEBUG is off.

| Variable                       | Meaning                                                              | Default |
|--------------------------------|----------------------------------------------------------------------|---------|
| `TRAILDEN_SECRET_KEY`          | Required, 32 characters or more. The app refuses to start without it. | -       |
| `TRAILDEN_ALLOWED_HOSTS`       | Comma separated host names. No wildcards.                             | `trailden.wolfsden.zone,127.0.0.1,localhost` |
| `TRAILDEN_ACCESS_TEAM_DOMAIN`  | `myteam.cloudflareaccess.com` (checked: exactly that shape)           | not set |
| `TRAILDEN_ACCESS_AUD`          | The Access application's AUD tag                                      | not set |
| `TRAILDEN_ALLOWED_EMAILS`      | Comma separated emails that may sign in                               | not set |
| `TRAILDEN_DB_NAME`, `TRAILDEN_DB_USER` | PostgreSQL database and role                                  | `training` |
| `TRAILDEN_DB_HOST`             | A folder means a unix socket (peer login, no password)                | `/var/run/postgresql` |
| `TRAILDEN_DB_PORT`             | Optional                                                              | none |
| `TRAILDEN_DATA_DIR`            | Where the app's files live. For now only its free space is read       | `/srv/training/data` |
| `TRAILDEN_RESULT_DIR`          | The folder only root can write, where `ops/` leaves its small result files (`update-available`, `update-check`, `update-result`, `backup-result`, `restore-test-result`, and the backup manifest `backups`). The app only reads them | `/var/lib/trailden-state` |
| `TRAILDEN_RELEASE_FILE`        | One line with the release tag, written by `ops/bootstrap.sh`          | `<TRAILDEN_RESULT_DIR>/release` |
| `TRAILDEN_STATE_DIR`           | The app's own folder: where the update buttons write their request (`update-request`), the only file the app writes there for `ops/` | `/var/lib/training` |

The backups are read from `TRAILDEN_DATA_DIR/backups` (counted only, by exact file name, and only the dumps that the manifest in
`TRAILDEN_RESULT_DIR` lists: a file anybody else put in the folder is no backup).

The three Cloudflare Access values are written by `ops/set-config.sh access` on the NAS, which checks them with
the same rules as `envconf.py` (a test feeds both the same samples). They are plain ASCII only: anything else
(a no-break space, the Kelvin sign that lower-cases to "k") stops the app at start, so a value the script would
refuse can never be one the app accepts.

Until the team domain, the audience and at least one email are all set, every request except `/healthz`
gets 503. That is on purpose: the app can run before Cloudflare is set up, and shows nothing.

Other things the settings do:

- `CSRF_TRUSTED_ORIGINS` is `https://` plus each allowed host that isn't `127.0.0.1` or `localhost`.
  Cloudflare ends TLS, so the app sees plain http while the browser sends an https origin.
- `trailden_web.origin.TrustedOriginMiddleware`, right after the login check, refuses (403) every request that
  is not GET, HEAD, OPTIONS or TRACE unless its `Origin` header is exactly one of `CSRF_TRUSTED_ORIGINS`: a
  missing header, `null`, a different site or the right host over `http://` are all refused. Django's own CSRF
  check (with the token) runs after it. The development settings trust `http://localhost:8000` and
  `http://127.0.0.1:8000`.
- The production CSRF cookie is named `__Host-csrftoken`: the browser keeps it for this exact host only, over
  https, and refuses one set by a sibling host. (It needs `Secure`, so the development settings keep the
  plain name.)
- The update buttons answer 409 while a request is waiting for the NAS or an update is running (a "running"
  result older than two hours counts as a crashed update).
- If Cloudflare's keys can't be fetched or read for any reason (the network, an unexpected reply, a bug in the
  transport), the answer is 503 "Login check unavailable", never an error page.
- A release tag has at most nine digits in each number (`v1.2.3`): a longer one is not a release anywhere
  (the buttons, the files the scripts leave).
- `CSRF_COOKIE_SECURE` and `SESSION_COOKIE_SECURE` are on. There is no `SECURE_SSL_REDIRECT`, and the
  app does not trust `X-Forwarded-Proto`: nothing the client sends decides what the app thinks of TLS.
- The production settings refuse to load when `TRAILDEN_DEV_LOGIN_EMAIL` is in the environment at all, even
  empty.

## Status page and report

`GET /status` (behind the login like everything but `/healthz`, linked from the home page) is plain
server-rendered HTML, no JavaScript. It shows:

| Line | Meaning |
|---|---|
| Version | the installed package version (`trailden-web`) |
| Release | the tag in `TRAILDEN_RELEASE_FILE`. Only `vN.N.N` on one line counts; anything else, a missing file or a file over 64 bytes shows "unknown" |
| Time now (UTC) | to the minute |
| Database | answers `SELECT 1` |
| Migrations not applied | Django's migration plan, Procrastinate's included |
| Worker last seen | minutes since the heartbeat job last ran, or "never". More than 5 minutes is a problem |
| Jobs waiting, Jobs failed | counts of Procrastinate jobs in `todo` and `failed` |
| Free space on the data folder | whole GB (rounded down) on `TRAILDEN_DATA_DIR`. Under 5 GB is a problem |
| Login fully configured | team domain, audience and at least one email are all set |
| Tunnel (web address) | `running`, `not running`, `not set up` or `unknown`: whether the `trailden-tunnel` service is up. It is read with `systemctl show -p LoadState -p ActiveState trailden-tunnel.service` (fixed arguments, 3 s limit, a clean environment; any failure is `unknown`). `LoadState` is needed to tell "not set up" from "not running": systemd calls a missing unit `inactive` too. "Running" is not "Cloudflare accepted it". `not running` is a problem; `not set up` and `unknown` are not |

| Last backup | how long ago the last `ops/backup.sh` ran and how it ended, e.g. `5 h ago (ok)`; `never` is a problem, so is a failed one or one older than 36 hours |
| Backups kept | how many dumps are in `TRAILDEN_DATA_DIR/backups` and in the manifest (only names of exactly the shape `backup.sh` writes are counted; none is shown). None is a problem |
| Last restore test | `3 d ago (ok)`. `never` is not a problem (the first one runs on the first of the month); a failed one, or one older than 45 days, is |

Below the table is the **Updates** box: the release running, the newest release the last check found, when that check ran, how
the last update ended (in words), and two buttons. See "Update buttons" below.

Under that is a **report for pasting** in a `<pre>`. The same text comes from
`trailden-web status-report` (on the NAS: `ops/manage.sh status-report`), which still prints every field when
the database is down, so it works when the page can't (the login check answers 503 first then).

```
Trailden status report
status: not ok
version: 0.1.2
release: v0.3.0
time_utc: 2026-12-04 23:50
database: ok
migrations_unapplied: 0
worker_last_seen: never
jobs_queued: 0
jobs_failed: 0
data_free_gb: 922
login_configured: no
tunnel: not set up
update_available: none
last_update: never
last_check_age: 3 h ago
last_backup: 5 h ago (ok)
backups_kept: 15
last_restore_test: 2 d ago (ok)
problems: worker_never_seen, login_not_configured
```

What the report may contain is fixed in code (`report.py`, one pure function, `build_report`):

- a fixed list of keys, in this order (`REPORT_KEYS`);
- numbers, yes/no, `ok` / `not ok`, `never`, `unknown`;
- the version (`0.1.2` shape) and the release (`vN.N.N` or `unknown`), re-checked against a pattern on the
  way out;
- the time to the minute, ages in whole minutes, free space in whole GB;
- `problems`: codes from a fixed list (`database_down`, `migrations_pending`, `worker_never_seen`,
  `worker_stale`, `jobs_failed`, `disk_low`, `login_not_configured`, `tunnel_not_running`, `backup_never_ran`,
  `backup_failed`, `backup_stale`, `backups_none`, `restore_test_failed`, `restore_test_stale`,
  `update_rollback_failed`, and the `..._unreadable` ones);
- the new fields' values: `update_available` is `none`, `unknown` or a release tag; `last_update` is `never`,
  `unknown` or one of the update outcome words; `last_check_age`, `last_backup` and `last_restore_test` are `never`,
  `unknown` or an age (`5 h ago`, with the outcome word in brackets for the last two).

It never contains an email, a name, a file name, a path, raw error text or any value measured from the data.
Measuring (`status.py`) turns every failure into a code: when a reading fails, the log gets the name of
the check and the error's class, never its text. `test_status_leaks.py` plants marker values (athlete and
allowed emails, job arguments, names and locks, file and folder names, the release file, the secret key,
database error text) and checks that none shows up in the page, the report or the log, and that every
line of the report has the fixed shape.

## Update buttons

`POST /status/check-update` ("Check for updates") and `POST /status/update` ("Update to vN.N.N") are the only routes
that act. Both are behind the login like every route, take POST only (GET is 405), and need Django's CSRF token (the
page's forms carry it; `test_update_buttons.py` runs with `enforce_csrf_checks`, because Django's test client skips
the check otherwise). All they do is leave one line in `update-request` (`statefiles.write_update_request`: a
temporary name in the same folder, mode 640, renamed into place, so root sees all of the line or none) and redirect
back to `/status?requested=check|update`. Only one of those two words is ever shown on the page.

The update form carries the release it is for, but the view **doesn't trust it**: the tag must be exactly a `vN.N.N`,
equal the one the view reads itself from `update-available` (the strict reader below), and be newer than the release
running, else 409 and nothing is written. If the file can't be written the answer is a plain 503 and the log gets the
error's class only. `ops/update.sh` then does the same checks again as root (see `ops/README.md`, "Updates").

The files `ops/` leaves for the page are read by `statefiles.py`: at most 512 bytes, a plain file (opened with
`O_NOFOLLOW`, so a link is never followed), ASCII, exactly the expected keys in order and every value of exactly its
shape. Missing is `never`, anything else wrong is `unknown`, and no text of a file ever comes back out.
`ops/tests/test_web_boundary.py` and `ops/tests/test_backup_restore.py` run the real scripts and read what they wrote
with these readers, and feed the file the view wrote into the real `update.sh --from-request`.

## Background worker

Procrastinate keeps its job queue in the same PostgreSQL database (its tables are made by
`trailden-web migrate`). The worker is `trailden-web procrastinate worker`; on the NAS it is the
`trailden-worker` systemd unit.

- Tasks are in `trailden_web/jobs.py`. The worker imports it by itself (`PROCRASTINATE_IMPORT_PATHS`).
  Nothing else is searched for tasks.
- The only task is `trailden.heartbeat`, every minute: it writes the time into the one row of
  `core_workerheartbeat`. The status page reads that row. Procrastinate has its own worker table, but a
  worker's row is deleted when it stops, so it can't say "last seen 3 hours ago".
- A finished job is deleted (`PROCRASTINATE_WORKER_DEFAULTS`: `delete_jobs: successful`), so one job a
  minute doesn't fill the table. A failed job stays, and the status page counts it.
- When a worker starts it also queues the heartbeat of the minute that just passed, so the page shows
  "0 min ago" a moment after the start. A tick that was missed while no worker ran is not made up.
- `trailden-web procrastinate worker --one-shot` works through the queue and stops (the tests use it).

## Running it on your own machine

`trailden_web.settings_dev` is for a developer's machine: DEBUG on, a throwaway secret key, hosts
`localhost` and `127.0.0.1` only, and it starts with no environment variables. With
`TRAILDEN_DEV_LOGIN_EMAIL` set, every request counts as that address, with no token. That works only
when the dev settings are loaded (they alone define the setting) and DEBUG is on. Never use these settings
on the NAS.

```
# a database of your choice: a folder with its unix socket (or a host), a database name and a role
export TRAILDEN_DB_HOST=/path/to/socket/folder TRAILDEN_DB_NAME=postgres TRAILDEN_DB_USER=postgres
DJANGO_SETTINGS_MODULE=trailden_web.settings_dev .venv/bin/trailden-web migrate
TRAILDEN_DEV_LOGIN_EMAIL=dev@example.invalid DJANGO_SETTINGS_MODULE=trailden_web.settings_dev \
    .venv/bin/trailden-web runserver 127.0.0.1:8102
```

Then open http://127.0.0.1:8102/ . Without `DJANGO_SETTINGS_MODULE`, `trailden-web` uses the production
settings, which need `TRAILDEN_SECRET_KEY` (this is how the NAS runs `migrate`).

`trailden-web` is Django's `manage.py` as a console script (`trailden-web check`, `makemigrations`, ...).
gunicorn runs `trailden_web.wsgi:application`. A command name with a hyphen (`status-report`) is turned into
its module name (`status_report`) in `manage.py`.

To try the worker too: run it in a second terminal with the same environment,
`DJANGO_SETTINGS_MODULE=trailden_web.settings_dev .venv/bin/trailden-web procrastinate worker`, and watch
http://127.0.0.1:8102/status.

## Tests

```
.venv/bin/pytest web/tests
```

The tests need the PostgreSQL 16 server programs (`initdb`, `pg_ctl`; on Ubuntu the package
`postgresql-16`). A test that needs the database starts a private server of its own in a temporary
folder: no network port, a unix socket in a short path, deleted at the end of the run. Tests that don't
need the database never start it. Nothing connects to Cloudflare: the keys come from a fake, and the real
download function is replaced by one that fails the test. Keys and tokens are made up in the tests.

- `test_access_verifier.py`: every refusal above, the key cache and the 60-second rule.
- `test_access_middleware.py`: real requests, cookie only, not configured, dev login.
- `test_web_routes.py`: walks the URL configuration and checks that every route refuses a request without
  a token, so a new route can't slip through. It fails on a pattern it can't turn into a path.
- `test_web_settings.py`: production and dev settings in fresh Python processes.
- `test_web_leaks.py`: no token or email in a refusal or its log.
- `test_status_report.py`: the report builder (pure), the problem codes, and the release-file reader.
- `test_web_status.py`: the status page, `collect_status()` with a failing database, disk or probe, the
  `status-report` command (also the exact `trailden-web status-report` call in a fresh process), and the tunnel
  reading (stand-in `systemctl` scripts, one per answer; `conftest.py` gives every other test no systemctl at all, so
  the tunnel reads `unknown` and no test depends on the machine it runs on).
- `test_status_leaks.py`: nothing planted shows up in the page, the report or the log.
- `test_web_jobs.py`: the heartbeat task is registered and periodic, and a real worker
  (`procrastinate worker --one-shot`) runs a queued heartbeat and deletes the finished job.
