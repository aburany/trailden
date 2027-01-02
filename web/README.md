# trailden-web

The Trailden web app: Django, PostgreSQL, run by gunicorn on the NAS container, with a background worker
(Procrastinate). So far it has the login check, a health check, a status page with a report to paste, the
worker with its jobs, the JSON API (Django Ninja; five endpoints so far, see "The API"), and the serving of the
pages that step 7 builds in `ui/` (see "The built pages"; until they are built, `/` is a plain page that says
so). The systemd units are in `ops/systemd/`; the Cloudflare tunnel
that makes the app reachable is `trailden-tunnel.service` there (see `ops/README.md`, "Web address").

```
Browser -> Cloudflare Access (email one-time code) -> Cloudflare Tunnel -> gunicorn 127.0.0.1:8000
```

Cloudflare Access sits in front, but the app does not trust that. Every request except `GET /healthz`
must carry a valid Access token, and the app checks it itself.

## Login check

Code: `src/trailden_web/access.py`. Reasons for a refusal are fixed codes (below); a token, an email or a
library's error text is never logged or shown. A keys download that fails adds one line that says what kind of
failure it was (see "How it works").

| Situation                                        | Answer                          | Logged reason               |
|--------------------------------------------------|---------------------------------|-----------------------------|
| `GET /healthz`                                   | open (see Health check)         | -                           |
| `GET /healthz` with a `Host` that isn't allowed  | 400 "Bad Request"               | `access_bad_host`           |
| Team, audience or allowed emails not set         | 503 "Login not configured yet"  | `access_not_configured`     |
| Cloudflare's keys can't be had                   | 503 "Login check unavailable"   | `access_keys_unavailable`   |
| Database can't make the athlete row              | 503 "Login check unavailable"   | `access_database_unavailable` |
| Token header line over 8,190 bytes (see below)   | 431, from gunicorn, not the app | none (gunicorn logs a line) |
| No token / not a token / over 8,192 characters   | 403 "Forbidden"                 | `access_missing_token`, `access_malformed` |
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

gunicorn answers first when a header line is longer than 8,190 bytes, its name and line end included (its
`limit_request_field_size`): a 431 "Request Header Fields Too Large" HTML page, and the request never reaches
the app. For `Cf-Access-Jwt-Assertion: <token>` that is a token of 8,164 characters or more, so behind
gunicorn the app's own limit (8,192 characters) never comes into play; it counts where gunicorn isn't in
front (the development server, the tests). gunicorn logs `Invalid request from ip=...: limit request headers
fields size`, without the header. Every answer that comes from the app carries `Server: gunicorn` (gunicorn
adds it, without its version); gunicorn's own error pages, the 431 among them, carry no `Server` line.
(Review 3, N5; measured with gunicorn 27.0.1 and the unit's flags.)

How it works:

- The token is read from the header `Cf-Access-Jwt-Assertion` only. The `CF_Authorization` cookie is never
  used.
- Keys come from `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`, through the repo's own HTTPS
  helper (`trailden_connectors.http`: https only, 5 s timeout, 256 KiB cap, no redirects). Only the `keys`
  list is read, never `public_cert` or `public_certs`. A token is checked against the one key its `kid`
  names. Keys must be RSA, `use` `sig`, `alg` `RS256`, at least 2048 bits, and public.
- **The whole download has one deadline: 10 seconds** (`KEYS_DEADLINE_S`). The helper's 5 s timeout counts
  for each step (connecting, each read), so a reply that trickles in, a piece every few seconds, could go on
  until gunicorn kills the worker at 60 s (`--timeout 60`), and the browser got gunicorn's 500 page instead of
  the 503 below (review 3, A2). Now the download runs in a helper thread and the request waits for it at most
  10 seconds; DNS, connecting and TLS count too. A download cut off that way is left to end by itself and what
  it brings is thrown away; while it still runs, no second download is started (so cut-off downloads can't
  pile up), and the answer is 503 at once. 10 s is far under gunicorn's 60, and the real reply (a few
  kilobytes) takes well under a second.
- The keys are cached for **10 minutes** per process (`KEY_TTL_S`; it was an hour). A `kid` we don't have
  causes a new download, at most one per 60 seconds. Every download counts toward that limit, a failed one
  too. After the 10 minutes the keys are downloaded again, and if that fails the app answers 503: old keys are
  not used past their time. About six downloads an hour per worker.
- **A key Cloudflare withdraws still passes for up to 10 minutes**: as long as a worker has it cached. Keys
  can be rotated by hand at any time (Cloudflare's docs warn about "an outdated cache" without naming a time);
  with an hour's cache a withdrawn key passed for up to an hour (review 3, A4). A new key is picked up at once
  (an unknown `kid` downloads again).
- Within the minute after a download, an unknown `kid` is 403 if that download worked (it said the key isn't
  published), and **503 if it failed**: nobody knows whether the key is published, and right after Cloudflare
  rotates its key the honest answer for the owner is "the check can't be made", not "your token is bad"
  (review 3, A3). A key that is cached keeps working meanwhile.
- A failed download logs one line, at most one a minute per worker: `access: the keys download failed (<kind>)`.
  The kind is the error's class (`KeysTooSlow` for the deadline, `JSONDecodeError`, ...), for the transport's
  own error its code and its cause's class (`ConnectorError: network_error, cause TimeoutError`), `status <n>`
  for a refused download, or `no usable key`. Never the error's text: it may quote the address. So a bug in
  reading the keys and a network failure can be told apart (review 3, B1). Each refused request logs its
  reason code as before.
- On success the request gets `request.athlete` (the `Athlete` row for the lower-cased email, created on
  first sight). Emails are compared in lower case. Only plain ASCII addresses count: some other letters
  lower-case to ASCII ones (the Kelvin sign becomes "k").
- The settings refuse a wrong value at start (a mistyped team domain must not look like "not set up yet").

### Who gets in

The app means to let only a person in. What it can and can't promise (review 3, claim 6):

- **A service token is refused**, of the kind Cloudflare documents: an empty `sub` and a `common_name`
  (`access_service_token`). It is refused again if it has no email (`access_no_email`) or an email not on the
  list (`access_email_not_allowed`).
- **Other ways to sign in without a person** exist at Cloudflare: an mTLS certificate and a Linked App Token.
  Cloudflare doesn't show what their tokens hold, and the app can't tell from a token how its holder signed in.
  So for those the email list is the only gate: such a token gets in if it carries an allowed email (and the
  Access policy lets that way of signing in through).
- **A token is a pass**, as with any web login: anybody who holds a copy of the owner's valid token gets in
  until it expires (`exp`), a script too. The app checks the token, not who sends it.

### What Cloudflare says

As given in the task and read on 4 December 2026. This step had no network and did not read the pages
again, so check them if a rule below ever looks wrong:

- https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/
- https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/application-token/

The facts the code is built on:

- Validate the request header `Cf-Access-Jwt-Assertion`. Don't fall back to the `CF_Authorization` cookie.
- Keys: `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`. The JSON has `keys` (JWKs with `kid`,
  `kty` RSA, `alg` RS256, `use` sig), `public_cert` and `public_certs`. Select the key by the token's `kid`.
  Keys rotate every 6 weeks, and old keys stay valid for 7 days (the default: see point 3 below).
- Algorithm RS256 only.
- `iss` must equal `https://<team>.cloudflareaccess.com`. `aud` must contain the application's AUD tag (a
  list in the examples; a string is accepted too). Require `exp`, `iat`, `iss`, `aud`; check `nbf` when
  present; leeway 60 seconds.
- `type` must be `app`. `org` is the global session token and is refused.
- A service token has an empty `sub` and a `common_name`. Only a person may sign in (see "Who gets in" for
  what that does and doesn't cover).

Cloudflare's pages were read again on 5 December 2026 (review 3). Nothing in them contradicts the code, but in
four places the code is firmer than they are:

1. **Service tokens.** The pages show one kind (empty `sub`, a `common_name`). An mTLS certificate and a
   Linked App Token are not shown, and an empty `sub` is not shown to mean a service token only. This check
   can only refuse (a person's token of that shape would be refused too), so it fails closed. But it can't
   catch the kinds not shown: for those the email list is the only gate (see "Who gets in").
2. **RS256.** The only algorithm shown, not said to be the only one. If Cloudflare adds another, every login
   is refused until the code changes: it fails closed.
3. **Rotation.** Every 6 weeks is the default; keys can also be rotated by hand at any time, and the pages
   warn about "an outdated cache" without a time. A new key works at once. This one does not fail closed: a
   withdrawn key still passes for up to 10 minutes (see "How it works").
4. **`iat`.** In both example tokens, but the pages' own sample requires only `exp`, `iss` and `aud`. A token
   without `iat` is refused: it fails closed.

## Health check

`GET /healthz` is the only request that needs no login. It answers `200` with the body `ok` when the
database answers `SELECT 1`, and `503` with `not ok` when it doesn't. Nothing else is ever in the body.
Only that exact path and only GET: `HEAD /healthz`, `/healthz/` and every other path need a token. The
`Host` header must still be an allowed host (`127.0.0.1` and `localhost` are by default). The login check
checks it itself, with Django's own rule, and answers a bad one with a plain `400 Bad Request` and the reason
code `access_bad_host`. Left to Django, a bad `Host` there was an ERROR with a 12-line traceback that quoted
the header twice (review 3, A6); the other paths answer 403 before any `Host` check.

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
| `TRAILDEN_DATA_DIR`            | Where the app's files live: the workout files (see "Workouts") and the backups. Never created by the app | `/srv/training/data` |
| `TRAILDEN_RESULT_DIR`          | The folder only root can write, where `ops/` leaves its small result files (`update-available`, `update-check`, `update-result`, `backup-result`, `restore-test-result`, and the backup manifest `backups`). The app only reads them | `/var/lib/trailden-state` |
| `TRAILDEN_RELEASE_FILE`        | One line with the release tag, written by `ops/bootstrap.sh`          | `<TRAILDEN_RESULT_DIR>/release` |
| `TRAILDEN_STATE_DIR`           | The app's own folder: where the update buttons write their request (`update-request`), the only file the app writes there for `ops/`, and where the Withings login is kept (`withings-login-<athlete>.json`; see "Weight from Withings") | `/var/lib/training` |
| `TRAILDEN_ENCRYPTION_KEY` | Encrypts what comes from Withings and what he types in on the page "Health" (32 characters or more, made by `ops/bootstrap.sh`; see "Weight from Withings"). Without it, or with one too short, the app starts and does everything else, and stores and reads nothing of these. Losing it loses the values of "Health" for good: he keeps a copy (`ops/README.md`, "Keep a copy of the key") | not set |
| `WITHINGS_CLIENT_ID`, `WITHINGS_CLIENT_SECRET` | The developer app at Withings, typed in with `ops/set-secret.sh withings`. Without both, "Connect Withings" isn't offered | not set |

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
  check (with the token) runs after it, for the status page's buttons and for every unsafe API call (see "The
  API"). The development settings trust the origins in `TRAILDEN_DEV_ORIGINS` (see "Running it on your own
  machine").
- The middleware, in order: the login check, the origin check, our headers (`headers.py`), Django's security
  headers, WhiteNoise for the built files (`serving.py`), then Django's common, CSRF and frame middleware.
  WhiteNoise answers a file before anything below it runs, so everything above it sees its answers, and the
  login check guards the files like every page.
- The production CSRF cookie is named `__Host-csrftoken`: the browser keeps it for this exact host only, over
  https, and refuses one set by a sibling host. (It needs `Secure`, so the development settings keep the
  plain name.)
- The update buttons answer 409 while a request is waiting for the NAS or an update is running (a "running"
  result older than two hours counts as a crashed update), and for 15 seconds after a request the page sent
  (`TRAILDEN_UPDATE_PRESS_GAP_SECONDS`, in `settings_common.py`; the test settings set it to 0). See "Update
  buttons".
- If Cloudflare's keys can't be fetched or read for any reason (the network, an unexpected reply, a bug in the
  transport, a download that takes longer than 10 seconds), the answer is 503 "Login check unavailable", never
  an error page.
- A release tag has at most nine digits in each number (`v1.2.3`): a longer one is not a release anywhere
  (the buttons, the files the scripts leave).
- `CSRF_COOKIE_SECURE` and `SESSION_COOKIE_SECURE` are on. There is no `SECURE_SSL_REDIRECT`, and the
  app does not trust `X-Forwarded-Proto`: nothing the client sends decides what the app thinks of TLS.
- The production settings refuse to load when `TRAILDEN_DEV_LOGIN_EMAIL` is in the environment at all, even
  empty. The development settings refuse to load where `/etc/training` exists (the NAS's config folder; a link
  counts too). So a stray `DJANGO_SETTINGS_MODULE=trailden_web.settings_dev` in an env file of the NAS can't
  switch on DEBUG and the dev login there (review 3, N1). The path is fixed on purpose: a variable to move it
  would sit in the same env files.
- **What reaches the log before the login** (review 3, A6). A refusal by the login check logs its reason code
  and nothing else: Django's own line for the answer (`Forbidden: /<path>`, with whatever path the caller chose,
  up to 4 KiB) is dropped by a filter on the `django.request` logger (`access.RefusedRequestLogFilter`, in
  `LOGGING`). A bad `Host` is logged by Django as `Invalid HTTP_HOST header (the value is not logged)`, without
  the header and without the traceback (`access.DisallowedHostLogFilter`); before the login that can't happen
  any more (see "Health check"). After the login Django still logs the path of every 4xx and 5xx (see "The
  API"). **What the app can't stop:** gunicorn's own lines come before the app sees a request. A request line or
  a header line it can't parse is logged as it came (`Invalid request from ip=127.0.0.1: Invalid HTTP request
  line: 'GET /x\x00 HTTP/1.1'`, the query string included), and a HEAD answer gets `WSGI app sent body bytes on
  a no-body response`. Through Cloudflare only a signed-in person reaches gunicorn; on the NAS anybody who can
  reach 127.0.0.1:8000 can write such lines.

## Status page and report

`GET /status` (behind the login like everything but `/healthz`, linked from the app's menu) is plain
server-rendered HTML, no JavaScript. The link back to Home is on top. It shows:

| Line | Meaning |
|---|---|
| Release | the tag in `TRAILDEN_RELEASE_FILE`. Only `vN.N.N` on one line counts; anything else, a missing file or a file over 64 bytes shows "unknown" |
| Time now | to the minute, on the clock of the athlete's home zone (UTC when it can't be read; the report below stays in UTC) |
| Database | answers `SELECT 1` |
| Migrations not applied | Django's migration plan, Procrastinate's included |
| Worker last seen | minutes since the heartbeat job last ran, or "never". More than 5 minutes is a problem |
| Jobs waiting, Jobs failed | counts of Procrastinate jobs in `todo` and `failed` |
| Free space on the data folder | whole GB (rounded down) on `TRAILDEN_DATA_DIR`. Under 5 GB is a problem |
| Login fully configured | team domain, audience and at least one email are all set |
| Tunnel (web address) | `running`, `not running`, `not set up` or `unknown`: whether the `trailden-tunnel` service is up. It is read with `systemctl show -p LoadState -p ActiveState trailden-tunnel.service` (fixed arguments, 3 s limit, a clean environment; any failure is `unknown`). `LoadState` is needed to tell "not set up" from "not running": systemd calls a missing unit `inactive` too. "Running" is not "Cloudflare accepted it". `not running` is a problem; `not set up` and `unknown` are not |

| Last backup | how long ago the last `ops/backup.sh` ran and how it ended, e.g. `5 h ago (ok)`; `never` is a problem, so is a failed one or one older than 36 hours |
| Backups kept (only when that is a problem) | how many dumps are in `TRAILDEN_DATA_DIR/backups` and in the manifest (only names of exactly the shape `backup.sh` writes are counted; none is shown). None is a problem |
| Last restore test | `3 d ago (ok)`. `never` is not a problem (the first one runs on the first of the month); a failed one, or one older than 45 days, is |
| Weights from Withings | `off`, `never` or `12 min ago (ok)`. No good fetch for a day while connected is a problem. What a fetch counted is in Settings only: the report is pasted into a chat |
| Key for Withings and Health (only when it is missing) | `missing`: nothing that Withings sends or that he types in on "Health" can be stored or read |

The last column says `ok` or `check`, and nothing beside a value that is `unknown`: nobody could read it. The package's
version is in the report only.

Below the table is the **Updates** box: the release running, the newest release the last check found, when that check ran, how
the last update ended (in words), and two buttons. See "Update buttons" below.

Under that is a **report for pasting** in a `<pre>`, folded shut (`<details>`). The same text comes from
`trailden-web status-report` (on the NAS: `ops/manage.sh status-report`), which still prints every field when
the database is down, so it works when the page can't (the login check answers 503 first then). It also runs
without Django's system checks, so a missing or broken build of the pages (the check `trailden_web.E001`,
which stops `migrate`, `check` and the worker) doesn't stop it: the report names it as the problem
`build_incomplete`, never which file (`trailden-web check` says that).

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
garmin_sync: 12 min ago (ok)
garmin_last_run: listed 9, came 2, had 0, unread 0, simple 0, failed 0, given_up 0
withings: 12 min ago (ok)
encryption_key: there
progress_answers: up to date
problems: worker_never_seen, login_not_configured
```

What the report may contain is fixed in code (`report.py`, one pure function, `build_report`):

- a fixed list of keys, in this order (`REPORT_KEYS`);
- numbers, yes/no, `ok` / `not ok`, `never`, `unknown`;
- the version (`0.1.2` shape) and the release (`vN.N.N` or `unknown`), re-checked against a pattern on the
  way out;
- the time to the minute, ages in whole minutes, free space in whole GB;
- `problems`: codes from a fixed list (`database_down`, `migrations_pending`, `worker_never_seen`,
  `worker_stale`, `jobs_failed`, `disk_low`, `build_incomplete`, `login_not_configured`, `tunnel_not_running`,
  `backup_never_ran`, `backup_failed`, `backup_stale`, `backups_none`, `restore_test_failed`,
  `restore_test_stale`, `update_rollback_failed`, `update_request_stuck`, `garmin_sync_failing`, `withings_failing`, `encryption_key_missing`, `progress_failing`, and the `..._unreadable` ones);
- the new fields' values: `update_available` is `none`, `unknown` or a release tag; `last_update` is `never`,
  `unknown` or one of the update outcome words; `last_check_age`, `last_backup` and `last_restore_test` are `never`,
  `unknown` or an age (`5 h ago`, with the outcome word in brackets for the last two);
- the Garmin sync: `garmin_sync` is `off`, `never`, `unknown` or an age with one of the fixed result codes, and
  `garmin_last_run` is `none`, `unknown` or seven counts. It is a problem only when it is on and has failed for more than
  a day (`garmin_sync_state.FAILING_AFTER`), or when its hour came more than a day ago and nothing ran: a job that fails
  before the run says nothing itself. The same for the fetches from Withings;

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
the check otherwise). All they do is leave one line in `update-request` (`statefiles.write_update_request`: written
whole to a temporary name in the same folder, mode 640, then linked into place, so root sees all of the line or none)
and redirect back to `/status?requested=check|update`. Only one of those two words is ever shown on the page.

**Never over a request that is there.** The line is put in place with `os.link`, which fails when the name exists,
and the answer is then 409. It used to be a rename, which replaces: two presses at the same moment both passed the
check before it, both were told "Requested", and the second replaced the first, so an update request could be lost
while its browser said "Requested" (review 3, A5: 15 times in 40). A link (or anything else) where the request goes
is never replaced or followed either.

**15 seconds between two presses.** `ops/update.sh` deletes the request first thing, so "a request is waiting" is over
a moment after each press, and nothing spaced the presses: 12 presses in 0.1 s were all taken (review 3, A1). The
path unit stops watching when the service is started too often (`systemd.path(5)`; see `ops/README.md`, "Updates",
point 5). So both buttons refuse a press (409) for `TRAILDEN_UPDATE_PRESS_GAP_SECONDS` = 15 seconds after the last
request the page sent, also when root has taken it already. 15 seconds: at most 5 requests in any minute from the page,
so the page alone never starts `trailden-update.service` more often than the old limit of the path unit (5 in 60 s)
or systemd's default start limit (5 in 10 s), and the path unit's present limit (100 a minute) is far away; a check (a
git fetch of a second or two) is long done by then. The time is the page's own record, the empty file
`update-request-sent` next to the request (its time is when the last request was sent; root never reads it). Root's
files can't be the record: root writes nothing for some answers (`busy` and refused updates while a failed rollback is
on record), and `update-check` gets its time only when a check ends. A refused press does not start the gap again.
A record that is not a plain file never blocks the buttons; a time ahead of the clock counts only while it is less
than 15 seconds ahead. During the gap the page shows no button and says "A button was pressed a moment ago. Reload
this page in a few seconds." The test settings set the gap to 0, because many tests press twice in a row (among them
`ops/tests/test_web_boundary.py`); the tests of the gap use 15, and a test pins 15 in production and development.

**A request nobody picks up is a problem.** A request that has waited 5 minutes or more while no update runs is the
problem `update_request_stuck` (the report's `problems` line; the page says "The NAS has not picked it up" and points
to `ops/README.md`, "Updates", point 5). Root takes a request within a second; the longest a request waits outside an
update is behind a check that is still fetching, which `update.sh` cuts at 2 minutes. While an update runs (a
"running" result less than two hours old) a waiting request is not stuck: the service runs one request at a time. The
time is that of the request file.

**While a failed rollback is on record** (`update-result` says `rollback_failed`, also the record of an update that was
cut off, step `none`), `ops/update.sh` refuses an update request and changes nothing (`ops/README.md`, "What the status
page reads"). So the page offers no "Update to" button then and says, in one line, "The last update needs fixing on the
NAS first (see "If an update fails" in ops/README.md). Until then the NAS refuses an update from this page; "Check for
updates" still works." A press of "Update to" from an older page is answered 409 and nothing is written. An update
that was cut off has a sentence of its own: "The update to vB was cut off before it ended (when), and nothing was
rolled back. It may have stopped half way: see "If an update fails" in ops/README.md, part "If an update was cut off"."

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
- The task there is `trailden.heartbeat`, every minute, before everything else that waits: it writes the time into the
  one row of `core_workerheartbeat`, then takes up lost jobs (below). The other tasks are in `training/jobs.py`. The status page reads that row. Procrastinate has its own worker table, but a
  worker's row is deleted when it stops, so it can't say "last seen 3 hours ago".
- A finished job is deleted (`PROCRASTINATE_WORKER_DEFAULTS`: `delete_jobs: successful`), so one job a
  minute doesn't fill the table. A failed job stays, and the status page counts it.
- When a worker starts it also queues the heartbeat of the minute that just passed, so the page shows
  "0 min ago" a moment after the start. A tick that was missed while no worker ran is not made up.
- **When it is stopped** (SIGTERM: an update, a restart) it takes no new job and waits for the one that runs. After 5
  seconds (`shutdown_graceful_timeout`) that job is told so (`context.should_abort()`). Two ask: the Garmin
  sync ends before its next request, and a load recompute between two parts (it saves a job that goes on from its
  mark). Every other job runs to its end, as long as the unit's `TimeoutStopSec` (60 s) allows, or is killed then and
  taken up again. This holds for plain functions, which all our tasks are: an `async def` task would be cancelled in the middle.
- **A job whose worker is gone goes back into the queue** (`lost_jobs.py`). A worker that dies without a word (a power
  cut, `kill -9`, the memory killer) leaves its job at `doing`, and Procrastinate doesn't take it up by itself. The
  heartbeat job does, so within about a minute after a worker runs again.
  - The worker counts as gone when it gave no sign of life for 30 s (it writes one every 10 s) **and** no process holds
    the job's lock any more: every job holds a PostgreSQL advisory lock while it runs, which goes with its process. A
    worker asked to stop gives no sign of life while it finishes its job; the lock keeps the job its own.
  - Every task may run twice: it works in transactions under the athlete's or the file's lock, and looks first at what
    there is to do. Keep it so in a new task, make it with `retry=lost_jobs.AGAIN`, and never close the database
    connection in it: the job's lock would go with it (tests hold the code to both).
  - A job whose database connection was cut (PostgreSQL was started again) is a lost one too, not a failed one: it goes
    back into the queue. The worker itself ends then, with exit code 0, which is why its unit says `Restart=always`.
  - One lost job that can't be moved holds up no other.
  - A job that lost its worker 3 times (`MAX_RUNS`) ends as failed: the status page counts it. A file whose reading did
    that is stored as failed (`internal_error`), and the next update tries it again. The Garmin sync leaves no failed job
    behind (`COMES_AGAIN`): the next look does its work, and the sync says itself how it goes.
  - The pages count a job as running only while its worker gave a sign of life in the last 2 minutes
    (`lost_jobs.working`, `freshness_read.py`): after that they say "Stuck", not "Updating".
- `trailden-web procrastinate worker --one-shot` works through the queue and stops (the tests use it).

## The API

Django Ninja, mounted at `/api/v1/` (code: `src/trailden_web/api/`). Made once, in step 7.0, so no page decides
these things again. Ninja's defaults are wrong for this app in six ways (design review of 7 Dec, M1); every one
is set here:

| What | Ninja's default | Here |
|---|---|---|
| Docs page and schema route | `/docs` (loads Swagger from a CDN) and `/openapi.json` | none. The contract is the file `web/openapi.json` |
| CSRF | switched off for its routes | Django's check (the token, and its Origin rule) on every unsafe call, as for the status page |
| JSON with NaN or infinity | written, and no browser parses it | refused: the answer is a 500 (and a failing test) |
| A body that isn't JSON (`text/plain`, a form) | parsed anyway | 400 `bad_request`; NaN and infinity in a body too |
| Errors | HTML for a 404, a 405 and a 500; a 500 logs the exception's text | JSON of one shape; a 500 logs the class name and the operation only |
| Cache | no `Cache-Control` | `no-store` (the header middleware) |

**Sign-in.** One auth class for every endpoint (`core.SignedIn`): the athlete the login check set on the
request. No endpoint takes an athlete id from the client. A call that is not GET, HEAD, OPTIONS or TRACE also
needs Django's CSRF token in the `X-CSRFToken` header (Ákos, 7 Dec: the API follows the status page's rule).
The token comes from `GET /api/v1/me` (`csrf_token`), because the cookie is `HttpOnly`. So an unsafe call
passes three checks, in this order: the login check (403, plain text), the origin check (403, plain text) and
the token (403, `{"code": "csrf_failed"}`). An unsafe call to a path under `/api/` that no route has is refused
by Django's own CSRF check before any route: under `/api/` that refusal is the same JSON
(`CSRF_FAILURE_VIEW`, `views.csrf_failure`); elsewhere it stays Django's page.

**Errors.** Every answer of the API other than 2xx is JSON (the login and origin checks answer before it, in
plain text, as for every page): `{"code": "<fixed code>"}`, and for a 422 also `"detail"`, a
list of `{"loc": [...], "type": "<code>"}`: where (`"body"` or `"query"`, then the field's name) and which rule
(pydantic's code, such as `missing` or `string_too_long`, or the endpoint's own, such as `zone_refused`). Never a
sentence, never the value sent, and in `loc` only the input schema's own field names and list indexes: the key
of a `dict` field or the name of a field the schema doesn't have is the client's text, so it is left out. The
codes so far: `not_found` (404, also any unknown path under `/api/`), `method_not_allowed` (405, with
`Allow`), `csrf_failed` and `forbidden` (403), `bad_request` (400), `too_large` (413: a body over Django's
`DATA_UPLOAD_MAX_MEMORY_SIZE`, 2.5 MB), `invalid_request` (422, pydantic's), `zone_refused` (422) and
`internal_error` (500). An unexpected exception is
logged as `api: <operation id> (<method> <route pattern>) failed (<class name>)`, for example
`api: probe_item_patch (PATCH api/probe/items/<int:item_id>) failed (LookupError)`: the route's placeholders,
never the values of the real path, and never the exception's text. Django also logs the path of every 4xx and
5xx (`Not Found: /api/v1/...`): that is one reason for the rule on paths below.

**The contract is a file.** `web/openapi.json` is the API's OpenAPI schema; the front end's TypeScript types
are made from it (`ui/`, step 7 phase B). A test holds the file equal to `api.get_openapi_schema()`. After a
change to an endpoint, write it again:

```
DJANGO_SETTINGS_MODULE=trailden_web.settings_dev .venv/bin/trailden-web openapi_schema > web/openapi.json
```

It lives in `web/`, outside the package: the server never needs it, and the NAS's wheel doesn't carry it.

**The API's rules** (design review, S2), for every endpoint that comes later:

- Every operation has an explicit `operation_id` (it becomes the front end's name for it; the default would
  change when a function moves); the API refuses to start without one. Several operations may share a path
  (`GET` and `PATCH /workouts/{id}`).
- Units are in the names, in SI: `distance_m`, `moving_s`, `avg_speed_mps`. The front end formats (km, min/km)
  in one place.
- Every float an endpoint **takes** (body, query or path) is `schemas.Finite` (pydantic's `allow_inf_nan=False`):
  `1e999` is a number to the JSON parser (infinity to Python), and a query or a string can say `nan` or
  `inf`. They are a 422 (`finite_number`). A test reads every input schema for a bare `float`. Answers may
  hold plain floats: the renderer refuses NaN and infinity there (a 500).
- Every answer is JSON, or a 204 with no body: the fetch wrapper (`ui/src/api/client.ts`) reads nothing else
  (a contract test).
- Every operation signs in through the API's one `SignedIn`: no router or operation in `api/` passes its own
  `auth=` (a test reads the code, another the mounted operations).
- Times: an instant is UTC (`start`), with the offset the watch recorded (`utc_offset_min`, can be null) and,
  from the server, the local `day` and `local_start` (`training/days.py`). **The browser never works out a day**:
  it lacks the home zone rule, and its own zone is wrong on a trip. "Today" comes from the server too (`me`).
- Nothing personal in a URL **path**: no date, coordinate or name (Django logs paths). Use query parameters.
- An id of another athlete answers 404, the same as no such id.
- Every list is paged (`offset`, `limit`; the answer says the next offset).
- Codes and numbers, not sentences: an English text (`explain_en`) is an extra field, never the only form. A
  reader's `ValueError` (a bad scope, the first day after the last) is mapped per endpoint, not by a global
  handler.
- A query parameter an operation doesn't name is **ignored**, not refused (Ninja's way, held by a test of the
  heatmap): so a value that must not be in a URL is never asked for in one. A position (a map's box) goes in a
  POST body, never a URL (review of 7c, S1): the one call that takes one is `POST heatmap/detail` (heatmap round
  2), with the CSRF token and the origin check as every unsafe call.
- A stored string that the contract's enum no longer names (a sport family the engine renamed, its scope, a
  form's reason: rows of an older engine, until the update) is left out of the answer, never a 500, and the
  answer logs one line with the fixed code `unknown_value`, what kind of value and how many, never the string
  (`core.as_known`, `core.log_unknown`; review of 7c, C3). A workout of such a sport in a day's list is
  counted with the others, so the shares still add up.
- Endpoints call the readers (`training/*_read.py`, `training/days.py`) and the one clock (`trailden_web.clock`),
  never the ORM and never `timezone.now()`: a test reads the package's code to check.

**The clock.** `trailden_web.clock.now()` is "now" for every endpoint; the readers take `now` or `today` as an
argument. A test sets it with the `clock_at` fixture.

**The endpoints so far.**

| Call | Answers |
|---|---|
| `GET /api/v1/me` (`me`) | `email`, `home_zone`, `today` (in the home zone), `first_workout_day` and `last_workout_day` (local days; null without workouts), `last_line_day` (of the last workout with a line on the heatmap, which opens on that year; null without one), `counts` (`workouts`, `files_waiting`, `files_failed`), `release` (`vN.N.N`, null when unknown), `csrf_token` |
| `PUT /api/v1/me/home-zone` (`set_home_zone`) | takes `{"home_zone": "America/New_York"}`; answers the zone and today in it. Through `days.set_home_zone`, which marks the rows whose days the change moves. A name that is not a zone: 422 `zone_refused`; the athlete's lock not free within a few seconds: 409 `busy` |
| `GET /api/v1/home` (`home`) | the first page in one answer (below, "Home"): `today`; `week` (its Monday `start`, `through`, `workouts`, `pending`, `distance_m`, `moving_s`, `load_points`, `not_training`: how many of the week's are marked so and in none of these, `sports`: each `sport`, `workouts`, `distance_m`, `usual_distance_m`; `weeks` to compare with, `weeks_needed`, and `usual`: null, or the median `workouts`, `moving_s`, `load_points` and how many are `pending`); `fitness` (the `FitnessChart` of all sports, the last 6 weeks); `latest` (at most 5 of the `Workout` above, those marked "Not training" too); `records` (at most 4 workouts of the last `records_days` that hold all-time records: each its `workout`, its most telling record `best` with the record before it, `compared_value` and `compared_before`, how many `others` it holds, and `to_check`) and `records_more` (workouts); `milestones` (the round numbers reached in the same days, one a ladder, at most 3, the most telling first: `sport` or null for all, `measure`, `goal`, `name`, `day`, `workout_id`); `streak_weeks`, `this_week_counts`; `days` (four whole weeks: `day`, `workouts`, `pending`, `counts`, `not_training`); `progress` (the sports with a word on the page "Progress" now: `sport`, `words`); `records_to_check`; `cards` (below, "The cards"): `cards` (in the order he added them: `key`, and `sport` or `weight`), `choices` (every card he can have, or has: `key`, `shown`) and `suggestion` (null, or `key`, `show` or hide, `count`, `of_weeks`); `pending`, `outdated`. Takes nothing |
| `PUT /api/v1/home/cards/{key}` (`set_home_card`) | shows or hides a card: takes `{"shown": true}`; answers `key` and `shown`. Safe to repeat: the same again changes nothing. A key the app doesn't know: 404 |
| `POST /api/v1/home/suggestions/{key}/not-now` (`home_not_now`) | no suggestion about this card for 90 days from now; takes nothing, answers `key` and whether it is `shown`. Safe to repeat. Unknown key: 404 |
| `GET /api/v1/thresholds` (`thresholds`) | the thresholds page (below): `today`, `keys` (each `key`, `in_force`: null or its `value`, `source` (`typed`, `accepted`, a copy of another sport's, or the guess for the resting heart rate) and since when; and `entries`, its history, oldest first, each with an `id`) |
| `GET /api/v1/thresholds/offers?offers=open\|steps` (`threshold_offers`) | the suggestions as they are now (`open`), or the steps of the past, oldest first (`steps`): `items`, each its value, what it takes the place of, from when, the workouts it rests on, its confidence, its warnings (codes), the max heart rate it `needs`, whether it `fits`, the `days` it rests on (the resting heart rate's only) and `reworks` (the same: how many workouts of each sport get another load when it is accepted; null for the others); `resting_hr_files`: `read`, `reading` or `unread` (below, "Thresholds") |
| `POST /api/v1/thresholds/entries` (`set_thresholds`) | values typed in: takes `{"since": "2026-11-02" or null, "values": [{"key": "ride.ftp", "value": 255}, ...]}` (null: all his past workouts), all or none stored; answers the page as the GET does. Refused, on the field at fault: 422 `value_out_of_range`, `beats_not_whole` (half a heart beat), `repeated_key`, `day_refused`, `threshold_not_under_max`; a `since` that is not a `YYYY-MM-DD` text: 422 |
| `POST /api/v1/thresholds/remove` (`remove_threshold`) | a value taken back: takes `{"id": 7, "value": 250}`, the value he saw with it (in the body, so it is in no address); answers the page. 409 `entry_changed` when that entry holds another value now (a value typed again for the same day keeps its id); 409 `max_needed` for a max a threshold heart rate counts with; another athlete's: 404 |
| `POST /api/v1/thresholds/accept` (`accept_threshold`) | one suggestion, or a threshold heart rate with the max it needs, never more (422 `one_at_a_time`): takes `{"offers": "open", "accept": [{"key", "made_at", "value"}]}`; answers the page. 409 `suggestion_gone` when the list no longer makes it with that value |
| `GET /api/v1/garmin-sync` (`garmin_sync`) | the Garmin sync (Settings): `enabled`, `running`, `asked`, the last run (`last_run`, `result`, `counts`), `next_run`, `hold_until`, and the given-up workouts (`missed`, at most 20). Never asks Garmin |
| `PUT /api/v1/garmin-sync` (`set_garmin_sync`) | on or off: takes `{"enabled": true}`; answers as the GET does. 409 `sync_taken`: another athlete has it on |
| `POST /api/v1/garmin-sync/run` (`run_garmin_sync`) | "Sync now": saves a job, answers as the GET does. 409 `sync_off`, `sync_running`, `sync_waiting` (Garmin is left alone until `hold_until`), `sync_too_soon` (within five minutes of the last run) |
| `POST /api/v1/thresholds/dismiss` (`dismiss_threshold`) | "Not now": takes `{"offers": .., "dismiss": {..}}`; 204 |
| `GET /api/v1/workouts?offset=&limit=&year=&sport=&name=` (`workouts`) | one page of the list, newest first: `items` (each a `Workout`, below), `offset`, `limit`, `next_offset` (null on the last page), and (page fixes, S5) `year` (the year asked for; null: every year), `total` (the workouts listed on all the pages) and `years` (every year with workouts, newest first, whatever year was asked for). `activities_read.page` as it is. `year` 1900 to 9998: the workouts whose local day is in it. `offset` 0 to 1,000,000, `limit` 1 to 200 (default 50); anything else is a 422 on that query field. **`sport`** (one of the sport families; the one shown, so his own correction counts) and **`name`** (at most 100 characters) list only those; the answer gives both back, and `sports`, every sport with workouts. A name is found when each word of `name` is in his own name for the workout or in its source's, in any order, no matter the case or the accents (`names.holds_words`); a workout without a name isn't found by the sport's name the page shows. The words are compared in Python (two queries for all the names, 13 ms with five years of workouts), and never logged |
| `GET /api/v1/calendar?month=YYYY-MM` (`calendar`) | a month as six weeks, built by the server: `month` (the month answered), `today` (the athlete's), `prev` and `next` (`"2026-10"`; null past 1900 and 9998), `weeks` (six: `start`, its Monday; `days`, Monday to Sunday, each `day`, `in_month` and its `workouts`; `totals`). Without `month`: the month of the athlete's today. A month that isn't one: 422 `string_pattern_mismatch`; a year outside 1900 to 9998: 422 `month_refused` |
| `GET /api/v1/freshness` (`freshness`) | whether what the pages show is up to date: `pending`, `stalled`, `why` (codes), `outdated` and `changed` (below) |
| `GET /api/v1/workouts/{workout_id}` (`workout`) | one workout's page (step 7b, below): `workout` (the `Workout` above), `edit` (`name`, `sport_override`, `rpe`), `records_choice` (his word on its records: `none`, `fine` or `left_out`; swim records fix, part 2), `as_recorded` (the file's own summary), `source_name` (the title it came with, "" without one: what an empty name of his gives), `avg_heart_rate` and `avg_power`, `load_method` and `load_confidence`, `outdated`, `records` (its badges at the time) with `records_pending` and `records_outdated`, `new_squares` (the squares no workout before it went through; null while some of the history's squares are still being worked out, or for a workout that doesn't count or whose line is missing or can't be read) |
| `GET /api/v1/workouts/{workout_id}/route` (`workout_route`) | the line for its map: `state` (`route`, `none`, `pending`, `missing`: below), `outdated`, `indoor` (null without a row), `box` (`south`, `west`, `north`, `east`; null without a line) and `segments` (each `kind`, `route` or `cut`; `coordinates`, longitude first; `seconds`, each point's second after the first) |
| `PUT /api/v1/workouts/{workout_id}/edit` (`set_workout_edit`) | the edit form, whole (step 7b, below): takes `{"name": "...", "sport_override": "run" or null, "rpe": 7.5 or null}`; answers the workout's page as `GET` does (worked out again when the sport or the RPE changed). `name` at most 300 characters, one line: no control character (Cc), line or paragraph separator (Zl, Zp) or bidi control, anywhere (`string_pattern_mismatch`); stored without white space at its ends, `""` when nothing in it shows; `sport_override` from `Sport`; `rpe` a JSON number (strict: not `true`, not `"7"`, `float_type`) above 0, at most 10, finite; nothing else (an unknown field is refused). A refusal is a 422 on the field, nothing stored; a sport the engine can't work the load out for: 422 `edit_refused`; the athlete's lock not free within a few seconds: 409 `busy`; streams gone or broken: 409 `streams_missing` or `streams_unreadable`; its file's row gone: 409 `no_source`; any other storage failure: 500 (logged with its code) |
| `PUT /api/v1/workouts/{workout_id}/records-choice` (`set_workout_records_choice`) | the switch (swim records fix, part 2, below): takes `{"choice": "none" \| "fine" \| "left_out"}`, nothing else; answers `workout_id`, `records_choice` and `records_pending` (the records job waits), never the workout's page (that reads the streams; the switch never does). Another athlete's workout, or none: 404; "fine" or "left_out" for a workout without a file (it has no records): 409 `no_records`, nothing stored; the athlete's lock not free within a few seconds: 409 `busy`; anything else: 422 |
| `PUT /api/v1/workouts/{workout_id}/not-training` (`set_workout_not_training`) | the switch "Not training" (below): takes `{"not_training": true}` or `false`, nothing else; answers `workout_id`, `not_training` and `pending` (the fitness rows and the records wait for the worker), never the workout's page. Any workout, one without a file too. Another athlete's, or none: 404; the athlete's lock not free within a few seconds: 409 `busy`; anything else: 422 |
| `GET /api/v1/fitness?first=&last=&scope=` (`fitness_chart`) | the form chart (step 7c, below): one scope's numbers for the local days `first` to `last` (`YYYY-MM-DD`, both included), one value a day: `scope`, `form_unit` (`points` for `all`, `percent` for a sport), `first`, `last`, `today`, `days`, `load`, `fitness`, `fatigue`, `form`, `form_reason`, `settled_from` (`fitness`, `fatigue`, `form`), `usual` and `usual_reason` (a sport's usual level of form; null for `all`), `scopes` (every scope the athlete has numbers of), `form_floor` (the fitness, in points, under which a sport's form has no value: the model's setting, for the page to say), `pending`, `outdated`. `scope` one of `all` and `sport:<family>` (default `all`; anything else a 422 `enum`); a day that isn't one, or outside 1900 to 9998: 422 `day_refused`; `last` before `first`: 422 `range_refused` on `last`; more than 7320 days: 422 `range_refused` on `first` |
| `GET /api/v1/fitness/day?day=&scope=&limit=` (`fitness_day`) | one day of a scope explained (step 7c, below): `day`, `scope`, `form_unit`, `today`, `stored` (false: a rest day worked out on read; null: no numbers), `load` (`value`, `workouts`, `fitness_input`, `fatigue_input`), `fitness` and `fatigue` (`value`, `settled`, `previous`, `input`, `time_constant_days`, and `by`: `value`, `carried`, `workouts` (each `workout_id`, `day`, `days_ago`, `sport`, `load_points`, `weight`, `share`; largest first, at most `limit`), `others`, `others_share`, `adds_up`: whether they add up to the number shown), `form` (`value`, `settled`, `reason`, `made_from_day`, `fitness`, `fatigue`), `usual` (`value`, `reason`, `fitness`, `slow_fatigue`; null for `all`), each number with the engine's sentence as `explain_en`, `form_floor`, `pending`, `outdated`. `limit` 1 to 200 (default 20); a day that isn't one: 422 `day_refused`; a day without numbers (before the first workout, after today) answers with none |
| `GET /api/v1/records?sport=&year=` (`records`) | each sport's records (step 7c, below): `sport` (null: every sport with records), `year` (null: all-time), `sports` (each `sport` and its `efforts`: `effort`, the engine's code, and `entries`, today's best three: `rank_now`, `rank_at_time`, `value` with its `unit`, `day`, `workout_id`, `new`), `index` (every sport with records and the `years` it has records of), `pending`, `outdated`. `sport` from `Sport` (422 `enum` otherwise); `year` 1900 to 9998 |
| `GET /api/v1/records/new?limit=` (`records_new`) | the entries announced as new and found in the last 7 days, newest first: `since`, `records` (each `sport`, `effort`, `year`, `rank_at_time`, `rank_now`, `value`, `unit`, `day`, `workout_id`, `found_at`), `pending`, `outdated`. `limit` 1 to 50 (default 50) |
| `GET /api/v1/records/check` (`records_check`) | the check of the records (swim records fix, part 2, below): `sports` (the sports checked: `swim`), `suspects` (the workouts whose all-time records or places look wrong, newest first: each `workout_id`, `sport`, `day`, `reasons` (codes: `watch_distance`, `far_ahead`: its records' together) and `records`: every all-time record it holds, and its 2nd and 3rd places that have a reason: `effort`, `place` (1: the record), `value`, `unit`, `race_clock_s`, `next_value` and `next_race_clock_s` (the record's: the all-time 2nd's), `reasons` (its own; empty: it looks right)), `left_out` (the workouts left out of the records, any sport, newest first: `workout_id`, `sport`, `day`), `pending`, `outdated` |
| `GET /api/v1/records/milestones` (`records_milestones`) | what the training adds up to (below): `today`, `sports` (all sports together, `sport` null, then each sport with a workout: `ladders` (`measure`: `workouts`, `distance`, `climb`, `moving_time`, or `squares`, which only all sports together have, once 100 are reached, with `next` null; `total`; `steps`, lowest first: `goal`, `name` (`everest` or null), `day`, `workout_id`; `next`: `goal`, `name`, `missing`, or null), `eddington` (`number`, `unit_m`, `days_missing`; null for a sport without one), `best` (`measure`, and `month`, `year`, `this_month`, `this_year`, each `first_day` and `value`; null for all sports)), `pending`, `outdated`. Metres, seconds or a count. No parameter |
| `GET /api/v1/streaks` (`streaks`) | the streaks for the athlete's today: `today`, `days_current`, `days_longest`, `weeks_current`, `weeks_longest` (each `length`, `first_day`, `last_day`), `today_counts`, `this_week_counts`, `pending`, `outdated` |
| `GET /api/v1/totals?period=&count=&scope=&skip=` (`totals`) | the last `count` weeks, months or years up to the athlete's today, and the one after it when a workout is dated there already (a trip east), oldest first, **every one listed** (one without a workout as zeros): `period`, `scope`, `today`, `totals` (each `first_day`, `workouts`, `distance_m`, `moving_s`, `climb_m`, `load_points`, `without_points`), `pending`, `outdated`. `period` one of `week`, `month`, `year` (required); `count` 1 to 1000 (default 12); `scope` `all` (default) or `sport:<family>`; `skip` 0 to 10,000 (default 0): the `count` periods that end so many before today's (page fixes, S5: the page's "Earlier") |
| `GET /api/v1/heatmap?year=&sport=` (`heatmap`) | one year's light (25 m) lines of the outdoor workouts anywhere in the world, or every year's without a year (step 7c and heatmap round 2, below; `display_read.heatmap`), oldest first: `year` (null: every year), `sport` (null: every sport), `lines` (each `workout_id`, `sport`, `segments`: lists of `[longitude, latitude]` to 5 decimals, the training segments only, never a cut one), `points`, `capped`, and `pending`, `missing`, `outdated` of that year (of the whole history without one). `year` 1900 to 9998 (local days; optional); `sport` a `Sport`. No box: a position never goes into a URL (a box sent anyway is ignored, as every query parameter an operation doesn't name) |
| `POST /api/v1/heatmap/detail` (`heatmap_detail`) | the detailed (3 m) lines of a zoomed-in map's box (heatmap round 2, below; `display_read.heatmap_detail`): takes `{"south": .., "west": .., "north": .., "east": .., "year": 2026 or null, "sport": "run" or null}` (degrees: latitudes -90 to 90, longitudes -360 to 360, JSON numbers only; `year` 1900 to 9998, null: every year; nothing else); answers `year`, `sport`, `box` (the box asked grown by a quarter of its size on every side: what the lines are clipped to), `lines` (as the GET's, each clipped to `box`: the pieces that meet it, every point a stored one), `points`, `capped` (the newest kept). A box spanning more than 0.2 of a degree either way: 422 `box_too_large`; south above north or west above east: 422 `box_refused` (on `north` or `east`); codes only, never a value sent |
| `GET /api/v1/explored?year=&sport=` (`explored`) | the squares of the map the outdoor training went through (below, "Explored squares"; `explored_read.explored`): `year`, `sport` (null: every one), `squares` (columns of equal length, a square each: `column`, `row` on the zoom-14 grid, `workouts`, `in_year`, `first` and `newest`, each a place in `visits`), `visits` (`workout_id`, `day`), `total`, `new` (null without a year), `block` (the side of the largest full one), `sports` (every sport with squares, whatever was asked), `capped`, `pending`, `missing`. `year` 1900 to 9998, `sport` a `Sport`; no box, and a tap asks for nothing |
| `GET /api/v1/workouts/{workout_id}/chart?max_points=&first_s=&last_s=` (`workout_chart`) | its thinned streams (`display_read.chart`, for phase B's charts): `chart` (`seconds`, the window `first_s` to `last_s`, `bucket_s`, `elapsed_s`, `distance_m`, `distance_total_m`, `channels` with `mean`, `low`, `high` each) or null with `problem` (`streams_missing` ...). `max_points` 1 to 2000 (default 1000), `first_s` 0 to 1,209,600, `last_s` 1 to 1,209,601 (14 days, the longest workout the engine reads); a window that holds no second of the workout: 422 `window_refused` on the bound at fault (`last_s` not after `first_s` or after the workout's end; `first_s` at or after its end) |

Privacy: a zone, a date or a name sent to the API comes back in no error and reaches no log (`test_api.py`; the
calendar's month too, `test_api_workouts.py`). The route answer is the one that holds positions: the one door
they leave the server through, to the page (`test_api_workout_page.py` plants a place and finds it in no log).

**The thresholds page** (`api/thresholds.py`, readers in `training/thresholds_read.py`, writes in
`training/thresholds.py`; tests in `tests/training/test_api_thresholds.py`). **A value changes only when the athlete
types it or accepts it**: no list is ever accepted as a whole, by the API either.

- **The two lists are made again at each call**, not stored: on five made-up years (1,696 workouts) either takes about
  0.17 s, so the page asks for them apart from the values (a few ms) and nothing has to be kept in step. An accept
  makes the list again under the lock and takes only what it still says, at the value he saw.
- **Warnings are codes.** The engine's own, and one of ours: `first_max_hr`, on every first max heart rate: the highest
  recorded one may be under his real one.
- Every write waits for the athlete's lock a few seconds at most (409 `busy`), as an edit does. A change answers at
  once; the load is worked out again by the job, and `freshness` says `pending` until it is done.

**A workout's page** (step 7b, `api/workout.py`; tests in `tests/training/test_api_workout_page.py`, through the
real store path and jobs). The id is the path's one value (`{int:workout_id}`, 1 to the largest bigint: past it,
or 0, a 422 on the path before any query; not a number, no route: the JSON 404). Another athlete's workout, or
none, is `404 not_found` on all three. Through the readers only:

- **The numbers** are the list's (`activities_read.detail`, the 7a `Workout`). **The averages of heart rate and
  power** are the chart reader's: `display_read.chart(..., max_points=1)`, the whole workout as one bucket, its
  mean of the cleaned streams on the training seconds (no other formula in the API; a test holds them to the
  load's own averages, which exist only when a threshold makes that method possible). None while pending, without
  the stream, when the streams can't be read, or when the engine refuses the chart (an `EngineError`: logged as a
  warning with its code; the page itself still answers). The file's own summary is `as_recorded`, apart.
- **`outdated`**: its rows are there but out of date, by the version recompute's own rule
  (`recompute.outdated_rows`: read by another engine, a row of another version or settings, the route made for
  another family; the recompute works out these and the missing ones, `recompute.stale_activity`). A missing row
  is `pending` (the 7a meaning: no numbers), not outdated: the 7.0 review asked for the two apart. Rows worked out for
  another sport than the workout's own now (an override they were never worked out for: no edit path leaves
  that, `processing.save_edit` works the rows out in its own transaction) name the workout's own sport, with no
  numbers: a page never shows the old sport as the workout's. The list keeps the rows' sport (step 7a) until then.
- **`records`**: `records_read.activity_entries`, its entries as they stood when it was done: `effort` (the
  engine's code), `year` (null: all-time), `rank_at_time`, `rank_now`, `value` with its `unit` (`s`, `W`, `m/s`,
  `m`). The page says "2nd best 5 km at the time" (`ui/src/records.ts`). `records_pending`: the records job waits
  (the badges may change, e.g. right after an edit).
- **The route** (`display_read.route`): the 3 m detail line, each point with its second (phase B's hover). **A
  route row that isn't there has one meaning everywhere** (review of 7b, M1): `pending` only while a recompute of
  the athlete waits or runs (`freshness_read.recompute_alive`, the freshness answer's own test: the page asks
  again every 5 s, every 30 s while the worker is stalled, so the map appears by itself), else `missing` (the
  engine refused the line, or a recompute failed: the next update's recompute makes it; the page says so and
  never asks again). The heatmap reader's `pending` and `missing` follow the same rule.
- **The edit** (`PUT .../edit`, through `processing.edit_workout`): **a PUT of the whole edit, on a path of its
  own**, our choice over a `PATCH` of the workout: `save_edit` stores all three values at once, as a form sends
  them, so the call replaces the edit (asking twice writes and queues nothing), and the workout itself is not
  what changes. The CSRF token, as every unsafe call. `edit_workout` takes the athlete's lock, **waiting a few
  seconds at most** (`EDIT_LOCK_WAIT_S`, 3 s: a recompute holds the lock for its whole run, and the request
  would hang behind it, past the app server's 60 s): not free by then, `409 busy`, nothing stored (review of 7b,
  S3; `locks.lock_athlete(wait_s=...)`: PostgreSQL's `lock_timeout` for that one statement, in a savepoint of its
  own). Then it **looks the workout up** (after the lock: what the holder changed counts, S4). **A new name
  alone** (the sport and the RPE as stored) is written and nothing else: no rederive, no mark, no job, no read of
  the streams, so a rename works without them (S1). A new sport or RPE: `save_edit` works the rows out again in
  the same transaction (the new sport's best efforts, load, route), so the answer already has the new numbers;
  the records and the fitness rows wait for the worker (`records_pending`, and the freshness answer says
  pending). The name is the first text the athlete types that the app keeps: one line (refused: Cc, Zl, Zp, the
  bidi controls; a joined emoji or a flag passes, so not all of Cf), stored without white space at its ends and
  as `""` when nothing in it shows (a zero-width space alone, a variation selector; `schemas.name_as_stored`);
  the pages show it as text; a value sent is never echoed in an error or logged (a test plants one). A sport the
  engine refuses rolls the whole edit back (422 `edit_refused`).
- **The chart** (`display_read.chart`): every parameter bounded in the schema (without a cap one call would send
  the whole 1 Hz stream: a 10-hour ride is 36,000 seconds a channel); the cap is 2000 buckets, about two per
  pixel of a wide chart. The window is checked against the workout's length by the reader (only it reads the
  streams), which raises its own `WindowRefused` naming the bound; the endpoint catches that class only (any
  other error of the reader is a 500).

Queries: the page 6 with the login's (the workout and the home zone, its records and their freshness, the chart
reader's activity, plus the streams file), the route 2, the chart 2 (and the file). The edit takes the lock,
reads the workout and its edit, and works the rows out again only when the sport or the RPE changed; then it
answers the page.

**Home** (the first dashboard, `api/home.py`, its shapes in `api/schemas_home.py`; tests in
`tests/training/test_api_home.py` and `test_training_home_read.py`). One call, because it is the page opened every
morning. `home_read.home` puts the other pages' readers together and works out no number in a second way: the tests hold
each part, to the digit, to the calendar's weeks, `GET fitness`, `GET records`, `records/check` and `GET streaks`.

- **This week** is Monday to today at home, and up to a later day of the week that has a workout already (a trip east),
  as in the calendar's week. **His usual week** is the median of the last 8 full weeks, each counted from Monday up to
  the same weekday, each number on its own. A week off counts as 0. Weeks before his first workout don't count, nor the
  one it falls into (unless on its Monday). Under 3 weeks there is none (`usual` null). Workouts without numbers yet are
  counted apart, for this week and for the usual one.
- **Records**: today's all-time records (the first of each list on the records page) whose workout was in the last 30 days,
  today included (`records_read.records_since`), each with the best of the workouts before it. The two are compared like
  with like, as the check of the records does it: a pool swim from its lengths on its race clock against a watch's time,
  and no comparison when that can't be had. **One entry per workout** (one good run can set ten), at most 4, with its
  most telling record and how many more it holds. Most telling: one that beat an earlier record before the first of its
  list; one nobody doubts before one the records page has a reason for; one with a difference to show before one that
  can't be compared; then the longest distance, the fastest time over a distance (the longest first), the best over a
  duration (the longest first), the longest time, the most climbing. Workouts that beat an earlier record come before
  those with first ones only, the newest first within each. `to_check` when the records page has a reason to doubt any
  of the workout's; one left out is gone once the records are worked out again, as there.
- **The days** use the streak's own rule: 10 minutes of moving time.
- **The threshold suggestions are not in it**: working them out costs more than the rest together, so the page asks
  `thresholds/offers` beside it, once it shows.

- **The cards** (`training/home_cards.py`, whose text has every rule; tests in `test_training_home_cards.py`): the ones he
  chose, below all of this. One for each sport but "other", one for his weight and one for his sleep; a card shows when there is data for it.
  A sport's: the last 12 weeks (`calendar_read.week_totals` of the same workouts), this year so far and last year up to the
  same day (the page Records' rows and days), and its newest workout. It counts distance, or moving time when fewer
  than half of its workouts of the two years have a distance. The weight's: `weight.read`'s last weight, and how much
  the smoothed one changed since 4 and 12 weeks before it. The sleep's: the last night there is, with what is usual and the line on what was unusual, as on the page Sleep. "Not training" is in none of it.
- **One suggestion at a time** (`home_cards.suggest`, a pure function; its test is a table). A week is Monday to Sunday.
  *Show* a sport: workouts in at least 3 of the last 6 weeks, this one included. *Hide* a sport: nothing this week and in the
  6 full weeks before, **and** something else in every one of those (an illness or a holiday hides nothing). *The
  weight* and *the sleep*: the same, with weights or nights on at least 3 days; to hide one, he trained in each of those weeks. To show before to
  hide, a sport before the weight and the weight before the sleep, the most weeks first. Nothing about sports while something waits for the worker or
  the Garmin sync fails, nothing about the weight or the sleep while Withings fails or some of it can't be read. **Whatever he says about a card** (on, off, "Not now") keeps
  the app quiet about it for 90 days (`HomeSnooze`).

Measured on five made-up years (1,699 workouts, 1,072 weights, the dev box, one process): 88 ms and 10.7 KB for the whole
answer, 16.5 KB with four cards (before the cards: 66 ms, 10.4 KB); the cards' own part is about 20 ms. The threshold
suggestions 222 ms. 36 queries with the login's at the most, whatever the history (a test pins it; 28 before the cards; one is for the line on his last night), and two
more when workouts are left out of the records.

**The form chart** (step 7c, `api/fitness.py`; tests in `tests/training/test_api_fitness.py`, on planted
loads worked out by the real fitness recompute). Through `fitness_read` only; "today" is the athlete's, from
the one clock.

- **The chart** (`fitness_chart`): one scope a call, from a fixed set (`FitnessScope`: `all` and
  `sport:<family>` for every family of `Sport`, a test holds the two equal), lean as `fitness_read.chart` is:
  one value a day for `load`, `fitness`, `fatigue`, `form` (points for `all`, percent for a sport:
  `form_unit`), with `form_reason`, `settled_from` (before it: still building up) and a sport's usual level
  (`usual`, `usual_reason`). `scopes` lists what the athlete has numbers of (a page's picker). The days are
  query parameters (`first`, `last`, "YYYY-MM-DD"; years 1900 to 9998, as the calendar's).
- **The range is capped at 7320 days** (20 years and a few days). Measured on ten made-up years (3,392
  workouts, 3,653 days, a sport's chart with its usual level; a scratch run on the tests' own PostgreSQL, the
  dev box): 406 KB and 90 ms for a sport, 311 KB and 49 ms for `all`; 10 queries with the login's. A chart is
  one value a day, so 20 years is about 0.8 MB and 0.2 s: what "everything" may cost on a long history; a page
  over a longer one shows its last 20 years. The cost is the history's days, not the range's: days before the
  first workout and after today have no numbers and cost nothing.
- **One day explained** (`fitness_day`): the day's rows of the scope (`series`) with the numbers they are made
  of (`previous`, `input`; a form's `made_from_day`, `fitness`, `fatigue`), the engine's sentence for each as
  `explain_en` (an extra: the numbers are the answer), what each workout adds to its fitness and its fatigue
  (`contributions_of`: each with its `workout_id`, a page links to it, its `sport`, its `load_points`, the
  `weight` it counts at and its `share`), and a sport's usual level with what it is made from (`fitness`,
  `slow_fatigue`: value = 100 x (fitness - slow_fatigue) / fitness). **The list of workouts is cut** (our
  choice, instead of paging it): a fitness counts every workout of the history a little (ten made-up years:
  3,392 for the classic number), so it lists the `limit` largest (default 20, at most 200) and sums the rest
  (`others`, `others_share`): `carried` + the listed shares + `others_share` is the number (a test). Measured on
  the ten years: 80 ms and 7 KB (limit 20), 88 to 118 ms and 59 KB (limit 200); 18 queries with the login's.
- **Does the list add up?** The workouts are worked out from the loads as they are now, with today's
  settings; the numbers are the stored rows. They differ while a new workout or an RPE or sport edit waits for
  the worker (`save_edit` writes the load at once, the rows wait: `pending`), and when the rows come from other
  settings or another engine (`outdated`). `by.adds_up` says whether the workouts' sum is the number shown
  (within about 1e-9, relative or absolute: `fitness_read.ADDS_UP_WITHIN`), and the page says so next to the
  list (review of 7c, S2; tests plant an RPE edit and a new workout before the worker, and rows made under
  other time constants).
- `form_floor`: the fitness (points) under which a sport's form has no value, the model's setting
  (`min_fitness_for_form`), so a page never says a number of its own (review of 7c, C6).
- Both say `pending` and `outdated` (`fitness_read`'s state). A day sent is never in an error or a log (a
  test sends days of every refused shape).

**The heatmap** (step 7c, phase C, and heatmap round 2, `api/heatmap.py`; tests in
`tests/training/test_api_heatmap.py` and `test_api_heatmap_detail.py`, on route rows planted as the readers' own
tests plant them). Through `display_read.heatmap` (the light lines, asked for the whole world) and
`display_read.heatmap_detail` (the detailed lines of a zoomed-in map's box) only.

- **A year at a time, or every year** (our choice, plan item 58, over a cap on the whole history or paging; every
  year since heatmap round 2): an answer is one calendar year of local days, or the whole history when no year is
  asked (the page's "All years"; its default stays one year, that of the last workout with a line). Measured on ten made-up years
  (2,904 workouts, 2,112 outdoor lines with 88,000 points: eight weeks of the made-up plan stored through the real
  path, their rows copied a week at a time; the tests' own PostgreSQL, the dev box): the whole history at once 64
  ms in the reader and 2.2 MB as one answer; **one year 24 to 26 ms and 216 to 223 KB** (about 209 lines, 8,600 to
  8,900 points), one year's runs 16 ms and 92 KB; 4 queries with the login's. (Measured with 6 decimals: 5, below,
  send less.) Every year on the route-store's ten years (below, "Ten years, measured", and the table here): 163,643
  points, 82 % of the cap.
- **An answer is capped at 200,000 points** (`POINTS_MAX`, about 5 MB at the measured 25 bytes a point): the
  newest lines are kept and the oldest left out, and the answer says so (`capped`). A size limit, not a promise
  that a year fits: the engine keeps an overview line under 2,000 points, so 100 workouts at that most fill it;
  the public samples average 93 points a line at 25 m (engine README, "The route line"), so a year of 400
  outdoor workouts like them is about 37,000 points, and **ten such years would be about 370,000: "All years"
  will likely be capped on a real history** (its oldest lines left out, the page says so). Real years will show how
  near it comes.
- **No box in a URL** (review of 7c, S1): the GET takes a year and a sport and nothing else; it always reads the
  whole world. A query string is a URL, and anything between the browser and the app (a tunnel's edge, a proxy, the
  development server's request lines) may log a whole URL, while Django logs only paths. A box sent anyway is
  ignored, as every query parameter an operation doesn't name (a test holds it: the answer is the whole world's,
  and none of the box's numbers is in it or a log). **The box goes in a POST body, never a URL**: the detailed
  lines' call.
- **The detailed lines** (heatmap round 2, `POST heatmap/detail`): zoomed in, the light line (25 m, made for zoom
  12, where it is two pixels) shows its corners. From **zoom 13** on (four pixels there), once the map has stood
  still a quarter of a second, the page asks for its view's box and draws the answer in place of the light lines
  where the answer covers (the page cuts both at the answer's box: detailed inside, light outside, meeting at the
  edge); below 13, and outside the answer, the light lines (`ui/src/map/HeatmapMap.tsx`, `ui/README.md`). The
  answer is each outdoor workout's stored 3 m `detail` line, training segments only, **clipped** to the box grown
  by a quarter of its size on every side (so the lines don't end at the screen's edge while it pans): the runs of
  its pieces (point to next point) whose own box meets the grown box, by `meeting`'s rule (modulo 360), so every
  point sent is a stored one, a piece that crosses the box with both ends outside is kept, and a line that leaves
  and comes back is two parts (`display_read.clipped`). Same sport and day rules as the light lines. **One query**
  (two with a year: the home zone): the filter on the stored box first, newest first, at most 1,001 rows, so a
  detail line is loaded only for a workout whose box meets the box asked (a test runs the query again and counts
  its rows); the detail is read as text and parsed one line at a time, so the rows past a cap cost no parsing (a
  `::text` cast in SQL made the database write the text of every meeting row before sorting: twice the time).
  **Bounded three ways:** a box over 0.2 of a degree either way is refused (`box_too_large`: twice the frame's
  widest map at zoom 13; the page shrinks a larger view, a tilted one, to the limit around its middle first); at
  most **1,000 lines** are read and **80,000 points** answered (about 1.7 MB as the API writes it, 0.4 MB
  gzipped), the newest first (`capped`; the page leaves the others light and says "the newest are drawn in detail,
  the others stay light"). No new stored line, no migration, no engine change: the clip happens on the way out.
- **Measured** (heatmap round 2; the route-store's ten made-up years: 2,347 outdoor lines, 1.1 million detail
  points and 163,643 light ones, a home area where most workouts start and four trip places; through the real calls,
  the login check, Ninja and its renderer included, best of 3, of 5 for the GETs (single runs of the slowest detail
  call ranged from 400 to 570 ms); the asked box is the view at that zoom, 1152 x 576 pixels on a
  desktop, 390 x 448 on a phone):

  | Call | Time | Lines | Points | JSON | gzipped | Capped |
  |---|---|---|---|---|---|---|
  | GET, every year | 531 ms | 2,347 | 163,643 | 3.5 MB | 1.0 MB | no |
  | GET, one year | 40 ms | 235 | 16,279 | 352 KB | 105 KB | no |
  | detail, home, zoom 13, desktop, one year | 80 ms | 165 | 16,842 | 359 KB | 86 KB | no |
  | detail, home, zoom 13, desktop, every year | 423 ms | 781 | 79,958 | 1.7 MB | 405 KB | yes (points) |
  | detail, home, zoom 13, phone, one year | 52 ms | 104 | 5,582 | 122 KB | 28 KB | no |
  | detail, home, zoom 13, phone, every year | 401 ms | 756 | 42,128 | 918 KB | 209 KB | yes (lines read) |
  | detail, home, zoom 16, desktop, every year | 284 ms | 294 | 4,733 | 115 KB | 23 KB | no |
  | detail, a trip place, zoom 13, desktop, one year | 10 ms | 7 | 488 | 11 KB | 3 KB | no |
  | detail, a trip place, zoom 13, desktop, every year | 39 ms | 75 | 7,983 | 170 KB | 41 KB | no |

  Every detailed answer is under about half a second and under 2 MB; a year (the page's default) under 0.1 s.
  Where the time goes at home over every year (a profile of one run, about 490 ms then): the query 69 ms
  (1,001 rows), parsing 834 lines 129 ms, the clip about 50 ms, rounding and the answer's objects 132 ms,
  Ninja's check of the answer and its rendering about 110 ms. Near home nearly every line passes through the
  box, so the cost is parsing whole lines: what sets the 1,000-line cap. A coarser third stored line (10 m:
  45 % of the 3 m line's points on the public samples) would parse about half as much and let more lines in under
  the same time; **parked, not built** (it needs a migration and a recompute). The GET of every year spends
  about 400 of its 531 ms on rounding and rendering 163,643 points, not in the reader; while a line is
  pending, the page asks for it again every 30 s (3.5 MB each time on these ten years).
- **Points to 5 decimals** of a degree (about a metre), rounded on the way out: the stored lines have the engine's
  6 (`display/route.py`'s `DECIMALS`, for a workout's 3 m line), which the heatmap doesn't need. No change to the
  engine or the stored lines (review of 7c, C6).
- **Positions.** Both answers hold where the athlete trains and go to the heatmap page only: `no-store` (the API's
  header), nothing logs them, and a refused request answers codes only, never a value sent (a test sends marked
  numbers and looks for them in the answers and the log). The page's address holds the year (`all` for every
  year) and the sport, never a place; the detailed lines' query key holds the box in memory only (TanStack's cache,
  never storage), dropped when nothing shows it; a call the map no longer needs is cancelled. Neither Django's
  logging (its root logger is at `WARNING`) nor PostgreSQL's (no `log_min_duration_statement`; ops sets
  `log_min_error_statement = panic` on the app's role) writes the box of the detail query.
- `pending` and `missing` are the route's (above): a workout without a line is `pending` while a recompute of
  the athlete waits or runs (the page asks again, every 30 seconds: the frame's freshness answer asks every 5,
  and when its pending state clears every page's data is asked again), `missing` otherwise (the next update
  makes it: the page doesn't ask again); `outdated`: a line of another version, drawn as it is. **All three are
  of the year asked** (review of 7c, S4: a line missing in 2017 says nothing about 2026), of the whole history
  without one, its workouts chosen as the lines are: by their start with two days to spare, then by their local day
  (every sport: a workout without its line has no sport of the heatmap yet). The detailed answer has no flags of its
  own: the light one's notices stay on the page.
- The GET's `sport` parameter is for other callers: the page filters the light lines by sport itself (a sport is a
  change of filter, not a call). The detailed call takes the page's sport, so it answers only what is drawn.
- **The colours are the page's work** (heatmap round 3): how many workouts pass a place is counted in the browser, from
  these same two answers (`ui/README.md`, "The heatmap": how it counts, the scale, the legend). No call, no stored line and
  no number of the server's changed for it.

**Explored squares** (`api/explored.py`, `training/explored.py`, `training/explored_read.py`; the rules are in
`engine/README.md`, "Explored squares"; tests in `tests/training/test_training_explored.py`).

- **Stored with the line:** `ActivityRoute.squares` (four bytes a square), `squares_grid` (the grid they are of) and
  `squares_line` (the `computed_at` of the line they are of). `store_route` writes them in the same save. Squares count only
  when both are right and the bytes can be squares (`explored.fresh`, in SQL); others are still to be filled, and are made
  again: the release before this one writes a line without touching them, and a stored value can be damaged.
- **Filled from the stored lines:** the update's recompute saves the job `trailden.fill_squares`, and `progress_look`
  saves it again when some are left. 50 lines a step, **no file is read**: 3 seconds for 2,600 workouts. The command
  `recompute` fills them itself and prints how many.
- **Everything else is worked out on read**, from the squares of every outdoor workout that is training (`is_training`):
  an edit, a deletion or a "Not training" changes it at once. "New" in a year is a square
  no workout was in before that year; with a sport, no workout of that sport: a square once walked in can be new for the rides.
- **A map holds at most 20,000 squares** (`SQUARES_MAX`): past that the newest visited stay, `capped` says so, and the
  numbers count them all.
- **`pending`:** some squares are still to be made from a stored line (the job waits or runs, or the look of the next hour
  saves it), or a workout has no line yet and a recompute is on its way. The map shows what there is, a workout says nothing
  of new squares and there is no squares milestone: an older workout could still take them.
- **`missing`:** a workout has no line and no recompute is on its way (the next update makes it), or its stored line can't
  be read (`squares` is null beside the right grid and line; the job doesn't try it again, a line written anew does).
  It may stay so, so it holds up neither the new squares nor the milestone; the page says some workouts aren't counted.
- **Queries:** the call 3 (4 with the login's); the workout page 2 more; the milestones 1 more, 2 once a step is reached; Home
  the same. The heatmap's lines and a workout's route: none more.
- **Measured** on ten made-up years (2,600 outdoor workouts in 13,000 different squares; in brackets 5,200 workouts in 24,000):
  every year's map 35 ms (62), one year 33 (61), a workout's new squares 8 to 12 (15 to 22), the milestones 17 (30). About 3 ms
  (6) of each is the look for damaged squares. So nothing is kept a second time.
- **Positions.** A square is a place: none is in an address, a log, an error, a job's arguments or a `repr` (the leak test
  looks for the plain and the packed form). Only the year and the sport are asked for.

**A pool swim's two clocks** (the swim records fix, part 1; `engine/README.md`, "Best efforts by distance").
A pool swim with lengths has its distance efforts on swim time (the effort's value: the rests at the wall left
out) with the race clock next to it (`race_s` in the stored jsonb: the rests in). The records carry it:
`Achievement.race_s` (migration `0013_pool_race_clock`; null for every other entry, and it ranks nothing), kept
by the records pass like any other value of an entry (a change of it alone updates the row). The API sends it
as `race_clock_s` on a records entry, on what is new and on a workout's badges; the pages say "swim time 20:00;
race clock 21:00" (`ui/src/records.ts`, `clocksValue`), or only the time when there is none. **A swim recorded
with GPS is in no list by distance** (the engine's rule): after the update's recompute its old entries are
retired by the records pass, as any entry no longer made.

**The records page** (step 7c, phase B, `api/records.py`; tests in `tests/training/test_api_records.py`, on a
season planted by `training_helpers.plant_workouts`: best-efforts and load rows, the records worked out by the
real pass). Through `records_read` only; "now" and "today" from the one clock. Six calls, each with
`pending` and `outdated` (`records_read.Freshness`):

- **The records** (`records`): one sport (`Sport`), or every sport with records at once (`records_by_family`:
  one query, not one a sport); all-time or one year (1900 to 9998, as the calendar's). Each entry says whether
  it is `new` (`records_read.is_new`), and carries its workout's id (a page links to it) and its day; the
  `index` says which sports have records of which years (a page's choices). An entry's key never leaves the
  server.
- **What is new** (`records_new`): `new_entries` for the clock's now (the last 7 days), at most 50.
- **The check of the records** (`records_check`, swim records fix part 2; tests in
  `tests/training/test_api_records_check.py`): `records_read.records_check` (below, "His word on a workout's
  records"). A call of its own, not a part of `records` (our choice): it is all-time and swims only, whatever
  sport and year `records` is asked for, and the page asks for it again alone after the switch.
- **The streaks** (`streaks`): `streaks` for the clock's now.
- **The milestones** (`records_milestones`; tests in `tests/training/test_training_milestones.py`): `milestones` for the
  clock's now, every sport's at once: they come from the same rows, so the page's sport picker asks nothing. Measured on
  five made-up years (1,825 workouts): 28 ms and 10 KB, the reader alone 25 ms, before the explored squares' 17 ms; 5 queries with the login's, 6 once squares
  have a step, whatever the history.
- **The totals** (`totals`): **the last `count` periods up to today, every one listed**, the empty ones as
  zeros (`last_periods`): the server says which weeks, months or years there are, so the page does no day
  arithmetic (our choice over a range of days, as the form chart takes: a period's count is what a page
  shows). **And the period after today's when a workout is dated there already** (`recent_totals`; review of
  7c, C2): on a trip east a workout's local day can be home's tomorrow, which at a week's, month's or year's
  end is the next period; that period is read by the same query and listed only when it holds a workout of
  the scope, so nothing is left out until home's midnight and no period is dropped for it. **Further back** (page fixes, S5): `skip` ends the
  list so many periods before today's, with no gap and nothing twice (at most 10,000; so far
  back that the calendar ends, the totals are empty, never an error); the period after today's is on the newest page only. **At most 1000 periods** (19 years of weeks). Measured on ten made-up years (3,392 workouts; the
  tests' own PostgreSQL, the dev box): 522 weeks for all sports 69 ms and 78 KB, for one sport 40 ms; 120
  months 65 ms and 18 KB; 10 years 58 ms; 1000 weeks 76 ms and 143 KB; 5 queries with the login's. The cost
  is the history's rows (the reader reads the range's best efforts once), the answer one row a period: 1000
  bounds it near 150 KB. The other calls on the ten years: all sports' records 8 ms (36 entries, 5.6 KB), what
  is new 6 ms, the streaks 39 ms; 3 to 4 queries each.

**A workout** (`Workout`, in the list and the calendar; `training/activities_read.py` decides it): `id`, `start`
(UTC), `utc_offset_min`, `day` and `local_start` (the server's, `days.py`), `sport` (an enum of the engine's sport
families, `Sport`: the front end's sport module must name every one), `indoor`, `name` (the athlete's, `""` none),
and the **cleaned numbers** of its best-efforts row: `distance_m`, `moving_s`, `climb_m`, `avg_speed_mps` (that
distance over that moving time; null without a distance or with a distance of 0) and the load's `load_points`.
Never the file's own summary. A workout whose best efforts **or** load are not there yet is `pending`, with **no
numbers at all** (step 7a: also when one of the two rows is there, so a page never shows a half). One he marked "Not
training" has `not_training` true and no `load_points`; its other numbers stay.

**The calendar's weeks** (`training/calendar_read.py`): six weeks from the Monday on or before the month's first
day (`trailden_engine.days.week_start`, in the home zone's calendar), read with one `activities_read.between` of
the 42 days (a range is capped at 92 days). **A week's totals are the sums of the workouts the same answer lists
for it**, but for the ones marked "Not training" (`not_training`: how many): `workouts` (the others), `pending` (those
without numbers), `distance_m`, `moving_s`, `load_points` over the rest (`math.fsum`). A test holds each week's totals to what the answer lists, on the history fixture. The
records' totals (`records_read.totals`, the engine's `totals_of`) read the best-efforts rows instead: the two
agree when no workout of the week is pending, and differ when one has its best efforts but not yet its load
(theirs count its distance and time; the calendar shows it as pending and adds nothing). Two queries (the home
zone, the workouts), three with the login's.

**Freshness** (`training/freshness_read.py`, design review S3), one answer for the athlete, in one query:

| State | Means |
|---|---|
| not settled | a number whose history is too short: per number, in the rows (not here) |
| `pending` | something waits for the worker: files not processed yet, or a mark that the records, the fitness rows or the load must be worked out again. The records' and the fitness readers' `pending` together (a test holds them equal); and a missing or stale route line while a recompute of the athlete waits or runs (step 7b, below) |
| `outdated` | rows of another engine version or other settings, or a workout without best efforts: the next update's recompute works them out. The records' and the fitness readers' `outdated` together. So a workout without best efforts is pending in a list (no numbers) while this says outdated. A missing or stale route line when no recompute waits or runs (step 7b) |
| `stalled` | pending, and nothing is working on it. `why`: `worker_silent` (the worker's heartbeat is older than the status page's 5 minutes, or never seen), `no_job` (no job of **this athlete** waits or runs: `todo`, or `doing` in a worker that is there, its arguments' `athlete_id`), with `job_failed` when one of theirs failed |

**`changed`: has anything he sees changed?** (`training/changes_read.py`) 16 hexadecimal digits that differ once something
has: a workout that came or went, a name, a load, a record, a weight, a threshold, his home zone, a day that began, older maths. An
open page compares it with the last one and asks for its data again when it differs (`ui/README.md`). It is a hash of the
sum of the rows' `xmin` (the transaction that wrote each row, which PostgreSQL keeps anyway), a sum for each table, in one
query: no column to keep up, no migration, and a write by hand in the database counts too. It says nothing about him, and
nothing of it is stored or logged. 2.6 ms with a year of workouts, 6 ms with five.

- **What can change without moving it**, on purpose (`NOT_SEEN` gives each table's reason; a test holds the two lists to the
  models, so a new table must be put in one): the daily fitness rows (their job shows as `pending`, and its end makes
  the pages ask), the state of the Garmin and Withings syncs (Settings ask for that themselves), and what a new release of
  the app would say differently.
- **What moves it for nothing:** a row written again with the same values. The page asks once too often, and shows the same.

The job table and the heartbeat belong to no athlete (the scope scan exempts them by name): a job counts only when
its arguments name this athlete, so another athlete's job, or the heartbeat's own, never makes this one look alive
(`test_training_freshness_read.py`). The pages ask it from the frame: every 5 seconds while something is pending
(every 30 seconds while it is stalled: nothing works on it, so it changes in minutes), else once a minute, each time
the window comes back, and at a page change when the last answer is older than 30 seconds; never while the page is
hidden. When a pending state clears, or `changed` differs, they ask for their data again. Those asks are polls: an unreachable server never reloads the page for one (`ui/README.md`).

**The route lines in it** (step 7b). After the first update with route lines, every workout lacks its line for
minutes (the recompute reads every file again), and the pages must say so. A workout whose route row is missing or
stale (`routes.stale_route`: another engine version or settings, or made for another family than its rows; the
version recompute reads the same function) makes the answer **pending while a recompute of this athlete waits or
runs** (a `trailden.recompute` job, `todo` or `doing`, its `athlete_id`), and **outdated** otherwise (the next
update makes it). The same test of "a recompute waits or runs" (`recompute_alive`) tells a workout's own route
apart, `pending` or `missing` (above). Still one query (two more `EXISTS`). The test that held freshness equal to the records' and the
fitness readers' now holds it to them **plus** that rule: pending = theirs or (a stale route and a recompute
alive), outdated = theirs or (a stale route and none); the history fixture writes a current route row (no line)
for each workout it has rows for, so the tests on it read as before.

## The built pages

The pages are a React app (`ui/`, step 7 phase B), built by Vite into `src/trailden_web/frontend/` (the setting
`TRAILDEN_FRONTEND_ROOT`) and **committed to git**: the NAS installs a wheel, has no Node and builds nothing.
No `collectstatic` either, and nothing in `ops/`. The folder name is neither `dist` nor `build`, which
`.gitignore` ignores. How the pages are made, and what the browser check found about the content policy:
`ui/README.md`. After any change in `ui/`: `npm run build` there, and commit the whole folder.

| File | How it is served |
|---|---|
| `index.html` (the shell) | never as a file. `views.app_shell` answers it for `/` and every path no route has, with `Cache-Control: no-cache` (a new release is seen at the next load) and the app policy |
| `.vite/manifest.json` | never. The system check reads it |
| `assets/<name>-<hash>.<ext>` | by WhiteNoise (`serving.AssetsMiddleware`), at `/assets/`, behind the login: `Cache-Control: private, max-age=31536000, immutable`, no `Access-Control-Allow-Origin`, the app policy. ETag, 304 and ranges are WhiteNoise's. A file without Vite's hash in its name: `private, no-cache` |

- **Routes.** `/healthz`, `/status...` (server pages), `/api/...` (JSON) and `/assets/...` (the files) are the
  server's. Every other GET is the shell, and the app reads the path. The pages' own routes may not start with
  `status`, `healthz`, `api` or `assets`: an unknown path under those is a 404 (JSON under `api`), never the
  shell. So a tab open across an update that asks for a chunk the new build doesn't have gets an error, not a
  page. A method other than GET on a client route is a 405.
- **`/status` stays a server page with no script.** It holds the Update button, so it must work when a release
  ships a broken bundle. The app links to it with a plain link.
- **During an update the pages can be blank** until the app restarts: the old process already reads the new
  shell, but found its files at start, so the new build's file names are a 404 until then. `/status` keeps
  working throughout.
- **WhiteNoise's settings** are given in code (`serving._whitenoise_config`), not as `WHITENOISE_*` settings, so
  nothing elsewhere can change what is served: only `<frontend>/assets` at `/assets/`; no `STATIC_ROOT`, no
  `WHITENOISE_ROOT` (it would serve `index.html` and the manifest), no Django finders, no
  `Access-Control-Allow-Origin: *` (WhiteNoise's default). Files are found once at start (in development, on
  every request, so a new build shows without a restart). `django.contrib.staticfiles` is not installed and not
  needed.
- **Vite's names.** The cache header trusts Vite's default `[name]-[hash]` (8 letters, digits, `_` or `-`).
  Don't change Vite's file names, and don't use Vite's `public/` folder (its files land outside `assets/` and
  are not served).
- **No build.** In development before the first build (and in the tests, which plant their own), `/` and every
  client route are a plain server page that says the pages aren't built, with the status link. A release
  without its build doesn't install (the check below).

**The check.** A Django system check (`serving.check_frontend`, id `trailden_web.E001`) says when a build is
missing or incomplete: no `frontend/` folder, no shell, no manifest, a manifest that isn't Vite's, or a file the manifest or the shell's `<script>`
and `<link>` tags name that is missing or outside `assets/`. Under the production settings it is an Error, and
`trailden-web migrate` runs every system check first (a test runs the real command against a planted broken
build): the setup of a release with a broken build stops there, and `ops/update.sh` rolls it back. `trailden-web
check` and the worker stop on it too. `status-report` doesn't: it runs without the system checks and says
`build_incomplete` (above, "Status page and report"). In development it is a Warning (`trailden_web.W001`).

**The build is in git** (`test_frontend_build.py`): `index.html`, the manifest and every file they name are
tracked by git, and the folder holds nothing else (no stale hashed file from an earlier build). The exact
headers are pinned on a real built file read from the committed manifest. **The pages' own gates run in pytest
too** (the same file, a few seconds): `npm run typecheck`, `npm test` and `npm run check:build` in `ui/`, so a
build that isn't what the source builds, API types that aren't the contract's or a client list of server paths
that isn't `views.RESERVED` fails the tests. That test needs `ui/node_modules` (`npm ci` in `ui/`): without it,
it fails, it doesn't skip (the dev box runs the tests; the NAS never does).

**Security headers** (`headers.py`, one middleware):

| Header | Value |
|---|---|
| `Content-Security-Policy` on the shell and every file under `/assets/` (the app policy) | `default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; font-src 'self'; connect-src 'self' https://tiles.openfreemap.org; worker-src 'self'; manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'` |
| `Content-Security-Policy` on everything else (the strict default: server pages, JSON, errors) | `default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'` |
| `Permissions-Policy` | every feature off (camera, geolocation, microphone, payment, usb ...) |
| `Cross-Origin-Resource-Policy` | `same-origin` |
| `Cache-Control` | `no-store` where an answer set none; never on a built file |

The built files carry the app policy too, because a worker started from a file (MapLibre's) runs under its own
file's policy, not the page's. OpenFreeMap is the one outside host (`headers.TILE_HOST`, Ákos' answer of 7 Dec);
its real list of hosts is checked in the browser after phase B. The policy is for the built bundle only: Vite's
own dev server is not behind it.

## Running it on your own machine

`trailden_web.settings_dev` is for a developer's machine: DEBUG on, a throwaway secret key, hosts
`localhost` and `127.0.0.1` only, and it starts with no environment variables. With
`TRAILDEN_DEV_LOGIN_EMAIL` set, every request counts as that address, with no token. That works only
when the dev settings are loaded (they alone define the setting) and DEBUG is on. Never use these settings
on the NAS: they refuse to load where `/etc/training` exists (see "Settings").

```
# a database of your choice: a folder with its unix socket (or a host), a database name and a role
export TRAILDEN_DB_HOST=/path/to/socket/folder TRAILDEN_DB_NAME=postgres TRAILDEN_DB_USER=postgres
DJANGO_SETTINGS_MODULE=trailden_web.settings_dev .venv/bin/trailden-web migrate
TRAILDEN_DEV_LOGIN_EMAIL=dev@example.invalid DJANGO_SETTINGS_MODULE=trailden_web.settings_dev \
    .venv/bin/trailden-web runserver 127.0.0.1:8102
```

With `TRAILDEN_TEST_SITE=1` besides, every page says that it is a test site with made-up data, and the status
page offers no updates (`testsite.py`; only `settings_dev` reads it). Use it for a copy someone looks at next to
the real one: on 1 Jan 2027 the two were mixed up.

Then open http://127.0.0.1:8102/ . Without `DJANGO_SETTINGS_MODULE`, `trailden-web` uses the production
settings, which need `TRAILDEN_SECRET_KEY` (this is how the NAS runs `migrate`).

**Origins.** The origin check refuses an unsafe request whose `Origin` isn't trusted, port included. The
development settings trust the origins in `TRAILDEN_DEV_ORIGINS` (comma separated, each `scheme://host:port`,
nothing after it), by default the development server on 8000 and 8102 and Vite's dev server on 5173, each as
`localhost` and as `127.0.0.1`. Another port: set the variable.

**The pages in development** (step 7 phase B). Run the Django server as above (8102, with the dev login), and
Vite's dev server in `ui/` (5173). Vite serves the pages itself and passes the API and the status page on to
Django, in `ui/vite.config.ts`:

```
server: {
  port: 5173,
  proxy: { "/api": "http://127.0.0.1:8102", "/status": "http://127.0.0.1:8102" },
}
```

The browser then sends Vite's origin (`http://localhost:5173`), which the development settings trust, and the
dev login signs every proxied request in. Vite's dev server is not behind the app's content policy (it needs
inline scripts and a websocket); the policy is checked on the built bundle, served by Django.

`trailden-web` is Django's `manage.py` as a console script (`trailden-web check`, `makemigrations`, ...).
gunicorn runs `trailden_web.wsgi:application`. A command name with a hyphen (`status-report`) is turned into
its module name (`status_report`) in `manage.py`.

To try the worker too: run it in a second terminal with the same environment,
`DJANGO_SETTINGS_MODULE=trailden_web.settings_dev .venv/bin/trailden-web procrastinate worker`, and watch
http://127.0.0.1:8102/status.

## Workouts: storing and load (step 6)

Workouts are stored in the database with their load. Code: `src/trailden_web/training/` (its own Django app).
No pages or API endpoints yet (step 7): everything below is called from code, the jobs and three commands.
Each point says whether the plan named it ("named in the plan") or we picked it ("our choice").

### The tables

Every table has `athlete`, and every query names one athlete (`Model.objects.of(athlete)`; a test reads the
code to check) (named in the plan).

| Table | What it holds |
|---|---|
| `SourceConnection` | where files come from: `made_up`, `file_upload`, `strava_archive`, `garmin_export`, `garmin_api` (named in the plan). One per kind per athlete (our choice) |
| `ImportBatch` | one import: its connection, status (`storing`, `processing`, `done`), start and finish time, and a report (named in the plan). The report holds counts and fixed codes only: `received`, `new`, `duplicate`, `processed`, `failed`, `waiting`, and `errors` (code -> count) (our choice of keys) |
| `RawFile` | one file as it came: sha256 (one per athlete), size, format, gzipped, the stored path (relative to `TRAILDEN_DATA_DIR`), the source's own id, the FIT file_id (type, maker, product, serial number, time created), status (`waiting`, `processed`, `failed`) and error code, and the engine version that gave the outcome (named in the plan, apart from the version: our choice). **`fit_resting_hr`** (batch 5): the resting heart rate the watch wrote into the file, and `watch_values_read`: whether the file was looked at for it (see "Thresholds"). **`read_start`, `read_elapsed_s`, `read_family`, `read_distance_m`** (importer part 4a): what the engine read of this file itself, kept because a file that is not its workout's primary has its own reading nowhere else (see "The merge") |
| `FileOrigin` | which sources hold a stored file's content: one row per file and connection (importer part 4a, our choice of table). A file is stored once, by whichever import brought it first, so its batch and source id are that import's; this says which exports hold it, whatever the order. **The source of a file, for the merge, is read here** (see "The merge") |
| `Activity` | the canonical record (named in the plan): start (UTC), the offset from UTC the watch recorded (`utc_offset_min`, often none: see "Which day a workout belongs to"), sport, sub sport, family, indoor, the engine's summary, the path of its streams, `engine_version`. **`has_file`** (importer part 2): false for a workout without a file, entered by hand: no streams (`streams_path` empty), no samples, no positions, its times as its list gave them (either may be missing, never both). See "Workouts without a file" |
| `ActivitySource` | a raw file of the activity (named in the plan), one row per file: the same recording from two sources is one workout with two files (importer part 4a). **`primary`**: the one file the workout's values and streams come from, exactly one per workout that has files (the database says so: a partial unique index for "at most one", a constraint trigger checked at the commit for "at least one"); `fields`: the parts it gave (`start_time`, `sport`, `indoor`, `summary`, `streams` for the primary, none for another file; the part names are our choice); **`tier`**: why the file is in this workout (`alone`, `same_file_id`). A raw file gives at most one activity |
| `ActivityEdit` | Ákos' own values, kept apart so a recompute never overwrites them (named in the plan): a name, a sport override, the RPE of a strength session. The sport override names an engine family (`run`, `ride`, `strength` ...), because the load is worked out per family (our choice) |
| `SourceRecord` | a source's own entry for a workout (our choice of table: Ákos' decision of 8 Dec keeps a source's name apart from his own): for now a row of Strava's `activities.csv`. The connection, the source's id (the Strava activity id), the stored file with that entry's content, or **the workout it made when it has no file** (`activity`, part 2; never both), **the source's name**, after the edit form's name rule, and the source's rating of the session (`perceived_exertion`, kept for a workout without a file only). One per source id per connection; one per workout without a file. See "The Strava importer" and "Workouts without a file" **One entry per workout and connection** (importer part 4a; it was one per workout): two sources' entries may share a simple workout, never two of one source. `tier` (`alone`, `entered_pair`) and `entered`: what this entry's own list said (kept also when the workout shows the other source's values) |
| `ActivityCurves` | the activity's mean-maximal curves, `curves_of(...).to_dict()` as jsonb, with `engine_version` |
| `ActivityLoad` | the engine's load result, `to_dict()` as jsonb, plus as columns: picked method, points, confidence, family, the `valid_from` of the threshold set used, `engine_version`. One per activity |
| `ThresholdEntry` | the engine's `ThresholdEntry`, field for field: key, value, valid_from, basis (`manual` or `accepted_suggestion`), confidence, the Monday the suggestion was made, back-dated. A round trip gives back equal engine objects |
| `Dismissal` | the engine's `Dismissal`: key, value, the instant |
| `LoadRecomputeMark` | one per athlete: the earliest start whose load must be worked out again after a threshold change (our choice: see "Thresholds") |
| `FitnessRecomputeMark` | one per athlete: the earliest local day whose fitness rows must be worked out again, or none for all of them (our choice: see "Fitness, fatigue and form") |
| `AthleteProfile` | the athlete's own settings: for now only the home time zone (see "Which day a workout belongs to"). At most one row; no row means the defaults (our choice) |
| `MetricSnapshot` | long and narrow (named in the plan): date, scope, key, value, low, high, model_version, explanation. The engine's fitness, fatigue and form rows, one per day, scope (`all` or `sport:<family>`) and key (`load`, `fitness`, `fatigue`, `form`), kept up to date by a job (see "Fitness, fatigue and form"). A `date` is the local day `days.day_of` gives |
| `BestEffort` | the plan's table, as one row per activity (our choice): its best efforts and own totals, `efforts_of(...).to_dict()` as jsonb, `engine_version`, `settings_version`, and as columns the values streaks and totals read (family, start, offset, distance, moving time, climbing). A workout without a file has one too, with its totals only (no effort): the streaks and totals read it, **the records never do**. See "Best efforts, records, streaks and totals" |
| `ActivityRoute` | the route line of each workout (our name: after the engine's `route_of` result, as `ActivityCurves` and `ActivityLoad`; the plan names no table): one row per activity, also when it has no route. The two lines in two jsonb columns (`detail` for the workout's map, `overview` for the heatmap), and as columns the box (`south`, `west`, `north`, `east`), `indoor`, the family, the grid's length, the counts, `engine_version`, `settings_version`. **It holds positions.** See "Route lines and charts" |
| `Achievement` | named in the plan: one row per athlete and record key (the engine's `RecordEntry`, column for column: family, effort, period, activity, start, day, value, score, ranks, versions), with when the key was first found, whether it was announced as new, and when it was retired. Kept up to date by a job |
| `RecordsRecomputeMark` | one per athlete: its records must be worked out again (our choice, as `FitnessRecomputeMark`) |
| `HomeCard` | a card he has on Home: one row per athlete and key (`codes.HOME_CARD_KEYS`, held by a check constraint: a new key needs a migration), in the order of their ids. Goes with the athlete in the database itself, so the release before migration 0020 can still delete him |
| `HomeSnooze` | when he last said something about a card (shown, hidden, "Not now"): one row per athlete and key. The same |
| `MachineNight` | one night with his ResMed machine, one row per athlete and day: use, events, the machine's own numbers. On the page "Sleep". See "Nights with the ResMed machine" |

The database checks what it can (our choice): one raw file per sha256 per athlete; one load and one curves
row per activity; a failed raw file has a known code, and only a failed one has a code; a sha256 is 64
lower-case hex digits; stored paths are relative and never contain `..`; known families, methods, statuses
and threshold keys; a threshold value is positive and finite; a typed-in entry has no suggestion and high
confidence, an accepted one has its suggestion's date and is not low; an RPE is over 0 and at most 10; an
offset is none, or from UTC-12:00 to UTC+14:00 in 15-minute steps; a home time zone has the shape of a zone
name; a route's box is four finite numbers or none, south not above north and both within ±90, west not above
east (no range on west and east: past the date line they go beyond ±180), and a route has both lines and a box
or none of them. A workout from a file has both its times and a streams path; one without a file has neither
streams nor samples nor positions, and at least one time. A source's entry has a file or a workout without one,
never both, and a rating (over 0, at most 10) only without a file.
**A child row's athlete is always its parent's**: besides Django's foreign key, each child table has a second
one on (parent id, athlete id) (migration 0002). So a raw file can't sit in another athlete's batch, a
source can't join one athlete's activity to another's file, a load row can't belong to another athlete's
activity.

Times: the start is stored in UTC, with the offset the watch recorded next to it. No local date is stored on
the activity (see the next section); derived rows that carry a day (`MetricSnapshot.date`,
`Achievement.day`) are worked out again when a home-zone change moves one.

Not in this step: `Lap` (the engine outputs no laps yet), `Gear`, `StrengthSet`, `BodyMeasurement`,
`Dashboard`, `Widget`. The file's own totals (`DeviceTotals`) are not stored yet.

### Which day a workout belongs to

Ákos' rule (6 Dec): **a workout belongs to the local day of its start, in the time zone the watch recorded.**
A run at 23:30 in New York counts on that day, not on the next day in Budapest. **A file that recorded no time
zone uses the home time zone**, at that instant: so a GPX file follows summer and winter time.

- **What is stored:** only the offset the device recorded, on the activity (`utc_offset_min`, in minutes, east
  positive: UTC-5 is `-300`). It comes from the FIT file's `activity` message (`engine/README.md`, "Which day
  a workout belongs to"). GPX and TCX never carry one, and many FIT files don't (an indoor app, an older
  device): then it is empty, which is normal, not an error. **No local date is stored on the activity** (Ákos'
  decision): for a file without an offset it would go stale when the home zone changes. Derived rows that carry
  a day (the fitness rows, the records' `Achievement.day`) are marked for a recompute when a home-zone change
  moves one (`days.set_home_zone`).
- **The bounds** (our choice): an offset outside UTC-12:00 to UTC+14:00, or not a whole multiple of 15
  minutes, counts as none (the home zone decides). The database refuses one too.
- **The home time zone:** a named zone from the IANA database, such as `Europe/Budapest`, per athlete, in
  `AthleteProfile`. **The default is `Europe/Budapest`** (no row needed). It is checked whenever it is saved:
  it must be one of the zones Python knows and must load (`localtime` and `Factory` are refused: they are not
  places). There is no page or command for it yet (step 7): for now it is changed in a Django shell with
  `trailden_web.training.days.set_home_zone(athlete, "America/New_York")`, which returns the zone or refuses a
  name that is not a zone (`ZoneRefused`, nothing stored). **Open for Ákos:** on the NAS, `ops/manage.sh shell
  -c "..."` would put the zone's name on a command line that systemd may keep in its journal, so how to change
  it there (that, a small command, or wait for the page) is his call. Not tried here: `ops/manage.sh` needs
  `systemd-run`.

  Changing it rewrites nothing: the day of a file without an offset simply follows the new zone the next time
  it is asked for. Only the stored fitness rows of the days that move are worked out again, by a job (see
  "Fitness, fatigue and form").
- **The one function:** `trailden_web.training.days.days_of(athlete, activities)` gives each activity's day,
  with the home zone looked up once; `day_of(activity, home)` does one. `local_starts_of` and
  `local_start_of` give the start on the athlete's clock that the day comes from (step 7.0: the pages show
  both). Both call the engine's
  `trailden_engine.days.local_day(start, offset, zone)`, where the rule lives, so engine code (step 5b's
  suggestions on local weeks) can use the same rule. Steps 5b (`MetricSnapshot.date`), 5c and 7 call these;
  nothing else decides a day.
- **Recomputes:** a version recompute reads the raw file again and fills the offset; a threshold recompute
  keeps the stored one. An activity stored before this change gets its offset from `recompute --all`, or from
  the next version recompute.
- **Time zone data:** Python's `zoneinfo` reads the system's zone files or, without them, the `tzdata`
  package. On the NAS that package comes in only through `procrastinate` -> `python-dateutil` (`uv.lock`); a
  test loads a zone with the system's files switched off, so losing it shows in the tests, not on the NAS.
- **Privacy:** the offset and the home zone say where Ákos was. Neither goes into a log line, an error text, a
  job's arguments or a batch report (the leak test plants both).
- **A known limit:** a GPX or TCX file recorded on a trip has no offset, so its day comes from the home zone
  (the made-up athlete has one such run).

### Where files go

```
<TRAILDEN_DATA_DIR>/workouts/<athlete id>/<first two hex of sha256>/<sha256>.<fit|gpx|tcx|unknown>[.gz]
<TRAILDEN_DATA_DIR>/workouts/<athlete id>/<first two hex of sha256>/<sha256>.streams.npz
```

- Content-addressed (named in the plan): the name is the sha256 of the file's content after gzip (the
  engine's), so `x.fit` and `x.fit.gz` are the same file. The raw file is kept exactly as it came.
- Streams: one compressed numpy file per activity, next to its raw file (named in the plan; numpy `.npz`
  instead of Parquet is Ákos' decision of 6 Dec: no new package). Streams are always rebuilt from the kept raw
  file, so switching to Parquet later is a recompute. The file holds `start_epoch`, `active`, one float64
  array per channel, a format number and the engine version, and is read with `allow_pickle=False`.
- **A pool swim's lengths are in it too** (the swim records fix; `engine/README.md`, "Pool swims: the
  lengths"): `pool_m`, `pool_unit` and `pool_lengths` (a row per length: active or idle, its start, its
  elapsed and its timer time), all three or none. Its best efforts are whole lengths, and every derived row is
  worked out from the stored row and this file alone (an edit of the sport or the RPE, a recompute), so the
  lengths have to be here: an RPE edit must give the same efforts as the first reading (tested). A workout
  without lengths is laid out exactly as before. **A release before this one does not read a file that has
  them** (`streams_unreadable`). They are only written when the new engine reads a file, which the update's
  recompute does; that job is queued by the setup's `recompute` step, after `health`. So a rollback meets such
  a file only when the update fails or is cut off **after** that step (the tunnel steps hanging until the
  setup's time is up, or the last step failing) while the worker has already read some swims again. The
  database is then put back from the dump (a migration was added), the old release finds those swims' streams
  unreadable (no chart, an edit refused with `streams_unreadable`), and its plain recompute does not see
  them: **`ops/manage.sh recompute --all` on the old release writes them again**, and so does the next update
  that goes through. (A database column would be restored with the dump and has no such window. Ákos chose
  the streams file on 14 Dec: day to day there is no difference.)
- Written to a temporary name in the same folder, flushed and renamed; files 0600, folders 0700; never read or
  written through a link (our choice).
- The data folder itself is never created by the app: if it is missing (a dataset not mounted), storing stops
  with `data_dir_missing` (our choice).
- The production data folder is `/srv/training/data` (as before). The development settings use `data/dev` in
  the checkout (git ignores `/data/`), and the tests a temporary folder each (the test settings point at a
  folder that doesn't exist).

### Storing a file

One function, `store.store_file(athlete, data, batch, source_id=...)`, for the made-up athlete now and the
upload and the importers later (a batch comes from `batches.open_batch(athlete, kind)`; `close_batch` says no
more files come):

1. The engine's loader looks at the bytes (size limits, gzip, format, sha256). Nothing is parsed yet.
2. The same sha256 for this athlete already: a **duplicate**. No new row, no new file, no job; the batch counts
   it (our choice: a duplicate is the same content, whatever its name or gzip). One case more: when its stored file
   is gone from the disk, or was found changed, these bytes take its place, and a file marked failed for that is read
   again. So importing an export again puts back what a restored disk lacks.
3. Else the file is written, the `RawFile` row made and the processing job saved, **in one transaction**
   (named in the plan). The transaction is the function's own (Django's `durable`): one file, one transaction.
4. Bytes the loader refuses (empty, over 64 MiB, a broken gzip, not FIT, GPX or TCX) get a `RawFile` marked
   `failed` with the engine's code and no job. They are kept, so a later engine can try them, except an empty
   file and one over the size limit (our choice).

**Which source holds the file** (importer part 4a): the same transaction writes a `FileOrigin` row for the
batch's connection, for a new file and for a duplicate, so the processing job never runs before its file's
source is known. A duplicate whose source is new saves a `trailden.settle_raw_file` job (see "The merge").

**A rollback leaves no file:** when the transaction rolls back, the function deletes the file it wrote
before letting go of the file's lock (a PostgreSQL advisory lock per file), so nobody else can have written the
same name in between. A process killed between the write and the commit can still leave one: `trailden-web
sweep_files` deletes files no row refers to, if older than an hour (`--minutes`) (our choice). It asks for each
file's row again once it holds the file's lock, so a file that is being stored at that moment stays, whatever
`--minutes` says.

### The jobs

Procrastinate, as before. The training app registers its tasks itself when Django starts (its
`AppConfig.ready()`), because `PROCRASTINATE_IMPORT_PATHS` names only `trailden_web.jobs` and a test keeps it
so. A job's arguments are integer ids only: Procrastinate logs them.

| Task | Does |
|---|---|
| `trailden.process_raw_file(athlete_id, raw_file_id)` | reads the kept file with the engine, then in one transaction: the file's own facts, its place (its twin's workout or one of its own: "The merge"), and, when it is the workout's primary, the activity and its source, its curves, best efforts, route line and load, and last the streams file. A file the engine refuses: `RawFile` `failed` with the `EngineError` code, no activity. Idempotent: a file processed by this engine version is left alone |
| `trailden.reread_raw_file(athlete_id, raw_file_id)` | the merge's rule says this file is to be read again: it left a workout it was joined to and makes its own, or it is its workout's primary now. Nothing to do when neither holds any more. At most one waits per file |
| `trailden.settle_raw_file(athlete_id, raw_file_id)` | a stored file got one more source (a duplicate through `store_file`, or an importer's `add_origins`: saved in the transaction that writes the origin): the merge's rule is asked again for its group. No file is read. At most one waits per file |
| `trailden.recompute_load(athlete_id)` | after a threshold change: the load from the athlete's mark on |
| `trailden.recompute_fitness(athlete_id)` | after a load or a workout's day changed: the fitness rows from the athlete's mark on. At most one waits per athlete, and it runs after the other jobs (see "Fitness, fatigue and form") |
| `trailden.recompute_records(athlete_id)` | after a best-efforts row was written or removed, a day moved, or a setting or the engine version changed: the athlete's records, from every stored best-efforts row. At most one waits per athlete, and it runs after the other jobs (see "Best efforts, records, streaks and totals") |
| `trailden.progress_look()` | every hour: are the answers of the page "Progress" of this Monday and of these workouts? And are old files left to read? Then it saves the next job (see "Progress") |
| `trailden.read_old_files(athlete_id)` | the two one-time reads of the files of older releases: a minute, then it saves itself again and what waits comes first. At most one waits per athlete, and every other job goes before it (see "Progress") |
| `trailden.fill_squares(athlete_id)` | the explored squares of stored lines that have none yet (or damaged ones, or another grid's): from the lines, for about a minute, then it saves itself again when it got somewhere and some are left. No file is read. Saved by the update's recompute and by `progress_look`; at most one waits per athlete, and it goes before the old files' reads only |
| `trailden.recompute(athlete_id, everything)` | rows of another engine version (or all) |

Only the file itself can be refused: the engine's verdict, our stored copy gone or changed
(`raw_file_missing`, `raw_file_changed`), or a start before 1970 or after 2099 (`invalid_input`; `codes.FIRST_YEAR`: the
fitness rows go from his first day to his last, and one workout in the year 9999 took more memory than the worker has). A failure no one expected (a full disk, no permission, the data
folder not there) is not the file's fault: it is logged with the error's class name only, the raw file is
marked `internal_error` (a recompute tries it again), and the job fails with a fixed text, so the status page
counts it. Errors are stored as fixed codes, never as an exception's text (named in the plan).

The load uses the engine's default settings and the `cascade` policy: which method counts for a sport is still
open, and there is no profile yet to say so (our choice for now). Curves and load are always worked out from
the stored activity and its streams, so the first result and every recompute come from the same inputs.

### Thresholds

`thresholds.py`: `history_of`, `type_in(athlete, valid_from, {key: value})`, `accept(athlete, *suggestions)`
(the engine's `accept`), `dismiss(athlete, key, value, at)`, and `open_suggestions(athlete, as_of)` /
`import_steps(athlete)` (the engine's `suggest` / `suggest_history` over the stored curves). A change is checked
by the engine first (a refused one writes nothing), then stored, and **the load of every activity that starts
on or after the earliest changed `valid_from` is worked out again by a job**, saved in the same transaction
(named in the plan): every sport, as swim and "other" heart rates are copies of run and ride ones. Past load
keeps the thresholds valid at its start.

Our choices: each change holds the athlete's lock (a PostgreSQL advisory lock) while it reads, checks and
writes, so two changes at once can't store a history the engine would refuse; the processing of a new file and
every recompute take the same lock before reading the thresholds, so the last one to write always used the
newest history. The instant to recompute from is kept in `LoadRecomputeMark`, not in the job's arguments,
because job arguments are logged and that instant can be a workout's start. A change before every activity
saves no job. **The recompute goes in parts** of 50 workouts, each its own transaction that also moves the mark on
(`recompute.LOAD_BATCH`): so another change made meanwhile waits half a second for the lock and not for the whole run
(13 s for 1,696 workouts), its earlier instant is kept in the mark, and a run that is stopped goes on where it was: the
lost job is taken up again ("Background worker"), every update finishes a mark it finds (`recompute_stale`), and so
does the next change, also one that touches no workout itself. An
activity whose streams file can't be read (say, after a restore of the database alone), or whose load the engine refuses, loses
its outdated load row, and a version recompute job is saved **with that part** that reads its raw file again, streams
and all.

**The resting heart rate** (batch 5; `watch_values.py`). Garmin watches write one into every FIT file. It is a fact of
the file, so it is stored with the file (`RawFile.fit_resting_hr`), next to the serial number that says which watch;
an upload, an import and the Garmin sync all go through `processing`, so all give it. Our choices:

- **Files stored before v0.5.0 are read once more, for this value alone** (`read_missing`, in the job every version
  recompute saves, so every update: "Progress", "The one read of the old files", which says what a bad file or disk does). It writes the two columns of the file's row and nothing else: no load, curve,
  record or day is worked out again, and no engine version is bumped, so **every page stays right while it runs**. A file that
  is gone or refused counts as looked at, without a value. Cost: 87 ms a file on the dev box (111 files of 1.2 hours each in 9.6 s), so about a minute and a half for 900 workouts and their second copies (some 1,100 files), in the worker, one file at a time
- **Until every file is read there is no suggestion for this value** (half of the files could name another one).
  `resting_hr_files` says `reading` (a recompute or the read waits or runs; the page asks again every half minute) or
  `unread` (nothing reads them now: the look of the hour goes on with them), and the page says so.
- **Whose load changes is said before he accepts it** (`Offer.reworks`): the workouts whose load is worked out from heart
  rate now, from the day the value would count until his next value. No other load changes.
- It is health data: never in a log line, an error or a report (`test_training_watch_values.py`, and the engine's `test_privacy.py`).
- Migration 0017 adds the two columns. The database's own default for `watch_values_read` is false, so the release
  before it can still store files on this database; they are read at the next update.

**What the page does** (`set_values`, `remove_entry`, `offers`, `accept_offers`, `dismiss_offer`), and our choices in it:

- A day is the athlete's: a value counts from midnight of it in the home zone. **"All my past workouts"** is one fixed
  instant, `FROM_THE_START` (1 January 1900): it also covers an older file imported later. It takes the place of the
  key's values that count from the first workout on, and of an accepted first value (that one counts from the first
  workout with a file, which can be later); it gives way to later ones.
- A typed value takes the place of any value of the same key that starts on that day.
- `LIMITS` holds the sane range of each key (a slip such as 2550 W is refused), and a heart rate is whole beats; the engine's own rules come after it.
- A max heart rate can't be removed while a threshold heart rate of the same sport counts with it.
- A value is removed only as he saw it: another one in that row now (typed in another tab) is refused.
- "Not now" on an open suggestion counts from now, for the engine's 90 days; on a step of the past, from that step's own
  Monday, so a step it hid may show up. Neither stores a value.

### Recompute

`trailden-web recompute` (and the job `trailden.recompute`): an activity whose row, curves or load were made
by another engine version is read again from its raw file (streams, activity, derived rows); a raw file that
failed under another version, or with `internal_error`, is tried again; one still waiting is processed.
`--all` does every activity, `--athlete-id` one athlete, `--defer` saves a job per athlete instead. It prints
counts only. Idempotent: run twice, the second run finds nothing to do. When the engine can't read again the
file of an activity that exists (it changed on disk, or a new engine refuses it), the activity stays as it
was and the run counts it as failed (our choice). **When the workout has another file that reads** (the same
recording from two sources, importer part 4a), the refused file is marked `failed` and is no longer the
workout's: the best-ranked file that reads becomes the primary and the workout is written from it (see "The
merge"). One file's failure stops no other (counted as
`internal_error`, logged by its class name). Every setup and update saves one such job per athlete
(`ops/manage.sh recompute --defer`, the optional step `recompute`): a release with a new engine version gets
its numbers worked out again, any other release finds nothing to do. It also looks at the fitness rows: rows
made by other settings or another engine version, or loads without rows, are marked for the fitness job. And
at the records (step 5c): an activity without a best-efforts row, or with one of another engine version or
other effort settings, is read again (so the first update with step 5c fills in the rows of the workouts stored
before it), and entries of other record settings or another engine version are marked for the records job.
And at the route lines: an activity without a route row, or with one of another engine version, other route
settings, or made for another sport than its rows are worked out for (an override it wasn't made for), is
read again, so the first update with that step fills in the routes of the workouts stored before it (see
"Route lines and charts"). **A workout without a file** (importer part 2) has no raw file to read again: when its
load or stage-A row is missing or of another engine version, or its own row is, both are worked out again from
its stored values and its engine version is brought up (`recompute.stale_entered`); a threshold recompute works
its load out again too (no threshold counts there, so it comes out the same).

**Engine 0.1.2 (the swim records fix, part 1)** changes results (a pool swim is worked out from its lengths),
so its release works every workout out again by this same path: every activity's row is of another engine
version, so `stale_raw_files` names every file, the update's `recompute --defer` reads them all again, and the
fitness rows and the records follow by their own jobs. Tested on made-up exports that share workouts
(`test_training_pool_lengths.py`): one plain recompute and its jobs end with no job left, the merge's check all
0, the same workouts with the same files and primaries, the same sample counts and starts, and a second run
finds nothing to do. **What the merge reads of a pool file changes in one value only**: its distance
(`RawFile.read_distance_m`: none before, the lengths' now). No join reads a file's distance, and the primary
is picked by source, format and sample count first; the distance is the last tie break but one, between two
files of one source and format with the same sample count, start and elapsed time (and both get the lengths'
distance from the same engine). The fuzzy rule reads it too, but only to count (`fuzzy_files_of_two_sources`
and its neighbours: never a join), so those counted words can move.

**A version recompute that is cut off** (the worker killed halfway) can leave a workout whose rows are all of the
new engine (one of its files was read and wrote them) while its other file was not read. Halfway, such a pair can
have the wrong primary: of two tying files of one export, the one read first has the lengths' distance and its
twin none yet. So `stale_raw_files` also takes **every processed file whose own engine version is not this
engine's**, and a plain recompute finishes the job: the primary is the one before the update again, the edit on
the same row, the merge's check clean, no job left (the review of 14 Dec, S3; tested in
`test_training_pool_lengths.py`). In a run that ends this adds nothing: those files are listed through their
workouts already, and each file is read once (tested: the update's recompute reads every file exactly once).

**A TCX file stored as failed before the reader was tolerant** (part 2, `engine/README.md`) is read again by this
same path: a failed file of **another** engine version is tried again, so the release that ships the tolerant
reader (its `ENGINE_VERSION` is decided at release: the rule "bump it when a result changes" says it must change,
since files that were refused now read) gets them read by the update's `recompute --defer`. Under the **same**
version a failed file stays failed for the plain recompute (it would fail the same way); `recompute --all` reads
every failed file again whatever its version. Both are tested (`test_training_entered.py`).

### Fitness, fatigue and form (step 5b)

The engine works out fitness, fatigue and form from the loads (`engine/README.md`, "Fitness, fatigue and
form"); the web app keeps its daily rows in `MetricSnapshot`, always up to date, so the pages can read them.
Code: `training/fitness.py` (keeping the rows) and `training/fitness_read.py` (what the pages read).

**The rows.** For one athlete: one `LoadRecord` per activity that has a load row (its start, the offset its
watch recorded, the family and the picked points of the load row, so an edit's sport override counts, and the
activity's id as `ref`), the home zone from `days.home_zone_of`, then the engine's `daily_load`, `run_model`
and `rows_of`. Each `MetricRow` is one `MetricSnapshot` row, column for column; the explanation is stored as
the engine gives it. Scopes `all` and `sport:<family>`, keys `load`, `fitness`, `fatigue` and `form` (a
sport's form has no row on a day its fitness is too low: its `fitness` row says `"form":
"not_enough_fitness"`). The settings are the engine's defaults (`fitness.FITNESS_SETTINGS`): there is no
profile to change them yet.

**From the first workout's day to the last one's** (our choice). The stored rows end on the last workout's
local day; the rest days after it, up to today, are worked out when they are read (below). So the stored rows
depend on the loads, the home zone and the settings only, never on a clock, and no periodic task is needed.

**What marks the rows stale.** Every change that moves a load or a day marks the athlete's rows as stale from
a local day, in the same transaction as the change and under the athlete's lock (`fitness.mark_from`):

| Change | Marks from |
|---|---|
| a file processed (a new activity) | its local day |
| an activity read again by a version recompute | the earlier of its old and its new day (a new offset can move it) |
| a load worked out again: a threshold change (`recompute_load`), an edit (sport override, RPE) | the earliest local day of the loads written (after a threshold change this can be the day before `valid_from`'s date: a workout on a trip west) |
| a load row removed (its streams could not be read, or the engine refused its load) | its day |
| a home-zone change (`days.set_home_zone`) | the engine's `first_moved_day`; nothing when no day moves |
| rows of other settings or another engine version (another `model_version`), loads without rows, or `recompute --all` | everything |

The first five mark in the code that writes the load (`processing.derive`, `recompute.recompute_load_since`,
`days.set_home_zone`); the last is found by the version recompute (`fitness.mark_if_outdated`), which every
setup and update runs. The day goes into `FitnessRecomputeMark`, one row per athlete holding the earliest day
(or none: everything), never into a job's arguments: they are logged, and a day is a hint at Ákos' life.

**The job** `trailden.recompute_fitness(athlete_id)`, saved with the mark: in the change's transaction for an
edit, a home-zone change or a command; inside a worker job (processing, a recompute) Procrastinate saves it on
the worker's own connection, at once, before the mark is committed. Either way a mark is never left without a
job, and a job whose change was rolled back finds no mark and does nothing. It takes the athlete's lock,
reads and clears the mark, and works the rows out again from its day.

- It goes on from the stored rows of the day before (`state_from_rows` + `continue_model`) when that gives
  exactly the rows of a full run, and runs the whole history otherwise: the cases the engine README names (a
  workout on or before the first day, the first day's only workout gone, a sport's first load or its last,
  rows of other settings or another engine version, a stored day that is not whole). It checks a sport's last
  load itself: the engine refuses a new sport, but would go on with one that has no load any more.
- Every row from the start day on is deleted and written again (a day can lose its form row), and so is every
  row after the last workout's day. The rows before the start day are not touched.
- Rows are written a year at a time. Counts only are logged (`continued written=… removed=…`).

**One waiting job per athlete** (our choice, to coalesce an import). The job is saved with Procrastinate's
queueing lock `trailden.recompute_fitness:<athlete id>`. A change first looks for a waiting job and saves none
when there is one: the mark only moves to the earlier day. One saved by another transaction at the same moment
is refused by the queueing lock (in a savepoint, so the change's transaction goes on). Its priority
(-1) is under every other job's (0), so the worker first processes the files that wait. An import of a year
(286 files of the made-up athlete) saves 286 process jobs and **one** fitness job, which runs once, after all
of them: one full run (0.28 s for that year, 7224 rows). A job already running doesn't block a new one: the
next change saves another, which goes on from where the first one left the rows.

**A failure.** An unexpected failure of the job is logged by its class name only and fails the job (the status
page counts it). The rows stay as they were and so does the mark; the next change saves the job again, and so
does the version recompute of the next update (`mark_if_outdated` re-saves the job of a mark that is left).

**The rest days, up to today** (our choice). Fitness decays on rest days, and the pages need a value for every
day up to today. The rows after the last stored day are worked out when they are read: the stored series
continued from its last day with no load (`continue_model`), which gives exactly the rows a full run up to
today would store (the engine guarantees it, a test checks it). Why not rows written by a daily task: a day
starts at midnight in Ákos' home zone, not when a task runs, and a worker can be stopped; the reader would
need to work out the missing days anyway, so a task would be a second way to the same numbers. Reading writes
nothing, needs no worker, and costs little (a year of days, read and filled: 26 ms). "Today" is the local
today in the athlete's home zone.

**What the pages read** (`fitness_read`, plain functions; the pages are step 7):

- `series(athlete, first, last, scope="all", today=None)`: the days of one scope from `first` to `last` that
  have numbers (none before the first workout), stored days and rest days up to today. Each `FitnessDay` has
  its rows (`explain_en(row)` turns one into English), `value(key)`, `settled(key)` (the row's `"settled"`; a
  load always is), `form_reason` (`"not_enough_fitness"` when a sport's form has no value) and `stored`
  (False: a rest day worked out on read). The series also says `pending` (something that will change the rows
  waits for the worker: a fitness mark, a load recompute after a threshold change, or files of the athlete not
  processed yet) and `outdated` (the stored rows were made by other settings or another engine version: no
  rest day is worked out from them).
- `contributions_of(athlete, day, scope, key)`: what each workout adds to one day's `fitness` or `fatigue`
  (the engine's `contributions`), largest first, each with its activity's id, day, days ago, weight and share.
  None for a day before the first workout, or a sport with no load in the history. 6 ms for a day of the
  made-up year.
- `chart(athlete, first, last, scopes=None, today=None)` (step 7.0): the same numbers, lean, for drawing years:
  one shared list of `days`, and per scope (default: every scope stored) a value per day for `load`,
  `fitness`, `fatigue` and `form` (None: no number that day), `form_reason` per day, and `settled_from` per key
  (the first day of the chart from which every number of that key is settled; None: not settled on its last
  day). The stored values are read in one query, as bare columns plus the two flags read from the explanation
  in the database; the rest days up to today as `series` works them out. `series` stays the reader of the day
  a user clicks (the review measured it at 15 times the cost for ten years). A test holds the two equal, day by
  day, for every scope. Each sport line also carries its **usual level of form** (step 7c, below):
  `usual` and `usual_reason` per day (None for `all`), and the chart says `stored_scopes` (every scope of the
  athlete's last stored day: a page's choices).
- `explain_day(athlete, day, scope, today=None)` (step 7c): one day of one scope explained: its rows
  (`series` of that day), `contributions_of` its fitness and its fatigue (the loads read once for both), and
  its usual level with what it is made from (`UsualDay`: `value`, `reason`, `fitness`, `slow_fatigue`).

**A sport's usual level of form** (step 7c; Ákos, 7 Dec, from pictures: rule C, `slow`, for every sport). A
sport's form counts the other sports in part (fitness at 0.25, fatigue at 0.6), so in steady training in
several sports it sits below zero for good; it is shown next to the level it usually has: the form the sport
would have if its fatigue were counted as slowly as its fitness (`trailden_engine.fitness.usual`, the engine's
README). The classic number (`all`) gets none: every sport counts in full on both sides, so its usual level
is always 0 (the page draws the zero line). Our choices:

- **Worked out in the reader** (`fitness_read.chart`), not in a page and not stored: from the rows the chart
  reads anyway, through the engine's own `slow_fatigue` (no second formula in `web/`). A day's level needs the
  fitness its form is made from (the day before's, by default) of the scope, of `all` and of
  `sport:strength` (0 in a history without strength): the chart's one query also reads those two scopes and
  **the day before its range** (a rest day worked out when it is one), and shows neither. Rest days have a
  level as stored days do. Whether a day's form is settled comes from the classic number's form row of the
  day (every day has one, and "settled" depends on the day only), so a day with no form still says
  `not_settled` before `not_enough_fitness`, the engine's order.
- **Exactly the engine's.** A test (`test_training_fitness_usual.py`) holds the chart's levels to the engine's
  `usual_slow` over the rows `series` reads, `==`, every code too, for every sport scope of a season with
  stored and rest days, strength and a sport under the floor, with charts starting on the history's first
  day, a settled stored day, the first rest day and a later rest day (negative controls: the same day's
  fitness instead of the day before's fails 9 tests, 8 of the reader's and 1 of the API's; not reading the day
  before fails 5). And a season without strength (the reader's `has_strength` False path, review of 7c, C4),
  from the history's first day and a settled one: the same floats and codes; no case where the two disagree
  was found.
- **No value: a fixed code, never a guess** (`USUAL_REASONS`): the engine's `not_settled` and
  `not_enough_fitness`, and the reader's `outdated` (rows of other settings or another engine version:
  today's weights on them would be a guess; the next update works them out again), `no_rows` (a number it is
  made from isn't there: never in a whole history; also a sport the athlete has no rows of) and `refused`
  (the engine refused the numbers: logged with its code, and the chart still answers, without the level).
- Nothing here is a target, a band or a zone: no code or name says one (a test reads them).
- One query more for the chart as a whole: none; the last stored day and its scopes are now one query.

**Privacy:** no day, offset, zone or number goes into a log line, a job's arguments or an error text; the leak
test plants them (a second home zone that moves days, the mark's day, the stored numbers, a failing job with a
day and a number in its error).

**What only real data will show:** how long a real import's single fitness job takes (a year of made-up
workouts: 0.28 s; the engine measured ten years at 0.33 s before writing), and how many rows ten years make
(about 24 a day). Whether a stopped worker during a long import leaves the rows `pending` for long. And
everything the engine README lists (whether the numbers land near other tools', the guessed weights).

### Best efforts, records, streaks and totals (step 5c)

The engine works out an activity's best efforts (stage A) and, from those alone, the records, streaks and
totals (stage B: `engine/README.md`, "Best efforts, records, streaks and totals"). The web app keeps what the
pages of plan item 1.8 need, always up to date. Code: `training/records.py` (keeping them) and
`training/records_read.py` (what the pages read).

**Stage A, stored per activity** (`BestEffort`). Where the curves are written (`processing.derive`), the
engine's `efforts_of` runs on the same prepared activity and the same curves (after the sport override), and
its result is stored as jsonb, with the engine version and the effort settings' version. One row per activity,
not one per effort (our choice): stage A makes an activity's efforts together and stage B reads them together,
so rows per effort would only be split up and put together again. Next to the jsonb, copies of the values
streaks and totals read (family, start, the watch's offset, distance, moving time, climbing), so a page never
parses ten years of jsonb. A threshold recompute (`derive(..., curves=False)`) leaves the row alone: the
efforts don't depend on thresholds. A missing row, or one of another engine version or other effort
settings, is stale: the version recompute reads that activity again, so **the first update with this step
fills in the rows of the workouts stored before it** (`recompute --defer`). If the engine refuses the efforts
of one activity (it never should), the activity keeps its curves and load, gets no row, and is tried again by
every version recompute (our choice: a bug in the records must not lose a workout); a log line names the
activity's id and the code.

**Stage B, the records** (`Achievement`). The engine's `records_of` over every stored best-efforts row, one
row per record key. Our choices:

- **A full pass every time.** A pass reads every stored row, works out every entry, and writes only what
  changed: a new key is inserted, a key whose values moved is updated, a key no longer made is **retired**
  (`retired_at`), never deleted, and one that is made again comes back in place. Ten years of a workout a day:
  0.35 s for a pass with nothing to change, 0.54 s for the first (every key new). A pass with nothing changed
  writes nothing (a test compares every column before and after).
- **What happens to a key that is no longer made** (an older import pushed the activity below third place at
  the time, its sport changed, it was deleted, a home-zone change moved it to another year): it is retired and
  kept, with the time it was first found. The pages read only keys that are not retired. A deleted activity's
  entries keep their key, value and day with no activity (`activity` set to NULL), so a re-import of the same
  file finds the same keys and does not announce them again.
- **"New" is decided once, when a key is first found** (`announced`): a key is new when it is found within 7
  days of its activity's start (`records.FRESH_WITHIN`, a guess). A file synced the day after the workout
  announces its records. **A year of old history imported at once announces none** (its keys are found
  months after the workouts), and neither does a key that appears because an older import, a deletion, a
  sport override, a home-zone change or a new setting moved an old activity up. A retired key that comes back
  keeps its first-found time and is never announced a second time. Known gap: a workout uploaded more than a
  week after it was done is never "new".
- **Mixed versions** (while a version recompute works through the files): every stored row is used, whatever
  its version. Keys don't depend on a version, so an entry stays under its key and only its values move; a row
  the new engine can't make again (its file can no longer be read) keeps counting with its old numbers instead
  of the records waiting for it forever. The worker runs one job at a time and the records job after the
  others (its priority), so after an update the records are normally worked out once, when every file was read
  again. Either way an entry that drops out halfway and comes back keeps its first-found time: it never comes
  back as "new" (a test runs a pass halfway through a version recompute).

**What marks the records stale.** The mark is `RecordsRecomputeMark` (one row per athlete, holding nothing:
the job always does the whole history), set in the change's transaction, under the athlete's lock
(`records.mark_stale`), with the job saved for it as the fitness job's is (one waiting job per athlete,
Procrastinate's queueing lock `trailden.recompute_records:<athlete id>`, priority -1):

| Change | Where |
|---|---|
| a best-efforts row written: a file processed, a version recompute, an edit (the sport override) | `processing.derive` (not with `curves=False`) |
| a best-efforts row removed, on its own or with its activity (a deletion) | a `post_delete` receiver on `BestEffort` (`TrainingConfig.ready`; Django sends it for a cascade too, in the deletion's transaction). There is no delete path yet; one added later is covered, and should take the athlete's lock first, as every other writer does |
| a home-zone change that moves the local day of a stored row (an entry stores its day, and a day can cross New Year) | `days.set_home_zone` (`records.mark_if_days_move`); nothing when no day moves |
| entries of other record settings or another engine version, best-efforts rows without entries (or entries without rows), `recompute --all` | `records.mark_if_outdated`, run by the version recompute (every update) |
| his "Leave out" coming in or going out (swim records fix, part 2) | `processing.set_records_choice`; "It's fine" marks nothing |
| "Not training" switched on or off, on a workout from a file | `processing.set_not_training` |

An import of a year saves one records job, which runs once after the files. **Totals are not stored**, so a
load row written alone (a threshold recompute, an RPE edit) marks nothing here.

**The job** `trailden.recompute_records(athlete_id)`: takes the athlete's lock, reads and deletes the mark,
runs the pass, in one transaction. It logs counts only (`entries=… found=… changed=… retired=…
announced=…`). An unexpected failure is logged by its class name only and fails the job; the mark stays, and
the next change or the next update saves the job again (`mark_if_outdated` re-saves the job of a mark that is
left).

**Streaks, totals and milestones are worked out on read** (our choice), by the engine's `streaks_of`, `totals_of` and
`milestones_of` over the stored best-efforts rows, from their columns, never their jsonb:

- Streaks depend on "now" (the athlete's local today in the home zone): stored streaks would need a job at
  every midnight, and a reader would still have to check the day.
- A milestone's day moves when an older workout comes in, is edited or is taken out: nothing to keep up to date.
- Totals carry the load points (`picked_points`), which change without any stage-A write. Read here, they are
  always the stored load's, with nothing to keep up to date and no trigger on load rows. An activity without a
  load row adds no points and is counted in `without_points`.
- Measured on ten years of a workout a day (3650 activities, a scratch run on the dev box): streaks
  38 ms; totals of the last 12 weeks 9 ms, of a year by month 14 ms, of ten years by year for one sport 25
  ms, of every week of ten years for all sports 71 ms (the worst read: 17 ms query, 11 ms building the
  engine's items, 31 ms in `totals_of`); each read includes the 5 ms freshness query. If the pages show the
  ten-year weekly chart often, store the totals then: the records job is the place, with load rows as a
  trigger.

**What the pages read** (`records_read`, plain functions; the pages are step 7). Each result carries
`freshness` (`pending`: the records job, a load recompute or files of the athlete still wait; `outdated`:
best efforts of another engine version or other settings, an activity without them, or entries of other
record settings; the next update works them out again):

- `family_records(athlete, family, year=None)`: a family's records, all-time or in one year (of the local
  day): for every effort, today's best three (entries whose rank now is 3 or better), best first; the efforts
  in a page's order (distances shortest first, then durations, then longest distance, longest moving time, most
  climbing). Each entry is the engine's `RecordEntry` with its first-found time and its "new" flag.
- `activity_entries(athlete, activity_id)`: an activity's entries, its badges ("2nd best 5 km at the time":
  `rank_at_time`; `rank_now` too), all-time first.
- `new_entries(athlete, since=None)`: the entries announced as new, found since `since` (default: the last
  7 days), newest first, at most 50.
- `streaks(athlete, now=None)`: the engine's `Streaks` for the athlete's local today: current and longest
  streaks of days and of weeks, whether today and this week count already.
- `totals(athlete, period, first, last, scope="all")`: the engine's `PeriodTotal` of every week, month or
  year from the one holding `first` to the one holding `last`, for `all` or `sport:<family>`. Periods without
  an activity have no total (a page shows them as zero).
- `milestones(athlete, now=None)`: the engine's `Milestones`: the round numbers reached, the Eddington numbers, each
  sport's best month and year.
  All sports together also get the explored squares' ladder (`explored_read.ladder`) once its first step is reached.
- `milestones_since(athlete, since)`: the steps reached on the local day `since` or later (`ReachedStep`: scope, measure,
  step, name), **most telling first** (our choice): one with a name, then the further up its ladder, then distance,
  climbing, workouts, time, explored squares, then the newest. For Home. Three queries, four once squares have a step.
- For the records page (step 7c): `records_by_family(athlete, year=None)` (every family's records in one
  query, each what `family_records` gives: a test holds them equal), `record_years(athlete)` (which families
  have entries, and of which years: one query), `is_new(record, now)` (the rule of `new_entries` for one entry:
  announced, and found within 7 days) and `last_periods(period, last, count)` (the first days of the last
  weeks, months or years up to a day: the server lists them, so a page does no day arithmetic).

**"Not training"** (a motorboat trip, a drive, a watch left running; tests in
`tests/training/test_training_not_training.py`, the merge's in `test_training_merge.py`, the sync's in
`test_training_garmin_sync.py`). He marks such a workout on its page. It stays in the list, the calendar, on its page and
among the heatmap's lines, and counts for no load, fitness, record, streak, total, explored square or threshold suggestion:

- **Stored** in his edit, `ActivityEdit.not_training` (migration 0018; the database's default is false, so the release
  before this one can still write an edit row). As with every edit: the form and his word on the records leave it, and
  the merge never deletes a row that carries it.
- **One rule**, `models.is_training("activity__")`, asked by whatever makes a number: `fitness.counted_loads` (so
  `load_rows`), `records.ranked_rows`, `records_read`'s streaks, totals, milestones and check, `thresholds.stored_curves` and
  `_span`, `thresholds_read`, `activities_read.first_day`, `explored_read`. Read through those, or ask the rule yourself.
- **A new reader can't forget it**: `test_every_reader_of_workouts_was_looked_at` lists every function that reads
  workouts, with what it does about the marked ones, and fails for one that isn't in the list. Another test compares
  every page's numbers with those of the same history without the workout.
- **The lists show them, marked** (`Workout.not_training`, with no load), and whoever adds a list up leaves them out:
  `calendar_read.week_totals` and Home. A week and a day of Home say how many they leave out (`not_training`).
- **The switch**, `processing.set_not_training`, is a flag and two marks: the fitness rows from the workout's own day,
  and the records. Its own rows (load, best efforts, curves, route) are kept and kept up to date, also through an
  update or a changed threshold, so taking the mark away works nothing out again and gives back every number.
- **Beside "Leave out of records"**: that is for a wrong recording of real training (in no record, everything else
  stays). "Not training" includes it; his word on the records is kept underneath.

**His word on a workout's records** (swim records fix, part 2; tests in
`tests/training/test_training_records_choice.py`, `test_training_records_check.py`, the merge's in
`test_training_merge.py`). Some old pool files (2016 to 2018) carry no `length` messages, so their distance is the
watch's own, and some may hold an all-time record they should not. He decides on each one himself:

- **Stored** in his edit, `ActivityEdit.records_choice` (migration 0014): `""` (nothing said), `fine` ("It's
  fine": he checked it, its records are real) or `left_out` ("Leave out of records"), with a check constraint.
  Its database default is `""` too, so the release before this one can still write an edit row on a database
  that has the column. **A row with only this is his edit**: the merge never deletes it (`merge_store.edited`),
  and two workouts that each carry an edit are left apart as before. **The edit form leaves it as it is**
  (`processing._store_edit` never names it), and a row the switch made has no name, sport or rating.
- **The switch**, `processing.set_records_choice` (and `PUT .../records-choice`): the athlete's lock with the
  edit form's short wait, the workout looked up once it is held; "left out" coming in or going out marks the
  records (`records.mark_stale`, which saves the records job); "fine" marks nothing; the same word again writes
  nothing, and nothing said on a workout without an edit row makes no row. A workout without a file has no
  records: "fine" or "left out" for it is refused (`no_records`), "nothing said" is taken. It never works
  anything out again and never reads a streams file.
- **Left out** = in no record of that workout, "longest" included: `records.ranked_rows` (what `stored_items`
  and `mark_if_outdated` read) excludes it with `.exclude(activity__edit__records_choice="left_out")`, a left
  join, so a workout without an edit row stays (a filter through the reverse one-to-one would drop them all);
  a home-zone change reads the same rows (`mark_if_days_move`).
  Its stage-A row stays: totals, streaks, load, fitness, the calendar and its own page keep it; its badges go
  once the records are worked out again.
- **The check of the records**, `records_read.records_check`, worked out live from the stored rows (six queries
  at most, whatever the history): the workouts whose all-time places 1 to 3 (the records page's best three) of
  `CHECKED_FAMILIES` (swimming only for now) look wrong, and the workouts he left out (any sport, newest
  first). A workout he said "fine" or "left out" for is not checked: a left-out one is off the list at once,
  and the next holder is checked once the records are worked out again (until then `pending`). One entry per
  workout (the buttons act on a workout), newest first, with every record it holds (with the next best) and
  its 2nd and 3rd places that have a reason. **Each place has its own reasons** (fixed codes; the page has the
  words), and the workout is listed when one of them has one. A list may lack its holder while the records
  wait for their job (the merge deleted the holder's row: its entries keep their key with no workout until the
  job retires them); the check still answers. The reasons:
  - `watch_distance`, "Pool distance from the watch, not its lengths", on **every place 1 to 3** (Ákos, 15
    Dec: an old watch swim second or third is listed too, so he can leave it out and the holder is then
    compared with a next best he can trust): a record made from the distance
    (`records_read.uses_distance`: a distance's time, a speed or pace over a duration, the longest distance;
    not the longest time, not "most", not power), held by a workout whose stored best efforts say an indoor swim
    whose `distance_source` is not `lengths`.
  - `far_ahead`, "Far ahead of your next best", on the record only: on a distance's time or a speed or pace
    over a duration (never
    a longest, a most, or power), at least 10 % faster than the stored all-time rank 2 of the same list
    (`records_read.far_ahead`), **like with like**. A distance's time of a lengths swim is its swim time (the
    rests at the wall left out), the watch's distance gives one with every rest in: a lengths swim against a
    watch swim is compared on the lengths swim's race clock (`Achievement.race_s`, the rests in), and without
    one (lengths that can't be laid) gives no verdict, nor does a workout whose best efforts don't read
    (`compared_values`). A speed or pace over a duration is a window of wall-clock seconds for both kinds, a
    second at the wall at 0 m/s (the engine's curves; a lengths swim's speed stream has its rests at 0, as the
    watch's): compared as stored.
  - **Not built: "A stretch was cut as impossible"** (`ActivityEfforts.cut`). The engine's stage B gives an
    activity with a cut stretch only its power records, and a swim has no power effort, so a swim with a cut
    stretch never holds a record (and a pool swim's cut is never set: indoors the speed is dropped, not cut).
    `test_a_swim_with_a_cut_stretch_holds_no_record` holds it; when other sports are checked, it matters there.

**Privacy:** a record key is a hash of things that can be guessed, so like a value, a day or an offset it never
goes into a log line, a job's arguments or an error text; the leak test plants them (every stored key and
value) and a failing records job with a key, a day and a value in its error.

**What only real data will show:** how many entries ten real years make (5600 for the made-up ten years) and
how long their pass takes; whether 7 days is the right window for "new" (a watch that syncs late, a trip);
how often a real version recompute leaves activities on an old version; whether the pages need the ten-year
weekly totals often enough to store them.

### Workouts as the pages read them (step 7.0)

`training/activities_read.py`, plain functions returning dataclasses, like the two readers above:

- `overview(athlete)`: how many workouts, the first and the last workout's local day, files waiting and
  refused (what `GET /api/v1/me` shows).
- `page(athlete, offset=0, limit=50, year=None)`: newest first, at most 200 a page; `next_offset` is None on the last
  page (one more row is read). With a year (page fixes, S5), only the workouts whose local day is in it. `total` and
  `years` (every year with workouts) come from one more query, which counts the workouts by their UTC year in the
  database; the few that start within two days of a New Year are read one by one, because only `days.py` says which
  year their local day is in.
- `between(athlete, first, last, home=None)` (step 7a): the workouts whose **local day** is from `first` to
  `last` (read with two days to spare at each end, then kept by their day), by day and start; at most 92 days,
  from December 1899 to January 9999. `home`: the home zone when the caller has it (one query less). The
  calendar reads its six weeks with it (`calendar_read.month_grid`).
- `month(athlete, year, month)`: `between` of the month's days.
- `detail(athlete, activity_id)`: one workout; None for no such workout, another athlete's too. With `outdated`
  (step 7b: its rows out of date by the version recompute's rule; see "A workout's page" above).

Each `Workout` has its start (UTC), the watch's offset, its `day` and `local_start` (from `days.py` only), its
sport, indoor, its name (Ákos' own when he gave one, else the source's: see "The Strava importer"), `distance_m`, `moving_s`, `climb_m`, `avg_speed_mps` (step 7a: the
cleaned distance over the moving time, None without a distance or with one of 0), `load_points` and `pending`.
Three rules, decided here once:

- **The numbers are the cleaned ones everywhere** (Ákos, 7 Dec): the best-efforts row's distance, moving time and
  climbing, which the totals add up. A pool swim with lengths has its swim time as its moving time, the rests at
  the wall left out (Ákos, 14 Dec; `engine/README.md`, "Pool swims: the lengths"), so its pace is the swum one;
  "as recorded" keeps the file's own elapsed and timer time, and the load its own seconds. A workout without its best efforts or its load (the worker hasn't run yet)
  is `pending`, with **no numbers at all** (step 7a: also when one of the two rows is there; before, a workout
  with best efforts and no load showed its distance): it never falls back to the file's summary. The summary is
  only on the detail, as `as_recorded` (elapsed and timer seconds, distance, ascent, speed, heart rate, power,
  cadence).
- **The sport** is the one the derived rows were worked out for (an edit's override counts): the best efforts'
  family, else the load's; a pending workout takes the override, else the file's family.
- **A list is one query** for the workouts (edit, load and best efforts joined; their jsonb not read; the
  source's name as a subquery), plus the home zone. The review measured 101 queries for a page of 50 read naively.

### Route lines and charts (the route-line step)

The engine makes a workout's route line and thins its streams for charts (`engine/README.md`, "The route line
and the chart streams"); the web app keeps the lines in the database, always up to date, and gives the pages
plain read functions (7b: the workout page with its map and charts; 7c: the heatmap). No endpoint and no page
here. Code: `training/routes.py` (storing) and `training/display_read.py` (what the pages read).

**The table** (`ActivityRoute`, our name: after the engine's result, as `ActivityCurves` and `ActivityLoad`;
the plan names no table): one row per workout, `route_of(...).to_dict()` laid out so the heatmap never loads
what it doesn't draw:

- `detail` and `overview`, two jsonb columns (each the line's tolerance and its segments: `kind`, `lat`, `lon`,
  and in the detail each point's second `t`, for a chart's hover). The heatmap reads `overview` only.
- As plain columns: the box (`south`, `west`, `north`, `east`, of the training segments), `indoor`, the family
  the line was made for (an override counts), the grid's length, the counts, `engine_version` and
  `settings_version` (`RouteSettings.version()`). `routes.route_dict` puts `to_dict()` back together.
- **A row also when a workout has no route** (indoors, a pool, no position): both lines and the box are
  NULL. So "no route" (a row) differs from "not worked out yet" (no row).

**When it is written:** in `processing.derive`, right after the best efforts, on the same prepared activity
(the sport override applied). Not with `curves=False` (a threshold recompute): no threshold changes a line.
If the engine refuses a route (it never should), the workout keeps its other rows, has no route row (pages
say "pending"), and every version recompute tries again; the log line names its id and the code (our
choice, as the best efforts).

**When it is stale** (part 1's rule): no row; another engine version or other route settings; a family that
is not the one its rows are worked out for (the sport changed, e.g. an override it wasn't made for); new
streams (the file read again, which writes the row again anyway). Nothing else changes a line: no threshold,
no home zone, no other workout. `recompute.stale_raw_files` finds them, so **the first update with this step
reads every stored file again** (`recompute --defer`): 0.14 s a file on the dev box, measured on 33 made-up
files through the real path; extrapolated, ten years of a workout a day take about 8 minutes, of which the
route itself is about 6 ms a workout (measured on the ten years). It works out every other row of the workout again too (equal values), and the fitness
and records jobs run once after.

**What the pages read** (`display_read`; plain functions, no views):

- `route(athlete, activity_id)`: one workout's route for its map: `state` `route`, `none` (worked out,
  nothing to draw) or `pending` (not worked out yet); `route`, the engine's `ActivityRoute` (its `detail`
  line: segments with `kind` (`route`, or `cut`: a car drive or a lift, to draw dimmed), `lat`, `lon`,
  `seconds`, and `coordinates()` in GeoJSON's order; `bbox`; `indoor`); `outdated` (made by another engine
  version or other settings: drawn as it is, the next update makes it again). None for no such workout,
  another athlete's too. One query.
- `heatmap(athlete, box, *, sport=None, first=None, last=None)`: the overview lines of every outdoor workout
  whose box meets `box` (`(south, west, north, east)`; `(-90, -180, 90, 180)` is the whole world), oldest
  first, **without cut segments** (a workout that is only a car drive is left out) and **without indoor
  workouts** (Ákos, 7 Dec: a virtual ride's route is for its own page only). `sport`: the family the line was
  made for; `first`, `last`: local days (`days.py`'s rule, read with two days to spare). Each line has the
  workout's id and family and its segments (`lat`, `lon`, `coordinates()`); `pending` and `missing` say a
  workout has no route row, as `route`'s do (a recompute alive or not), `outdated` that a row is of another
  version (drawn as it is): of the workouts of the days asked when `first` or `last` is given (chosen as the
  lines are; review of 7c, S4), of the athlete's whole history otherwise. Two queries, three with days. Its
  endpoint sends one year at a time, or every year, of the whole world (step 7c and heatmap round 2, "The
  heatmap" above). **It never loads a detail line**: the query names its columns, and a test runs it under a
  database role that may not read `detail`.
- `heatmap_detail(athlete, box, *, sport=None, first=None, last=None, max_lines=1000, max_points=80000)`
  (heatmap round 2): the detail lines of the same workouts, each clipped to `box` (`clipped`: the runs of its
  pieces whose own box meets it, every point a stored one), newest first, at most `max_lines` lines read and
  `max_points` points kept (`capped` says one was left out), oldest first. The filter on the stored box runs
  first, in SQL, so `detail` is loaded only for workouts whose box meets `box`; each line is parsed only when the
  caps reach it. One query, two with days. Its endpoint is `POST heatmap/detail` ("The heatmap" above).
- `chart(athlete, activity_id, *, max_points=1000, first_s=0, last_s=None)`: the engine's `chart_of` on the
  workout's stored streams, worked out as its rows are (`processing.worked_out_as`: the sport override
  counts); a page that zooms in asks again with a window. **No table** (part 1: 2 ms). `problem` is a fixed
  code (`streams_missing`, ...) when the streams file can't be read. One query and the file.

**Boxes meet across the date line.** Longitudes are continuous along a workout, so a box past the date line
reaches beyond ±180, and so may the box a map asks for. Two boxes meet when their latitudes overlap and their
longitudes overlap on the circle (one's west side lies within the other's span, modulo 360), worked out in SQL.

**Up to date?** The readers say it themselves (`outdated`, the heatmap's `pending`), and since step 7b the
athlete's one freshness answer counts them too (above, "Freshness": pending while a recompute works, outdated
otherwise).

**Privacy: positions are in the database now** (Ákos, 7 Dec), so the nightly dumps hold where Ákos trains,
like the raw files on the same dataset. A position never goes into a log line, a job's arguments (there is
no route job), an error text, the status report or a test failure message: the readers' results print as
counts and compare with a written-out `==` (pytest drills into a dataclass's generated one and would print the
points), the engine's `Activity` and `Streams1Hz` print as counts too (`repr`); the leak test plants a place in the files and
looks for every stored latitude, longitude and box value in the logs, the commands' output, the status report
and what the readers print, also through a failure inside the engine, in our code as the row is written, in a
recompute and in a reader of a broken row. Known gap, not ours to fix here: **PostgreSQL's own log** prints a
failed statement with its values (Django sends them inline) and a refused row's values, so a failed write of a
route row (a bug, a full disk) would leave a place in the server's log (`ops/`: `log_min_error_statement`).

**Ten years, measured** (3650 made-up daily workouts, 2608 with a line, inserted directly on a throwaway
PostgreSQL; a scratch run on the dev box):

| What | Result |
|---|---|
| The table on disk | 24.4 MB (detail 17.7 MB stored, 35.5 MB as JSON text; overview 3.5 MB) |
| Heatmap, whole world (2347 lines, 163,000 points) | 96 ms (19 ms the database, 54 ms parsing the jsonb); 3.5 MB as JSON, 1.2 MB gzipped |
| Heatmap, one year / runs only | 15 ms (0.34 MB) / 25 ms (0.66 MB) |
| Heatmap, a 20 km box around home (most workouts start there) | 91 ms, 2137 lines, 3.2 MB |
| Heatmap, a 20 km box around a place of trips | 8 ms, 105 lines, 0.13 MB |
| One workout's route (the longest: 847 detail points) | 1.7 ms |
| A 10-hour ride's chart, end to end | 12 ms (8 ms reading its 2 MB streams file, 1.6 ms `chart_of`); 103 kB of JSON |

**What only real data will show:** how big ten real years of lines are (7c sends a year at a time; heatmap round
2 also every year, capped at 200,000 points, and the detailed lines of a zoomed-in box: "The heatmap" above); how
many segments auto-pause makes; whether the 20 km around home holds nearly everything, as here.

### The Strava importer (parts 1 and 2)

`training/importers/` and the command `trailden-web import_strava FOLDER --dry-run [--athlete-id N] [--number N]`
(the dry run only: since part 4b the real import is of both exports at once, `import_both --import-for-real`,
which calls this importer's real path, `strava.import_for_real`; the old switch `--real-import-before-the-merge`
is refused, `both_exports_go_in_together`). `FOLDER` is the export as `trailden-engine unpack` unpacked it; on the NAS
`ops/import.sh` runs both steps (`ops/README.md`, "Importing an export"). Ákos' decisions of 8 Dec: from Strava's
details only the **name** comes in, for a workout with a file (the numbers come from the file, worked out by our
engine); a row without a file comes in as a simple workout (part 2: "Workouts without a file"); **one export
alone is never imported for real**: both go in together (below, "The real import of both").

- **The dry run** reads the folder and, to say how each file would match, the athlete's stored files (sha256, FIT
  file_id) and Strava records: **only SELECTs** (a test captures every statement), no file written, nothing saved
  next to the folder. It prints counts under fixed words: the report is listed in `ops/README.md`. No athlete yet:
  one line says so. Two athletes and no `--athlete-id`: refused.
- **`activities.csv`** (`strava_csv.py`) is read **by header name**, and the place of each of the 18 columns the
  importer reads is checked against Ákos' export (inventory, 8 Dec; part 2 added Moving Time, 17, where the
  inventory showed it, and Elevation Gain, 21, **recalled, not shown**: if it is elsewhere, the dry run says
  `moved: elevation_gain` and the real mode refuses until its place is put right here). A moved column is reported (`moved: <our
  key>`) and the real mode refuses to run (`layout_changed`); a missing one stops both. UTF-8 only, 64 MiB at most,
  4 MiB a cell; rows of another width are skipped and counted. **The repeated names** (recalled from Strava's
  export; the dry run checks it on the data): the first copies, columns 6 to 10, are the summary at the start of a
  row (elapsed time in whole seconds, distance in km, or miles in an imperial account, the maximum heart rate and
  the Relative Effort as whole numbers, Commute `true`/`false`); the second copies, 16, 18, 31, 38 and 51, are the
  detailed block (seconds, **metres**, decimals, Commute `0.0`/`1.0`). The dry run counts per pair agree,
  disagree, missing, unreadable, and for the distance km or miles (column 18 against column 7 × 1000 or × 1609.344).
  **Activity Date** (UTC, recalled): `Jul 15, 2031, 6:00:00 AM`, also with a narrow no-break space before `AM`,
  and `2031-07-15 06:00:00`; anything else is a code. **Activity Type** maps to the engine's families from
  Strava's public sport types (`strava_types.py`: the type's words without spaces and hyphens, plus four recalled
  aliases), never from the data; an unknown one is counted, never printed. Columns 102 to 104 of Ákos' header were
  masked by the inventory and are not recalled: nothing reads them.
- **`Filename` is never opened as a path.** It must be `activities/<digits>.<fit|gpx|tcx>` (`.gz` or not) and is
  looked up by its last part in a listing of the `activities` folder (regular files only: a link is not in it).
  Each file a row names is read once by the engine (loader, reader; for an `xml_malformed` GPX or TCX the engine's
  diagnosis, `engine/README.md`, "Archives and the inventory").
- **The real path** (`strava.import_for_real`, called by the real import of both): one `ImportBatch` of kind
  `strava_archive`, opened only when a file is new; each new content through `store.store_file`, with the Strava
  activity id as the raw file's source id; then one `SourceRecord` per row with a file (in its own transaction:
  `store_file` owns one per file). **Idempotent:** a second import of the same archive finds every file stored and
  every record as it was, so it opens no batch and writes nothing (a test captures the statements). A later export
  with a renamed workout updates that record's name. A file Strava's export shares with a file stored before (an
  upload, later a Garmin file) is not stored again: the record names the stored one, whose own source id stays.
  Since part 2 the engine reads Strava's TCX files (white space before the declaration); one stored as failed
  before is read again through `recompute` (see "Recompute"). The rows without a file make their workouts in one
  transaction under the athlete's lock (`entered.create`): a known id is left as it is but for its name, so a second
  import writes nothing (a test captures the statements). **An id never holds both**: a later export whose row
  names a file for an id that holds a workout without one leaves both as they are (counted
  `files_held_by_a_workout_without_a_file`), and the other way round (`entered_held_by_a_file`): the merge (part 3)
  decides.
- **Where the name lives** (our design, Ákos' rule): in `SourceRecord.name`, never in `ActivityEdit.name`, which
  stays his own and always wins; a re-import or a merge can tell the two apart. A page shows his name when he gave
  one, else the source's (`activities_read`: a subquery of the list's own query; Strava's records first, since the
  Garmin importer, part 3). The edit form (`WorkoutEdit.name`
  in the API) shows only his own. The name goes through **the edit form's rule**, one place for both
  (`training/names.py`, which `api/schemas.py` imports): at most 300 characters and none of the refused control,
  separator and bidi characters, else no name is stored (counted `refused_too_long`, `refused_characters`); white
  space at its ends is taken away, and a name of which nothing shows is no name (`cleaned`).
- **The same content twice** (a recording uploaded to Strava twice; one pair in Ákos' archive): the file is stored
  once, under the **smallest** Strava activity id of the rows that name it; each row keeps its own record and name,
  and a page shows the name of the record with the **smallest Strava id that has a name** (ids are whole numbers:
  compared as numbers; the first upload). The order of the CSV changes neither (a test imports the archive with
  its rows reversed); the order of imports doesn't change the name shown either, but a file another import stored
  first keeps that import's source id on its raw file.
- **Privacy:** nothing it prints, raises or logs holds a name, date, id, type word, file name or path: refusals are
  `import_strava: refused: <code>`, anything unexpected `import_strava: internal_error (<class>)`. A leak test plants
  markers in names, descriptions, notes, gear, types, dates, ids, file names and contents and the folder's name, and
  reads the output of both modes and the log at DEBUG.

### Workouts without a file (importer part 2)

A row of Strava's list without a file was entered by hand (126 of Ákos' 890, dry run of 9 Dec). Ákos' decision
(8 Dec): it comes in as a **simple workout**. It counts in the calendar, the list, the totals, the streaks and
the fitness model; it has no map, no charts and no records (no best efforts, curves or route). `training/entered.py`
holds the model; the importer makes them (`training/importers/strava.py`), and the made-up athlete has some.

- **The model** (our design): an `Activity` with `has_file` false, no streams, no samples, no positions, no
  offset (its day is the home zone's, as for GPX and TCX), and its source's entry (`SourceRecord.activity`) with
  its identity, the source's name and the source's rating. Its rows: a load row, and a `BestEffort` row with its
  totals only (no effort), which the streaks and totals read like any other; the records pass leaves it out
  (`records.stored_items`), so it never earns an entry, however long it was.
- **Identity**: one workout per Strava row, by the Strava activity id through `SourceRecord` (unique per
  connection and id; two rows of one list share a workout only when they are the same workout entered twice:
  the merge, part 4b). A second import adds nothing and writes nothing. It never joins a
  workout from a file: an entry holds a file or a workout without one, never both (the database says so). A later
  export with a renamed row changes its name only; its numbers stay those of the first import (the merge, part 3,
  decides what a source may change). A workout deleted since comes back with the next import.
- **The numbers it takes from the row** (each as it reads cleanly, else left empty and counted by the dry run,
  never guessed): its type (the family, and Strava's word for it, shown as "type in the list"; a virtual ride, run
  or row is indoors), its start (Activity Date, UTC), **elapsed time from column 16** (column 6 only when 16 is
  missing), **moving time from column 17**, **distance from column 18 (metres), never from column 7** (its unit
  varies: kilometres, metres, numbers with a thousands separator), climbing from Elevation Gain (21, the same
  detailed block, in metres: recalled; our choice, because a hand-entered climb counts in the totals' climbing like
  any other, and it is read only as a plain number from 0 to 100 km) and Strava's rating (Perceived Exertion, over
  0 and at most 10). A number reads cleanly when it is a plain decimal in its range (`strava_csv.entered_number`):
  else `unreadable`, `unreadable_comma`, `negative` or `too_large`. **A row comes in** when it has a valid id of its
  own, a date that reads, a type Strava has, and a moving or elapsed time over 0; else it is counted by its code
  (`id_not_valid`, `id_repeated`, `date_not_read`, `type_not_mapped`, `no_time`) and not imported.
- **Its training seconds** (`processing.counted_seconds`): its moving time, else its elapsed time (the stored
  moving time stays empty: the page shows it as the list gave it). They are what its list entry's moving time, its
  load, the totals and the streaks count.
- **Its load** (Ákos, 8 Dec; `processing.derive_entered`, the engine's `load_from_duration`): from **his own
  rating** when he gave one in the edit form, else **Strava's**, by the strength method (session-RPE: minutes x
  rating, an hour at 7 being 100 points, low confidence while that is a guess); without a rating, **the time
  alone** (minutes x the sport's points per hour, the engine's fallback: run 60, ride 50, swim 50, walk/hike 30,
  ski 50, row 55, other 30, strength 40 an hour, all guesses). No threshold counts. Every method that reads samples
  says `no_recording`. **How this sits with "one method per sport across the whole history"** (plan, Appendix F):
  that rule is `LoadPolicy`'s `fixed` mode, which no profile sets yet; the app runs the cascade, which already
  mixes methods inside a sport (a run is scored by grade-adjusted pace once a critical speed is set, by heart rate
  before, by the fallback without either). A workout without a file can only take the two methods that need no
  samples, so a sport's history mixes them with its recorded methods; each load row names its method (the page
  says it, `method_coverage` counts it). Under a `fixed` policy it would say `not_the_sport_method`.
- **The "a row is missing" rules never fire for it** (one test of "has a file": `models.with_file`): the version
  recompute's missing and stale rows (`recompute.missing_rows`, `routes.stale_route`), the athlete's freshness
  answer (`freshness_read`: its route is never missing; it has a stage-A row, so no best efforts are missing
  either), `records_read.freshness`, the heatmap's flags (`display_read._flags`, `_flags_of_days`). The route
  reader answers `none` for it (worked out, nothing to draw: never `pending` or `missing`, also while a recompute
  runs), the chart reader a chart of `None` with no problem (the API: `{"chart": null, "problem": null}`), and the
  workout page asks for no average from the streams. `processing.rederive` (the edit form, a threshold
  recompute) works its rows out from its stored values and never asks for a raw file or streams; the version
  recompute brings it up to a new engine version (see "Recompute"). `sweep_files` keeps no path for it.
- **The edit form works for it**: a name (his own, over Strava's), a sport (its load and stage-A row follow), an
  RPE (it overrides Strava's for the load; cleared, Strava's counts again).
- **The pages**: the list, the calendar (its day's list; a hollow dot in a cell) and its page mark it "Entered by
  hand"; its page shows its numbers and, in place of "as recorded", **as entered**: the list's type, elapsed and
  moving time, distance, climb and rating, each that read. No map, no charts, no records (`has_file` in the API's
  `Workout`; `as_recorded.elapsed_s` and `timer_s` may be null, and `perceived_exertion` is the list's rating).

### The Garmin importer (part 3)

`training/importers/garmin.py` (with `garmin_list.py`, `garmin_types.py`, `layout.py`, `compare.py`) and the command
`trailden-web import_garmin FOLDER --dry-run [--compare STRAVA-FOLDER] [--athlete-id N] [--number N]
[--compare-number N]` (the dry run only, as Strava's: the old real switch is refused). `FOLDER` is Garmin's export as `trailden-engine unpack`
unpacked it (the ZIPs inside it become folders); `--compare` names Strava's export unpacked the same way. On the NAS
`ops/import.sh garmin N --dry-run [--compare M]` runs the steps (`ops/README.md`). Ákos' decision: **both archives
go in together**; the real path (`garmin.import_for_real`) is called by the real import of both.

- **The kind first** (`layout.py`): before anything is read, the folder must look like Garmin's export (a
  `DI_CONNECT` folder with an uploaded-files folder and a `summarizedActivities` list) and the compared one like
  Strava's (`activities.csv`), else a fixed refusal: `import_garmin: refused: wrong_export: archive #N: this looks
  like a Strava export` (`... a Garmin export`, `... neither a Garmin nor a Strava export`). The inbox numbers are by
  file name and shift when a ZIP is added.
- **The files**: every FIT file under `DI_CONNECT/DI-Connect-*Uploaded-Files` (links not followed). Each is looked at
  cheaply first (the engine's `fit_peek`: its first 4 KiB, `file_id.type`); one the quick look can't tell is decoded
  in full for its type. Only `activity` files are read in full, once: decoded, their own summary taken from the
  messages (`session_facts`: start, totals, sport, the offset the watch recorded), then read by the engine from the
  same messages. The same content (sha256) in two files is one workout.
- **Garmin's list** (`garmin_list.py`, the two `<email>_<n>_summarizedActivities.json`): read **by key**, each key
  checked for its type; `activityType` as a word or as an object with a `typeKey` (both counted). Garmin's type maps
  to the families from Garmin's public type list, **as recalled** (`garmin_types.py`); an unknown one is counted,
  never printed. A list file that doesn't read is a code (`list_malformed`, `list_not_utf8`, `list_too_deep`, ...):
  the dry run counts it, the real mode refuses (`list_file_refused`).
- **The link rule** (our design): a file and an entry are linked two ways, each counted: **by name** (the number in
  `<email>_<n>.fit` is the entry's `activityId`) and **by time** (the file's session start, else `time_created`,
  within **5 s** of the entry's `startTimeGmt`, read as milliseconds or as seconds since 1970, whichever is a
  plausible date). A link is made only when one content and one entry point at each other: both ways (they must
  agree), or one way with the other saying nothing against it. Several candidates (`ambiguous`), or the two ways
  pointing at different entries (`conflict`, also when two contents claim one entry), is **no link**: never a guess.
  An entry without a link whose start falls inside an unlinked file's time (give or take 2 min) is that file's,
  likely: it is counted (`near_an_unlinked_file`) and **never made a simple workout too** (a workout twice); the
  file is stored without an id, and the merge may join them. The dry run also says how far apart the starts of
  the pairs linked by name are, and how far a file with no entry at its time is from the nearest entry: what the
  5 s must cover.
- **The second link pass** (importer part 4a; Ákos' export had 3 files with no entry within 5 s but one within a
  minute, and 3 entries left near an unlinked file): after the 5 s pass, a file the first pass found **no
  entry** for (never an `ambiguous` or a `conflict` one) and an entry it left without a file (`no_file` or
  `near_an_unlinked_file`; never `unclear`, an id that is not valid or that two entries have) are linked when
  their starts are **at most 60 s apart** and each is the other's **only** candidate within 60 s among what is
  left (one to one both ways). It never changes a link of the first pass, and a file whose name holds an id is
  never in it. Such a link (`time_within_1_min`) is a link in everything after it, in the dry run and the real
  import alike: the entry's id and name are stored with the file, the entry is no longer
  `near_an_unlinked_file`, a `no_samples` file's entry comes in as its simple workout. Its start is **left out
  of the unit checks of the starts** (`startTimeGmt`, `beginTimestamp`; counted apart as
  `not_checked_linked_by_the_second_pass`): it is more than 5 s off by how it was linked, so it can't back a unit,
  and as `disagree` it would hold the verdict back once such links pass 10 % (review of part 4a, C4). Another entry inside such a file's time is no longer near an unlinked file, so it comes in
  as a simple workout of its own (and the merge counts the overlap). The dry run counts the two passes apart:
  `linked by: time_within_1_min`, and `second pass:` linked within 1 min, two candidates within 1 min (no
  link: the file has two, or its one candidate has two files), still unlinked.
- **Units** (Garmin's are recalled, not known: milliseconds since 1970, `startTimeLocal` the local clock written as
  UTC, durations in milliseconds, distances in centimetres): per linked pair, `startTimeGmt` and `beginTimestamp`
  against the file's start (5 s), `duration` against the file's timer time and `elapsedDuration` against its elapsed
  time (2 s or 1 %, whichever is more), `movingDuration` between half the timer time and the timer time, `distance`
  against the file's (5 m or 1 %), each in every unit it could be in: `agree_<unit>` (in exactly one), `too_short`
  (in more than one: too small to tell), `both_zero`, `disagree`, `missing`, `file_has_none`. **The importer reads a
  value in the unit the counts back** (`verdict`: at least 5 pairs that decide, and 90 % of them agreeing in one
  unit), never in a recalled one: a value whose unit isn't backed is counted `unit_not_confirmed`, and **the real
  mode refuses** (`units_not_confirmed`) when a simple workout would need one. The family (the list's type against
  the file's sport) and the offset (`startTimeLocal - startTimeGmt` against the file's own, and for files and entries
  without one, whether the list gives one) are counted too; the list's offset is not stored (a simple workout's day
  is the home zone's, part 2's model).
- **What comes in** (Ákos' decisions): only workouts (no wellness, gear, courses or Garmin's records; Garmin's own
  training load, calories and heart rate are not kept: the summary numbers are the engine's, the list's are used
  only for the dry run's cross-checks and as a simple workout's numbers). Each activity content is stored once
  (`store.store_file`), with the **Garmin activity id as its source id when it is linked, and none when it is not**
  (a file name's number is never taken as an id on its own); a linked entry keeps Garmin's **name**
  (`SourceRecord`, connection `garmin_export`, after `names.checked_source_name`; never `ActivityEdit.name`). A file
  the engine refuses for another reason is stored as failed, as Strava's are. **A `no_samples` activity file is not
  stored**: its linked entry comes in as a **simple workout** (`training.entered`; part 2's model: start, elapsed
  time, else the timer time, moving time, distance, family, no climbing, no rating, so its load is the time alone);
  one without a linked entry is counted and not imported. An entry with no file at all comes in the same way; one
  whose link is unclear does not. The batch is of kind `garmin_export` (the connection kind the plan named; no new
  kind, no migration).
- **Idempotent**, as Strava's: a second import of the same archive writes nothing; a later export renames; an id
  whose entry holds a simple workout keeps it (its file is not stored, `files_held_by_a_simple_workout`), and the
  other way round (`simple_held_by_a_file`): the merge decides.
- **Strava's name on a shared file**: when both exports hold the same file, its Garmin and its Strava record both
  name it; a page shows **Strava's** (`activities_read.source_name` orders Strava's records first: Ákos' rule, the
  name comes from Strava; the merge, part 4, decides the workouts whose files differ).
- **The compare** (`--compare`, dry run only, counts only; `compare.py` has the fuzzy rule): each Garmin activity
  content against Strava's files: the same sha256 (after gunzip), else the same FIT file_id (serial number and time
  created), else the fuzzy tier the merge will need (starts within 2 min, at least 80 % of the longer one's time
  covered by both, the same family, distances within 5 %, or both without one): one Strava candidate, several, none,
  or not read. The `no_samples` files by file_id and by their list entry's time (Strava may hold the full
  recording). Strava's rows without a file that overlap a Garmin workout (a hand-entered copy of a recorded one).
  Strava's files that match no Garmin file, by type. Each archive's files are read once.
- **Privacy:** as Strava's: refusals are `import_garmin: refused: <code>`, anything unexpected `import_garmin:
  internal_error (<class>)`. The file names hold Ákos' e-mail address: none is ever printed, logged or raised. A
  leak test plants markers in file and folder names, names, ids, type words, times and files, and reads the output
  of both modes (with the compare) and the log at DEBUG.

### The Garmin sync (session 1.6)

`training/garmin_sync.py` is the run, and its docstring the whole rule: when, what it asks, what it believes, how it waits.
`garmin_sync_state.py` is the web side (the switch, "Sync now", what the pages read); `importers/garmin_api.py` reads one entry of
Garmin's list. Two tables (migration 0015, new tables only: the older release runs on the new database, and going back
drops them but none of the workouts):

- `GarminSync`, one row per athlete: on or off, when the next run is due, until when Garmin is left alone, how far the days
  are fetched, the last run's result and counts. All state is here, so a restart of the worker changes nothing. At most
  one athlete can have it on (a constraint: the key is one person's).
- `GarminSyncItem`: a workout that didn't come (tried again, or given up) or has no recording. The row goes when it comes.

**The key stays with the worker.** Only the worker (and `garmin_sync --look`) loads the Garmin client; the web process
drops `GARMIN_API_KEY` from its environment as it starts (`wsgi.py`) and never imports the client (a test loads it in a
fresh process). The client's address is fixed in the code. Of Garmin's list nine fields are read, by name; the entry
itself, which holds the owner's name and pictures, is never stored or logged.

The jobs: `trailden.garmin_sync` every five minutes (is a run due? mostly not), and `trailden.garmin_sync_now` when it is turned
on or "Sync now" is pressed. A job that runs twice, or again after its worker was killed, does nothing the second time: the
row says that no run is due, and an advisory lock (`locks.SYNC_LOCK`) keeps two apart.

**A worker that dies in the middle of a run** leaves two things. The run's `started_at` with no end: the next run counts it as
cut off (once, it just goes on; twice in a row it is a failure like an outage, with growing waits; runs before it that
ended with Garmin out of reach are not counted with it). And the try of the
workout it was fetching, written before the download: a file that kills the worker is given up after five tries. A normal
stop leaves neither.

**Whatever is wrong with one workout is counted as that workout's**, and the others go on. A full disk or a lost database
ends the run instead, and is no workout's try.

The tests talk to a made-up Garmin over a real connection on this machine (`tests/training/fake_garmin.py`: its own
certificate, tokens that expire, page limits, answers that are late, cut off, too large or wrong).

### The merge: one workout from two sources, and the same workout twice in one (importer parts 4a and 4b)

The same workout is in Strava's export and in Garmin's. The merge makes it **one workout**. Code:
`training/merge.py` (the rule: pure, no database), `merge_store.py` (files) and `merge_entered.py` (entries
without a file), `processing.py` (where a file is joined). The rule is Ákos'; the details marked "our choice"
are ours.

**One rule, asked everywhere.** `merge.decide(members)` takes small facts per record (which source, the
format, the sha256, the FIT serial number and time created, the start, the elapsed time, the family, the
distance, a file or an entry without one, read by the engine or not) and says which records are one workout,
which one is its **primary**, and why (a tier code). The processing job and the importers ask it over the
stored rows; the combined dry run of both archives asks the same function over the two folders
(`strava.merge_members`, `garmin.merge_members`), so its numbers are what the import does (a test compares
them). It is always asked over the **whole group as stored now**, never from what arrived first.

**What joins records** (a record: a file's content, or an entry without a file):

1. **The same bytes** (`same_bytes`): the same sha256 after gunzip. One stored file, one workout. Both exports
   are noted as holding it (`FileOrigin`).
2. **The same recording in other bytes** (`same_file_id`): the same FIT file_id, that is the watch's serial
   number **and** the time the file was created, both there (a serial of 0 counts as none). The contents that
   share one are one workout when **all their starts agree**: at most **2 minutes** between the earliest and
   the latest (our choice in part 4a: the fuzzy rule's window), **whatever sources hold them** (part 4b: two
   files of one export on one key are the same recording too; part 4a counted them as `file_id_same_source` and
   joined nothing of that key). When the starts differ, nothing is joined by that key and it is counted
   (`file_id_starts_differ`: an app that writes one placeholder serial and time into every file must not fold
   many workouts into one). **Two Strava files and one Garmin file on one key with one start are one workout**,
   Garmin's the primary, in whatever order they come.
3. **The same workout twice in one export** (`same_source_twice`, part 4b; Ákos, 9 Dec: "one workout,
   automatically"): two records that **share a source**, both files or both entries without a file, of the
   **same family**, whose **times meet** and whose **starts are at most 2 minutes apart** (`merge.same_twice`).
   Either export; a file both exports hold shares a source with the files of either, so a workout of the tiers
   above takes one export's second copy too. **A file and an entry of one export are not joined** (the brief's
   allowed fallback: they stay two workouts and are counted, `overlap_in_one_source_file_and_entered`; joining
   them would need a simple workout's row to turn into a file's and back. Ákos' exports have none).
4. **The simple pair** (`entered_pair`): an entry without a file in Garmin's list and one in Strava's that the
   fuzzy rule holds for (`compare.fuzzy_match`: starts within 2 min, 80 % of the longer one's time covered by
   both, the same family, distances within 5 %), each the other's **only** candidate. One workout: **Garmin's
   list values** (start, times, distance), **Strava's name and rating**, in either order of the imports (the
   same row is rewritten when Garmin's entry comes second). A second candidate: nothing is joined, and it is
   counted (`entered_several_candidates`).

**One workout is what these connect, with one guard** (our choice): **every record of a workout starts within 2
minutes of every other**. A chain (A meets B, B meets C, A and C more than 2 minutes apart) is never a guess
between two: when the records all of the above connect start more than 2 minutes apart, **none** of that set's
`same_source_twice` joins is made and the set is counted (`same_source_chain`); its other joins stay. So the
answer never depends on which record came first, and a third record can take a pair apart again (the split
below). **The tier of a workout** is `same_source_twice` when it needed such a join to be one; else
`same_file_id`, `same_bytes`, `entered_pair`, `alone`. A link stores the workout's tier (`ActivitySource.tier`,
`SourceRecord.tier`; `alone` for the same bytes in two exports: one stored file).

Since part 4b **two entries of one list may share a workout** (the same workout entered twice: one simple workout,
the values of the rule's primary entry, the name and rating by the readers' rule), so the database no longer says
"one entry per workout and connection" (migration 0011 drops that constraint).

**Which copy wins** (the primary): his edits, then Garmin's export FIT, Garmin's API FIT, Strava's FIT, then
GPX and TCX (a FIT of another source, an upload, comes after Strava's: our choice). **Inside one source and
format: the file with more samples** (part 4b; the engine's count, kept on `RawFile.read_samples` with the other
`read_*` facts and filled by migration 0012 for files that were primaries; a file whose count is not known
ranks last there and is read again by the next recompute), then a fixed tie break on the facts alone (the
earlier start, the shorter time, the shorter distance, the sha256), so the dry run and the stored rows agree.
A file always wins over an entry without a file (they are never in one workout). The other copy **stays stored
and attached** (a file that is not the primary; an entry that keeps its own list values), so it can be split
apart later. **Exactly one primary per
workout**, enforced in the database (a partial unique index and a constraint trigger checked at the commit, so
one transaction may hand the primary from one file to another): the best-ranked source **the engine read**. A refused Garmin copy never beats a readable Strava
one: a file the engine refuses is in no workout. The workout's values and streams are the primary's; its
**name** is Strava's when Strava has the workout (`activities_read`); his own edit (`ActivityEdit`) is never
touched and counts for the rows worked out from the new primary.

**Counted, never joined here** (the rule names them; the combined dry run prints them): a fuzzy match between
files of two sources, a fuzzy match between a file and an entry without a file of the other source, any other
overlap in time between workouts of two sources, and **every overlap in time inside one source that is not the
same workout twice** (another family, starts more than 2 minutes apart, a file and an entry, a chain).

**Which source a file is** (our choice): `FileOrigin`, one row per file and connection, never
`RawFile.batch` or `source_id` (for bytes both exports hold, those are whichever import ran first), and not
the `SourceRecord`s alone (a Garmin file that links to no entry of Garmin's list has none). `store_file`
writes the origin in the transaction that stores the file and saves its job, so a job never runs before its
file's source is known. For a content it finds stored already, an importer adds its origin **after its
records are written** (`merge_store.add_origins`), and **the same transaction saves the job that settles that
file** (`trailden.settle_raw_file`, `merge_store.settle`): the rule is asked again for the file's group, which
now has one more source. So an import killed right after its origins still has its settle step, and importing
again (which finds every origin there and adds none) needs none (review of part 4a, M2; the importers' own
settle loop is gone: the end state never depended on it, and the job does the same). `add_origins` does not take
the athlete's lock: a worker holds a file's row while it waits for that lock. That row is held `FOR NO KEY
UPDATE`, so a holder of the athlete's lock may add a row that points at the file (its foreign key takes a KEY
SHARE lock, which does not wait for it); with `FOR UPDATE` the two would wait for each other (review S3).

**Where the join is made**: in `processing`, where the file's identity is known. The file is read, its own
facts are stored on its `RawFile`, then **the athlete's lock is taken before its twins are looked up**
(`merge_store._cluster`: the files with its file_id, the files of its export that start within 2 minutes of it,
found through an index on `RawFile.read_start` (a GPX or TCX file has no file_id), the files stored in one
workout with any of those, and the same again for each file found, **to the end**: the guard above looks at the
whole set, so part of it would get another answer) (the
file lock is per sha256, so two twins processed at once would each find no twin; the lock order stays file
lock, athlete lock, batch row; a test runs two workers' threads on twins). Then:

- a file in no workout joins its twin's workout (the same `Activity` row), or starts one;
- **the primary's own processing writes the workout.** When the file in hand is the primary by the rule, the
  same row is rewritten from it: its values, its `streams_path`, its curves, best efforts, route and load,
  and the old and the new day are both marked for the fitness rows. A file that is **not** the primary, read
  the first time or by a recompute, writes only its own `RawFile` facts: never the workout, no streams file;
- when the rule's primary is **another** file than the one in hand (a source was added, the primary was
  refused), that file is read again by a job (`trailden.reread_raw_file`), so every write of a workout happens
  under the lock of the file it is written from;
- what is stored as one workout and is not one by the rule any more (a third record made a chain of it, a file
  of the key starts more than 2 minutes off) is **split**: the file leaves, and a job reads it again into a
  workout of its own (a new row). The workout keeps its row, its primary and his edit: an edit made while
  the two were one workout stays with the primary's row;
- **two workouts that exist and are one by the rule are made one** (part 4b, `merge_store.absorb`). It can't be
  avoided: files are read one by one, in any order, so a file read last can connect two workouts that exist
  (Garmin's file in one, Strava's own second recording in another, and Strava's copy of Garmin's file, which
  links both, read last), and so can a source noted later (the settle step). The files of one workout move
  to the other (as files that are not the primary), its entries too, the fitness rows are marked from its
  day and the records are marked, and **its emptied row is deleted**: the one place the merge deletes a row.
  **A row that carries his edit** (a name, a sport or a rating of his) **is never deleted**: when one of the
  two has an edit, it is the row that stays, whichever file is the primary (the rule's primary is then read
  again and rewrites that row, his edit counted); when both have one, both are left and counted
  (`two_existing_workouts`, `merge_entered.audit`). The row that stays is otherwise the rule's primary's.
  Entries without a file: the same, in `merge_entered.keep_entered` (at the next import that brings new entries).

**A recompute** reads every file of a workout again; its count `activities=` counts a workout once (the
primary's reading; another file's reading writes only that file's facts and is not counted). **When it
refuses a file** (the file is gone from the disk, or a new engine refuses it): the
workout's only file: nothing changes, as before. A file that is not the primary: marked `failed`, it leaves
the workout. The primary, when another file of the workout reads: marked `failed`; the best-ranked file that
reads is read again and becomes the primary, and the refused one leaves. **When every file of the workout is
refused**, the end is the same whichever the recompute reads first (review C1): the workout keeps what it has,
with one primary, its own (`processed`, as a workout's only file; a primary marked failed while another file
still seemed to read is put back by its own processing, a job), and the others are marked failed and leave.
When a later engine reads the file again, it joins again by the rule.

**A reread or a settle that never ran** (the worker killed in its job, the job failed once: Procrastinate tries
a job once) leaves a file the engine read in no workout (it left a workout, and its own was never made), a
workout whose primary by the rule is not stored as such, or files stored in one workout that the rule now puts
apart (a lost settle job: importing again adds no origin, so no new job), or, the other way round, **two
workouts the rule makes one** (part 4b). `merge_store.files_wanting_reading`
finds them (the first two by the reread job's own rule, `wants_reading`, per workout `wanted_in`; the third by
the rule over every file the engine read: the first file outside the primary's group, whose processing splits
the workout; the fourth: the group's primary, whose processing makes the workouts one, unless both carry his
edit), and the recompute takes them **in both modes**, so the plain `recompute` of every update puts them
right (review M1, S2). `merge_entered.audit` counts them (`read_files_in_no_workout`, `primary_not_the_rules`,
`stored_together_against_the_rule`).

**The old primary's streams file** is named by no row once the workout follows the new primary:
`sweep_files` deletes it like any file no row refers to. If that file becomes the primary again, its
processing writes it again.

**Stored why**: `ActivitySource.tier` and `SourceRecord.tier` hold the tier code, and each entry without a
file keeps what its own list said (`SourceRecord.entered`), also when the workout shows Garmin's values.
`merge_entered.stored_decision(athlete_id)` is the rule asked over everything stored, and
`merge_entered.audit(athlete_id)` counts where the stored workouts differ from it: `two_existing_workouts`
(once every job has run: a settle job that stopped, which a plain recompute repairs; if it stays after that, two
workouts that each carry his edit), `stored_together_against_the_rule`,
`primary_not_the_rules`, `workouts_with_files_and_no_primary`, `read_files_in_no_workout`; all 0 once every job
has run. **The real import of both prints it at its end** (`merge_entered.audit_lines`), and so does
`trailden-web merge_audit`, under fixed words, with the files waiting to be read and the athlete's jobs
waiting for the worker: until those are 0, a file not read yet is in no group and a settle or reread job may
still change the counts.

**The same end state** whatever the order of the two imports, whatever the order of the processing jobs, and
after importing either export again (a second import writes nothing): tested on the made-up exports, by
comparing every workout's values, files, primary, tier codes, entries, name, rating and derived rows, the
fitness rows and the records.

**The combined dry run of both archives** (the second half of part 4a: `training/importers/both.py`, the command
`trailden-web import_both --strava STRAVA-FOLDER --garmin GARMIN-FOLDER (--dry-run | --import-for-real)
[--strava-number N] [--garmin-number M] [--athlete-id N] [--wait-minutes N]`; on the NAS `ops/import.sh both
--strava N --garmin M --dry-run`): it
reads both unpacked exports once each (the kinds checked first, as the single commands do), prints each
export's own dry run as `import_strava` and `import_garmin --compare` print it, then **the merge section**:
`merge.decide` over `strava.merge_members` + `garmin.merge_members`, as if both went into an empty database.
It writes nothing; without a mode the command is refused (`one_mode_is_needed`).
Under the merge's title, one line says whether the real import would be refused and by which export's fixed code
(`the real import: would not be refused`, or `... would be refused: Strava's layout_changed, Garmin's
units_not_confirmed`; `both.refusal_line`, from the importers' own `refusal`, which their real mode raises).
The merge section (`both.merge_sections`, pure: the decision and two tables by sha256, so the same function
reads a decision over the stored rows):

- the rule's own summary (`Decision.summary`, as it is);
- the workouts by what they hold: in both exports, only Garmin's, only Strava's, each with a file or without;
- Garmin's files by how they linked to Garmin's list (`garmin.link_kinds`: within 5 s or by name, only within
  1 min by the second pass, ambiguous or conflict, no entry), each in a workout with a Strava file or Garmin's
  only (so the NAS run says whether the files 30 s off their entries are the recordings Strava lacks);
- how the same recording in other bytes differs (tier `same_file_id`, Garmin's file against Strava's): start
  (0 s, up to 1, 10, 60, 120 s), elapsed time (0 s, up to 1, 10, 60 s, more), distance (both missing, one
  missing, up to 0.1 %, 1 %, 5 %, more; none or 0 is missing, as in the fuzzy rule, and a difference is a share
  of the larger one) and which file has more samples (the engine's `sample_count`, kept from the one reading of
  each file: one number per file, no second decode). "0 s" is a difference under a millisecond;
- **the same workout twice in one export** (tier `same_source_twice`, joined): how many workouts, by the export
  that holds it twice and the kind (files, entries), how many extra copies stay attached, what picked the copy
  that shows (a FIT over a GPX or TCX, the other export's better-ranked file, more samples, the fixed tie break),
  and the chains (not joined);
- **the overlaps inside one export that stay counted, not joined**: their sum first, then by export and kind
  (files, a file and an entry, entries), each split into "starts within 2 min, same family" (two files or two
  entries there are a chain; a file and an entry of one export are never joined) and "other overlap", from the
  primaries of the two workouts. Two workouts that are each in both exports overlap inside both: such a pair is
  counted once, on lines of their own ("both exports (each workout in both)"), so the lines add up to the
  rule's three `overlap_in_one_source_*` counts.

**Its facts are what the import stores** (`merge_entered.file_member`, used by both importers'
`merge_members`): a file's format is the one the loader reads the bytes as (`store.identify`, what the store
records), never the file's name (Strava's dry run now counts the files whose bytes are another format than
their name says); a file the engine refuses has none of the engine's facts (its stored row has none), a
distance that is not finite is none (as `processing` stores it); a `no_samples` Garmin file is not a member
(not stored); the entries are the ones that come in, the second link pass's included. A test imports the
made-up exports of every case (`build_combined_exports`) for real in either order, runs every job until none
is left, and compares the members fact by fact, the rule's summary and the whole merge section with the dry
run's (`test_training_merge_exports.py`).

**Memory**: both analyses are held at once; each keeps small facts per file, row and entry (no file's bytes,
messages or samples), about 0.2 MB for the made-up exports' 50 files, 26 rows and 34 entries, so a few MB at
the real scale (about 1,300 files, 890 rows, 528 entries). The peak is one reading at a time, as in the single
dry runs: a capped read reserves its cap before it knows the size (Garmin's `_read_all`, `read(MAX_INPUT_BYTES
+ 1)`, per activity file; `strava_csv`'s `read(MAX_CSV_BYTES + 1)` for `activities.csv`; both 64 MiB, let go at
once and never filled: tracemalloc's peak on the made-up exports, 67 MB, is that), then one file's decode;
nothing of it grows with the number of files.

**The real import of both** (part 4b: `import_both --import-for-real`; on the NAS `ops/import.sh both --strava N
--garmin M --import-for-real`, which takes a backup of the database first: `ops/README.md`). Ákos: both go in
together. `both.import_for_real` **checks both exports before the first write** (`both.refusals`: each
importer's own `refusal`, the same codes the dry run's line names; `BothRefused`, nothing written, of neither
export), then calls `strava.import_for_real`, then `garmin.import_for_real` (the order only decides which import
stores a file both hold). The command prints each one's counts, says when **nothing new** was written (a second
run finds every file by its content and every entry by its id: it writes nothing, a test captures the
statements), then **waits for the worker**: until no job of the athlete is `todo` or `doing` (one query for
both, so a job and the job it saves are never missed between), at most `--wait-minutes` (60), a line every 30 s,
and not while nothing has moved for 10 minutes (the worker is down). Then (`import_both.after_the_jobs`): the
files the engine refused and, apart, the files whose job failed (`internal_error`, which a plain recompute reads
again), the athlete's jobs that failed since the import began (the failed ones counted before it, taken off), the
merge's check (`audit_lines`, as `audit_text` prints it) and the jobs left (not started, running, and running with
no living worker: a `doing` job whose worker row is gone or silent for over a minute, which never ends), the stored
totals (the number of workouts and `stored_decision().summary()` in the dry run's own lines, "so far" while
provisional), a repair line when a file waits, a file's job failed or a count is above 0 (`To repair: ...` when no
job can still change that, else what to do if it stays), and a last line: **final** (nothing waits) or
**provisional** (with the command that prints it again: `trailden-web merge_audit`, on the NAS `ops/manage.sh
merge_audit`, which reads only). Final or provisional is decided as before (`jobs_left`); the dead-job count only
informs.

**Migrations 0011 and 0012** (part 4b): `RawFile.read_samples` and an index on `(athlete, read_start)`; the tier
columns made wide enough for `same_source_twice` and their CHECK constraints; the constraint "one entry per
workout and connection" dropped; then, in a transaction of its own (as 0010), `read_samples` filled from the
activity for every file that is its workout's primary. On an empty database, and on one with an athlete and no
workouts, the fill touches no row.

**Not built** (Ákos, 9 Dec: later, with the Garmin auto-sync): a review page, a stored "these are one / keep
apart", undo of an automatic join, joining what the fuzzy rule finds between the exports, a file and an entry of
one export. The dry run keeps counting them.

### Weight from Withings (session 1.9)

His weights: from his Withings scale, or typed in. The nights of his mat come with the same fetch: "Sleep from Withings", below. Code: `connectors/` (`form.py`, `withings.py`,
`withings_login.py`, `sealing.py`), `trailden_engine/weight.py`, and here `training/weight.py` (the store), `training/sealing.py` (its encryption), `training/withings_state.py` (the
connection, web side), `training/withings_sync.py` (the fetch, worker side), `withings_return.py`, `api/weight.py`, `api/withings.py`.
Setting it up on the NAS: `ops/README.md`, "Weight and sleep from Withings".

**What it builds on.** The API reference (`https://developer.withings.com/api-reference/`) and pages under
`https://developer.withings.com/developer-guide/v3/integration-guide/public-health-data-api/`, read on 26 Dec 2026:

| Fact | Page |
|---|---|
| He is sent to `https://account.withings.com/oauth2_user/authorize2`; `user.metrics` is the permission that holds weight; the code he comes back with lives **30 seconds**; `state` comes back | `get-access/oauth-authorization-url/` |
| Tokens at `https://wbsapi.withings.net/v2/oauth2`: the access token lives 3 hours, the refresh token a year; each renewal gives a new refresh token. **The old one stops working 8 hours later, or as soon as the new access token is used** | `get-access/access-and-refresh-tokens-no-recover/` |
| Token calls are signed: HMAC-SHA256 with the client secret over the values and a number for one use (`/v2/signature`), so the secret is never sent | `get-access/sign-your-requests/` |
| The list: `https://wbsapi.withings.net/measure`, `action=getmeas`; `lastupdate` gives what was created or changed since; `more` and `offset` when there is more; a weight is `value` times 10 to the power of `unit` | `data-api/fetch-data-example/`, reference |
| Whose a measurement is (`attrib`): 0 and 8 his, 7 confirmed by him, 2 typed in by him; 1 "may belong to other users", 4 typed in at sign-up ("may not be accurate"). `category` 1: real, 2: a goal | reference |
| "Every time a measure is created, updated or **deleted**, the corresponding measure group is **updated**" | reference |
| `status` in a 200 answer: 0 good; 100-102, 200, 401 authentication failed; 214, 277, 2553, 2555 unauthorized; some 150 numbers "Invalid params: check your **tokens** and your params"; 522 timeout; 601 too many; the others "an error occurred" | reference |
| `revoke` takes the permission back: every login this client id has for him | reference |
| `getdemoaccess` gives a login for a demo account with made-up data | reference |

**Not said there, and so not relied on:** what a list asked for without dates holds (we always ask with dates); whether a deleted weighing
leaves the list or stays as a group without a weight (both are read as deleted). **Still a guess until his first connect:** how a wrong
code or a dead refresh token is refused (any "invalid params" in the token calls counts as that), and that "no" on their page comes back
with `state` and without `code`. A wrong guess can't store a wrong weight: an answer of another shape is a `bad_response`, an entry that
can't be read is counted and left out, a weight whose `attrib` isn't one of his is counted and left out, and a status number we don't
know ends the fetch and is said in Settings (`withings_status`).

**What their terms of 13 October 2026 ask of us** (kept in the vault): data and login encrypted at rest (10.1, 10.2: "The encryption" below); no more asked for,
nor more often, than needed (8.14, 13.2: twice a day, and for last night when he looks for it in the morning); **nothing that comes from them may reach an AI model (11.2)**. So nothing he is ever asked to paste
holds any of it, counts and their status numbers included: not the status report, not a journal line (`codes.withings_failure`: our code and our
word for the step), not `withings_check` (only its line with FAILED in it).

**`trailden-web withings_check`** (on the NAS `ops/manage.sh withings_check`) tries the id, the secret, the signature, the list of weighings and the list of nights on the demo
account, before anything of his: nothing stored, no database. Its counts are for him; the one line that may be pasted has FAILED in it.

**Two permissions are asked for:** `user.metrics` (weight) and `user.activity`, which holds sleep. The answer's `scope` says what he gave: without `user.metrics` the
sign-in ends as `no_weight`; without `user.activity` the weights come and the nights don't.

**The sign-in.** "Connect Withings" (`POST withings/connect`) makes a random `state`, stores its hash with ten minutes to live, and
answers the address to send him to. He comes back to `/withings/return`, behind the login like every page: the `state` must be his, is taken
once whatever happens next, and the code is exchanged at once. Then he is sent on to `/settings?withings=<one fixed word>`, whatever goes
wrong (an error page would leave the code in the address bar). The return
address is `https://` + the first allowed host + `/withings/return`; development has none, so it says `no_return_address`.

**The login** (both tokens) is a file of the app user, `withings-login-<athlete>.json` in `TRAILDEN_STATE_DIR` (0600). Not in the database, whose
dumps are the backups, and in no backup. It is sealed as a whole (below). A renewed login is flushed to a second file and put in place in one step, and **used only
after that**: at every moment the disk holds a login that works. The file and the row carry the same random `mark`, new for every
connect, so a fetch that began before a disconnect can write neither weights nor a login. File lost: `login_lost`, he connects again;
nothing else is lost. A renewal begins the end of the old login, so the disk is tried out first (`login_not_saved`: Withings wasn't asked).
The five-minute look deletes a file that belongs to no connection (a dump from before the sign-in was restored).

**Disconnecting** forgets the login here and, when he says so, the scale's weights and the mat's nights, in one transaction. Only then is Withings asked to
take the permission back: one try, two calls of 5 seconds at most. `at_withings` in the answer: `told`, `not_told` (the page says how to do it
there) or `nothing` (there was no connection). Not done at "Connect again": it would end the new login too.

**The fetch** (`withings_sync`). `trailden.withings_look` looks every five minutes; a connection is due at 9 and at 21 on his clock, or after "Fetch now"
(`trailden.withings_fetch`). One at a time for an athlete: a database lock, which a killed worker gives back. It reads what changed since the last
good one (a day of overlap), then the whole list of the last 60 days, because a deleted weighing is only seen by being missing; at first,
once a week, while a weight waits for a second list or can't be opened, and when the 60 days lack too much (below) the whole history, by its dates. Weighings are matched by Withings' own id, so nothing
doubles, also when a job runs twice.

- **Only what is his:** measurements marked as his for sure; the doubtful ones (`doubtful`: perhaps somebody else in the house) and those marked
  otherwise (`others`) are counted and left out. So is what can't be read, or is outside 20 to 400 kg (`odd`): that entry alone, and a
  weight we have of it stays as it was.
- **Missing from a list is weak evidence.** A weight goes only when two complete lists, an hour or more apart, lack it (`missing_since`). An
  empty list deletes nothing and moves no mark ("changed since" stays where it was). Nor does a list that lacks more than two weights and
  more than half of ours. When the last 60 days lack that much, the whole history is read at once: three of five gone is odd, three of four
  hundred is a clean-up. When that isn't believable either, the fetch fails with `list_not_believed`, `not_believed` counts them, and the page
  says what to do if he deleted them himself. A list with an entry without an id tells nothing about what is missing.
- **A group without a weight** (`empty`, stored and shown nowhere) counts as not listed. One whose weight is there but can't be read (`odd`) counts
  as listed.
- **A try is on record as failed (`cut_off`) before its first request**, and put right when it ends. So a worker that is killed at the same
  point each time is said on the page, waits longer each time and becomes a problem after a day. A worker that is stopped (an update, a
  restart) is no failure: it hears of it after 5 seconds, ends the fetch after the call it waits for (`stopped`), and goes on 10 minutes
  later. One call takes 20 seconds at most, a renewal two; systemd waits 60 before it kills, which would be a `cut_off`.
- **Waits after a failure**, in the database: 1, 2, 4, 8, 16, 24 hours after a refusal (longer if Withings says so, a week at most); 1, 2, 4, 6
  hours when it can't be reached or one fetch takes more than 200 seconds; after a cut-off the first wait is 10 minutes. "Fetch now" may try
  at once, except after "too many requests".
- **A clock that was wrong once** can't stop it: a next fetch or a wait more than 8 days away counts as due, a moment of the future is as if
  there were none.
- **Another Withings account** can't be connected while weights or nights of the first one are kept.

**The encryption** (`trailden_connectors/sealing.py`, the login's file and the rows alike): AES-256-GCM with a random nonce for each value; the key is made (HKDF) from
`TRAILDEN_ENCRYPTION_KEY`. A sealed value begins with a version byte. **The place is bound into it** (the table or file, the athlete, the entry's id), so a value
that is changed, or copied to another row or another athlete, doesn't open: `CannotOpen`; no key: `NoKey`. Neither error says anything about the value. A weight is sealed as
four bytes of grams, so the length says nothing. Not encrypted, because rows are matched and ordered by them: the moment of a weighing and Withings' id of
it (`ScaleWeight`), the counts of a fetch and the sha256 of their number for him (`WithingsLink`).

- **What can't be opened is left out and counted** (`unreadable` in `GET weight` and `GET withings`): never a wrong value, never an error. Weight and Sleep say so, Settings says what to do,
  Home names Withings (`withings_failing`) and suggests nothing about that card. The next good fetch reads the whole history and writes those rows anew; with another
  key the login doesn't open either (`login_lost`), so he connects again first.
- **No key:** nothing is sent to Withings or stored (`no_storage_key`), and the login's file stays as it is.
- **What v0.7.0 stored in the clear** (rows with `source` "withings" in `BodyMeasurement`, and a login's file that is JSON) is sealed by `sealing.move_clear` and
  `LoginFile.seal_clear`, once and without doubling: a clear row of the same entry was written later, so it wins. Migration 0022 does it, and again the worker's five-minute look and every
  fetch, for a migration without a key and for a time in which v0.7.0 ran on the new tables (it can: 0021 only adds a table). Then the old table's file is written anew
  (`VACUUM FULL`) and its column's statistics are dropped, and again with every fetch of the whole history (once a week), for a time it was stopped, locked out or kept what an older
  snapshot could still see. Old bytes can stay for a while in PostgreSQL's own files (its write-ahead log, deleted rows of `pg_statistic`) and in free disk blocks. None of that is in a dump.
- 3,000 weights: the migration takes under a second; `GET home` and `GET weight` take some 15 to 25 ms more than before.

**The store.** `ScaleWeight`: one weighing of the scale, sealed, with its moment in UTC and Withings' id. `BodyMeasurement`: the ones he typed in, by their day. Kilograms to the gram. The day of a scale's
weight is worked out when it is read, in the home zone. A day has one weight: the one he typed in, else the scale's first of that day.
`WithingsLink`, one row per athlete: the state of the connection, no token. `trailden_engine.weight` makes the line: the average of the day and
the six before it, broken after 14 days without a weight; the changes compare the last day of the line with the day nearest to four weeks
(3 days either way) and to a year (14 days) before it.

**The API** (`GET` answers are for his page only; no answer holds a token or an id of Withings'):

| Call | What |
|---|---|
| `GET weight` | all days with their weight and the line, where the line begins again, what he typed in, both changes |
| `PUT weight/typed`, `DELETE weight/typed?day=` | one typed in (or corrected), one removed. 422 `day_refused` (after today, before 1970), `value_out_of_range`; 404 when there is none |
| `GET withings` | connected or not, how the last fetch went, how long it waits after a failure, how many of the scale's weights and the mat's nights are stored and how many can't be opened, whether sleep was refused, whether the two keys are there |
| `POST withings/connect`, `withings/run`, `withings/disconnect` | 409 with the reason: `no_key`, `no_storage_key`, `no_return_address`, `not_connected`, `running`, `waiting`, `too_soon`, `login_file` |

**A weight is a measured value: never in a log, a report or an error.** The status report has two lines: `withings: 12 min ago (ok)` (or
`off`, `never`) and `encryption_key: there` (or `missing`, which is the problem `encryption_key_missing`). A connection with no good fetch for a day is the problem
`withings_failing`, and so is one whose next fetch is a day overdue; `withings_state.failing(athlete_id, now)` says the same for one athlete, with one query (`withings_failing` in `GET home`: "Withings doesn't work").

**Tests:** `connectors/tests/test_withings.py`, `test_sealing.py`, `engine/tests/test_weight.py`, and in `tests/training/` `test_withings_sync.py`, `test_api_weight.py`,
`test_api_withings.py`, `test_withings_check.py`, `test_withings_sealed.py` (what is on the disk and in a dump, what can't be opened, the way over from v0.7.0), `test_withings_worker.py` (a real worker, stopped) and `test_withings_weeks.py` (weeks of faults, kills
and deletions: what is stored must be the truth), against a made-up Withings (`fake_withings.py`) that signs, pages, renews and refuses. The server's address is fixed in
the code: no setting or variable points the app at another one. `made_up_athlete` plans weights too.

### Sleep from Withings (session 2.8)

The nights of his Withings mat: how long, from when to when, the stages, wake-ups, heart rate, breathing. Same connection, same login, same fetch and same encryption as the weight
(above). Code: `trailden_engine/sleep.py` (what a night, a nap and "usual" are; pure), `connectors/.../withings.py` (`nights()`), and here `training/withings_nights.py` (what a fetch asks
for), `training/sleep.py` (the store), `training/sleep_page.py` (the page, Home's card, "is last night here"), `api/sleep.py`.

**What it builds on.** `POST https://wbsapi.withings.net/v2/sleep`, `action=getsummary`, needs `user.activity`; asked with `lastupdate` or with `startdateymd` and `enddateymd`, and with
`data_fields`: only the 15 numbers of `NIGHT_FIELDS`. **Not asked for:** their sleep score, and any index of breathing or apnea. Read strictly: a number outside what a person can have is left out,
not the night; an entry that can't be read is counted and left out alone; only a mat's nights count (`model` 32, `model_id` 60, 61 or 63, or none given), a watch's never.

**Not said clearly there, and what we do** (each works whichever way it is; `withings_check` says on the demo account which one it is):

| Open | The app |
|---|---|
| "A single call can span up to 7 days" | asks for the whole span once; an answer is believed to be whole only when it holds nights more than a week apart. Else, and when it is refused or not answered in time, week by week, 60 weeks in one fetch at most (fewer when the answers are slow or the worker is stopped), the rest ten minutes later (`nights_back_to`). Each week shares a day with the next. The first time it reads back to 2014 whatever is missing on the way, unless one question for all changes says that there is no night at all: about 790 questions, once. Later it stops half a year past the oldest night |
| Whether a deleted night is marked | reads it as deleted only by being missing from two complete lists, an hour or more apart, as with the weights (`weight.settle`) |
| `completed: false` | waits up to 12 hours for the finished night, then takes it as it is |
| `date` | isn't used: which day a night belongs to is ours |
| Whether an answer has pages | follows `more` and `offset` when they come |

**What one fetch reads:** what changed since the last good one (a day of overlap), then the last 60 days. The whole history at first, every four weeks (a deleted night older than 60 days goes then), and when something is
missing or can't be opened. Without a single night the history is looked for once a day, so a mat bought later is found. More than two nights and more than half missing: nothing is deleted
(`nights_not_believed`). **He left the second permission out** (Withings itself says that the list isn't allowed, the weights come, and no list of nights was ever answered over this connection): no failure; said on Sleep and in Settings
(`sleep_refused`), asked again after a week or with "Fetch now". **The nights alone fail** (refused later, no answer or one the app can't read, too many missing): the fetch has gone well, for the weights came with the
same login a moment before. They go on at their times; the nights are tried again after ten minutes, then each time after as long as they have failed so far, and at 9 and 21. A long history goes on at the week
that failed. Settings says why (`nights_result`); after a day Sleep, Home and the status report say it too (`withings_state.nights_fail`). Only "too many requests" holds up everything.

**When.** At 9 and at 21 on his clock (`withings_sync.SLOTS`; it was every 12 hours since the last one), whatever was fetched just before. And when he opens Sleep or Home between 4 and 21 on his clock, last night isn't here, and he slept on
the mat in the last 30 days (until 12 the page says that it may still come, then that none has come): the page sends `POST sleep/look`, and the server has the worker fetch, at most every 30 minutes (`withings_state.may_look`: from the last fetch or the last asking, whatever caused it; every 3 hours while the nights fail), and
never while a failure or Withings says to wait. Nothing else polls.

**The rules** (`trailden_engine.sleep`; our choices):

- a night belongs to the day he wakes up on, on the clock of the zone Withings gives with it (else his home zone's). So a trip or a change of the clocks moves nothing; lengths are Withings' own, never a difference of two clocks;
- parts of a night with 60 minutes or less between them are one: the time between counts as awake, and as getting up once more. Withings' wake-ups leave out getting up, so the page shows both, "Woke up in bed" and "Got up";
- a nap: under 3 hours asleep **and** over between 10:00 and midnight. Of what else is on a day the longest is its night, the rest is listed with the naps, as "Also slept" (`nap` false);
- **usual**: of the last 28 nights before it that have the number, none older than 90 days, at least 7: the middle half, from a quarter to three quarters. The page says "as usual" inside it, else how far from the middle one,
  as more, less, later or earlier. Nothing says good or bad.

**The line on what was unusual** (`trailden_engine.unusual`, whose text has the rule and why; `sleep_page.remark_of`): about the night shown on top of the page and on Home's card, not in the list nor on a
night's own view.

- **Three signs:** time asleep, heart rate, breathing. Compared with the same nights as "usual", at least 20 that have the number. So the difference it names is the one that stands beside the number.
- **Unusual:** beyond the edge that 5 in 100 of these nights pass on either side, and at least 30 minutes, 3 beats or 1 breath a minute from the middle one. Never a number the page shows inside its usual range.
- On made-up nights, time asleep and heart rate each come up on 8 to 10 mornings in 100 (11 when the nights hang together strongly), breathing on about 7, and on 3 to 5 when it comes in whole numbers. Any of the three: on about 1 in 4, or
  1 in 5 in whole numbers. So most mornings it says "Nothing unusual for you."
- **Hard days:** of the two days before the day he woke up on, those whose load (the page Fitness' own, every sport, `fitness_read.loads`) is in the top quarter of his training days of the 90 days before, with at least 10 such days. Only
  named when something was unusual; not while loads wait for the worker or an update. The line says what was there, not that one came from the other, and it is no medical reading.
- It is worked out as the page is read. Nothing of it is stored, logged, in `status` or in a command.

**The store.** `MatNight` (migration 0024), one row a time in bed as Withings lists it, naps and parts too: everything measured, both moments and the zone are sealed, each value as long as the next. In the clear: Withings'
id of it, the date (UTC) it ended on, `missing_since`. Nights, days, naps and "usual" are worked out when it is read, so a rule can change without a new fetch. Another source (session 2.9) becomes `Stay`s like these.
`WithingsLink` has seven more columns, all of which may be empty: `nights_until`, `nights_whole_at`, `nights_back_to`, `nights_refused_at`, `nights_account`, `nights_result`, `nights_failing_since`.

**v0.7.2 on this database** runs as before: it knows neither the table nor the columns, passes over a card "sleep" on Home, and leaves the nights alone. What it does meanwhile is put right by the next look of this release: nights
that were kept for a connection that is over or is another account's are deleted (`sleep.forget_strays`), and a connection newer than what is known of the nights reads all of them again.

**Disconnecting** keeps or deletes weights and nights together (`keep_weights` says both). Another Withings account can't be connected while either is kept.

| Call | What |
|---|---|
| `GET sleep` | is last night here (`now`: `here`, `waiting`, `none`, `never`, `first`, `refused`, `not_connected`; `look`: the page should ask), the last night with what is usual and what was unusual (`remark`: `far` null with fewer than `nights_needed` nights, empty when nothing was), 365 days of hours asleep and training load, the months; `machine`: the same days' hours with the mask on and events an hour (null: no night with it). 13 queries, one of them for `remark` |
| `GET sleep/month?month=` | its nights and naps, and in short the machine's nights, newest first. 422 `month_refused`. 4 queries |
| `GET sleep/night?day=` | one night, the mat's part and the machine's ("Nights with the ResMed machine", below). A day with neither is a 200 too. 422 `night_refused`. 6 queries |
| `POST sleep/look` | asks for last night, if it is time; answers `now` |

Five years of nights (1,840 times in bed, dev box): `GET sleep` 47 ms, a month 8 ms; Home as before within 10 ms. The line on what was unusual is one query more on each, about 3 ms. **A night is a measured value**: never in a log, a report or an error, and nothing of it goes to an AI model.

**Tests:** `engine/tests/test_sleep.py` and `test_unusual.py`, `connectors/tests/test_withings_sleep.py`, and in `tests/training/` `test_withings_nights.py` (both readings of the 7 days, pages, corrections, deletions, refusals, a fetch cut off, the
clock changes, what v0.7.2 leaves) and `test_api_sleep.py` (every situation, queries, planted values in logs, errors and a dump, the migration both ways). The made-up Withings has a mat too (`fake_withings.py`, `Bed`).

### Health: the heart health score

The page "Health": a score from 0 to 100 out of eight parts, now and 365 days before, and next to it the number of the page Fitness. The two are never added up. The recipe is the American Heart
Association's "Life's Essential 8" (`trailden_engine/heart_score.py`, whose text has the sources and every limit). Here: `training/health_values.py` (the shapes he can type in, what is refused, and their layout before they
are sealed), `training/health.py` (the store), `training/health_page.py` (the page), `api/health.py`.

- **No total unless all eight parts are there.** What is missing is said for each part, and it is never nought points.
- **The points follow the value as shown:** the server rounds once (halves up), takes the points from that and sends that. Cholesterol in mmol/l is turned into mg/dl (times 38.67) and not rounded before it is
  compared, so 3.36 is still under 130; HbA1c in mmol/mol has whole limits of its own (39, 48, 53, 64, 75, 86).
- **Activity**: the moving time of every workout that counts, the mean of the last twelve full weeks. Under 8 known weeks there is no value. **A week is known** when it isn't before his first workout (nor the week of it,
  unless that was a Monday), and something reached past its end: a complete run of the Garmin sync on a later day, or a workout of its Sunday or later. An unknown week is named and left out, and so is one with
  a workout that waits for the worker. Not seen: a gap between the end of an old import and the day the sync first looked back to; it counts as weeks without training.
- **Sleep**: the mean time asleep of the mat's nights of the last 84 days, 20 at least. **Weight**: the smoothed weight of the newest day that has one, 90 days old at most, and the height.
- **What he types in** (`HealthEntry`: height, blood pressure, cholesterol, HbA1c, smoking, 16 questions on food): a row each, with the day it was measured; a new one never takes the place of an older one. The newest up to the
  day asked about counts, for 24 months (from 12 on the page asks for a newer one); of two for one day the one typed in later. The newest height counts for every day, also a year ago. The same value for the same day is stored once, so
  a Save pressed twice does no harm.
- **Encrypted** as the weights are (above, "The encryption"), with the kind, the day and a random number of the row bound in, and every value of a kind as long as the next. In the clear: the kind, the day, when it was
  typed in. **There is no other copy**: with the key lost he types them in again. One that can't be opened is there and says so (`readable` false, state `unreadable`); no older one stands in for it.
- **Nothing of it is in a log, a refusal, the status report or any command**, not even how many there are (`test_no_value_is_in_a_dump_a_log_a_refusal_or_a_report`).

| | |
|---|---|
| `GET health` | `today`, `can_store` (false: no key), `now` and `year_ago` (each `day`, `total` or null, `parts_there`, `activity`, `sleep`, `weight` and the five `typed`, with their `points` and states), `entries` (all he typed in), `fitness` (`today`, `four_weeks_ago`, `building_up`, `pending`, `outdated`) |
| `POST health/entries` | the `day` and exactly one of `height`, `blood_pressure`, `cholesterol`, `blood_sugar`, `smoking`, `food`. 422 with the field: `value_out_of_range`, `value_not_whole`, `lower_not_under_upper`, `hdl_not_under_total`, `total_and_hdl_or_non_hdl`, `stopped_refused`, `answers_refused`, `day_refused` (after today, before 1970); 409 `no_storage_key` |
| `DELETE health/entries/{entry_id}` | one removed, for good. 404 when he has none such |

Migration 0025 adds the one table, so v0.9.2 runs on the newer database. Going back to 0024 deletes what he typed in, and no fetch brings it back.

**Tests:** `engine/tests/test_heart_score.py` (every limit on both sides, through the rounding) and `tests/training/test_api_health.py`.

### Progress: "am I getting better?" (batch 6)

The page "Progress" and Home's lines of it. The maths and nearly all sentences are the engine's
(`engine/README.md`, "Progress"); this is what is stored, when it is made, and who may see what.

**What is stored** (migration 0019, `training/progress.py`):

| Where | What |
|---|---|
| `ActivityProgress` | one row per workout with a file: what of it can be compared, or why nothing (`ActivityMarkers.to_dict()`), the settings version, the sport it was made for. Written with the curves: at an upload, an import, a sync, a change of sport, a merge, a recompute. A workout the engine refuses here has a row that says so. Deleted with its workout by the database itself, so the release before this one can still delete workouts |
| `RawFile.sensor_word`, `meter_word` | a word for the watch or strap and one for the power meter: hashes, only to tell "another one". Empty `sensor_word`: the file was not looked at yet |
| `RawFile.look_tries`, `look_failed_at` | how often this file could not be read once more, and when last. After three times it counts as without a value |
| `SourceRecord.e_bike` | Strava's list calls the ride an e-bike ride (its file often says "cycling"). It counts as training, and nothing of it is compared. A list imported before this release is put right by the next import of it |
| the streams file | a fifth column in the stored pool lengths: the stroke. Files with four columns are read as before |
| `ProgressAnswers` | one row per athlete: the answers, ready to show, with what they were made from |
| `ProgressDue` | one row per athlete while his answers are due: since when. Written before they are worked out and taken away with them, so work that dies leaves it behind |

**The one read of the old files** (`progress.read_missing`): each workout without a row
has its primary file read once more, for the words, the strokes and the row; the same read brings the resting heart
rate when that is missing too. No number of any other page changes and no page says "outdated" meanwhile. **While a file is left there is
no answer at all**, on the page and on Home: half the files could say something else. Cost: about 0.12 s a file of 1.2 hours on the dev box.

How it goes on (`training/old_files.py`; the resting heart rate's read has the same rules and shares the minute):

- **A minute at a time.** The update's recompute saves the job `trailden.read_old_files`. It reads for a minute, saves itself
  again and ends, behind every other job: the heartbeat, uploads and syncs get their turn, and no page says "Stuck". Each
  file is written on its own, so a run that is cut off (even with `kill -9`) goes on where it was. The job follows itself only
  when it made headway (`old_files.headway`: the tries that are left, which no clock can move). `trailden-web recompute`
  reads without a pause and ends its line in `watch_values=N progress=N`, and in `left=N` when files are left.
- **One file the disk won't give or take is skipped**, with a code in the log, and the others are read. The look of every hour
  tries it again (`trailden.progress_look` saves the job when a file is due). **After three tries, at most one an hour, it is given up**: it counts as
  without a value, the page has its answers, and `progress_check` counts it. `recompute --all` still reads it, and a
  file that is read gets its tries back. The try is noted before the read, so a file that kills the worker is given up too, and files that
  failed come last. (So after a kill the file that was in hand waits for the next look.) A swim whose file was given up
  before its strokes were known is not compared (`not_read`): "the files don't name the stroke" would be untrue.
- **A disk that doesn't work is no file's fault.** After every failure the go asks the disk itself: does one of the files
  read before come (the last three, and twelve spread over all years), and can 2 MB be written beside it, where the streams go? When none
  does, it stops, no file loses a try, and the next look goes on.

**The answers are kept, not made for each page**: twelve years of his rhythm (some 800 workouts) take 1.6 s on the dev
box, most of it the check of the ranges on his own past. That check grows with the square of the workouts of a sport:
900 workouts took 2.4 s and 153 MB, 3,000 took 21 s and 870 MB (so perhaps 80 s on the NAS, which has 4 GB). Someone
with more than that needs a check on part of the past; nobody has yet. `progress.refresh` makes them, after every fitness job and once an hour
(`trailden.progress_look`), and only when something they rest on changed: a hash over the counted workouts, the settings and the
engine (a look that finds nothing new: 14 ms). They are told **as of Monday 0:00 in his home zone**, so a word can't
flicker between two visits, and "held for four weeks" is asked four times; a workout of this week shows next Monday. A page
asked in between shows the older answers and says so: `state: updating` when something changed, `new_week` when only
a new Monday came.

**Answers that don't come** (the work fails, or files can't be read, for more than a day: `progress.FAILING_AFTER`): the page
says so (`failing`), and Status has the line `progress_answers` (`up to date`, or `due for N h`) and the problem
`progress_failing`. The older answers stay where there are some.

**A sport gets words only when the engine's check of the ranges on his own past says they fit** (`ranges_fit`; nobody
sets it by hand). Otherwise the page shows its line, no comparison, and says why. The ranges are checked on the workouts the line follows (one pool length, one power meter), not on others. Home has a sport only when it has a word now.

| Call | Answers |
|---|---|
| `GET progress` | how far the files are read, how fresh the answers are, and per sport: a sentence, the line (every two weeks, in per cent against its last day), the comparisons with range and reasons (a workout by its id), what the numbers can't see; the sports with too few workouts |

**`trailden-web progress_check`** (`training/progress_check.py`) prints the engine's back-test on the very rows the answers are
made from, how many workouts of each sport can be compared and why the others can't, and one plain line per sport. Counts,
shares and fixed words: safe to paste. It writes nothing. For him: `ops/README.md`, "Checking the progress answers".

**Private**: the two words, a pace, a change and a day are never in a log line, an error or that report
(`test_training_progress.py`, `test_api_progress.py`).

**Back to the release before** (a rollback of the code): its pages work on the new database, and it writes files without
knowing the new columns. Only the pool swims read since
have streams files with five columns, which it refuses to read; its own `recompute --all` writes them anew.

### Routes done again: the count

**`trailden-web route_check`** (`training/route_check.py`) counts the routes done 2, 3, 5 and 10 times or more, per sport
and for three rules. The rule is the engine's (`engine/README.md`, "The same route again"). It exists to decide whether a page
is worth building, so there is **no table, no API and no page**. For him: `ops/README.md`, "Counting your repeated routes".

- **What is in it:** outdoor workouts with a stored line, of the sport he gave them (else the file's): run, ride, walk and hike. Not
  "Not training" (`is_training()`), not an e-bike ride (by its file or by Strava's list, as on Progress; counted apart), not "Other" (counted apart).
- **It reads only.** One transaction, read-only in the database itself when it is the outermost one, over before the comparing
  starts: no write, no lock, no job, no file. The same number of queries for any number of workouts (a test).
- **What is owed** is the route readers' own rule: no line and a recompute waits or runs (on their way), no line and none
  (missing), a line of another version or another sport (`routes.outdated_route`; it is still compared).
- **Private:** counts and fixed words. A line that can't be read is counted and logged by its exception's class name only;
  any other failure is `route_check: failed: internal_error (cause <class>)`. `test_training_route_check.py` looks
  for every stored position, for days, lengths and names in what it prints and logs, and prints the same life at
  another time: the same text.
- **Cost:** 3,000 lines (1,500 runs, 1,000 rides of 30 to 100 km, 500 hikes): 50 to 60 s and 300 MB on the dev box, all six counts of
  three sports. The NAS is about four times slower (an estimate, as for Progress): perhaps four minutes.

### Nights with the ResMed machine

`trailden-web import_card FOLDER (--dry-run | --import-for-real) [--number N] [--athlete-id N]` reads an unpacked card (on the
NAS: `ops/import.sh card N ...`, `ops/README.md`, "The nights of the ResMed card"). The engine reads the card
(`engine/README.md`, "The nights of a card"); `importers/card.py` makes the report, `nights.py` stores the nights and reads them.
The page "Sleep" shows them, beside the mat's or alone.

**A row** (`MachineNight`): the day he woke up; when the mask went on first (UTC); how long it was on (seconds); how many apneas
and hypopneas; whether the night is whole; the machine's own minutes of use, events per hour and leak (median and 95 %, in
litres a minute), each empty when it isn't on the card; and two JSON columns, in seconds that really passed since the start: the uses
(`[[start, length], ...]`) and the events by kind (`{"hypopnea": [[at, length], ...]}`; `at` is the event's **end**, as the machine writes it:
`resmed.event_start_s` says when it began). `per_hour` is worked out, and None for a
night that isn't whole. One table and no table of events: nobody asks for an event without its night, and a year of nights is
340 rows and about 0.4 MB.

- `nights.between(athlete, first, last)`: a span in one query, without the events (a year: 5 ms).
- `nights.whole_between(athlete, first, last)`: the same with the events, for what is usual by kind (90 days).
- `nights.in_short(athlete)`: every night in a few numbers, one query.
- `nights.night_of(athlete, day)`: one night, whole, in one query.

**One night's own view** (`GET sleep/night`, `training/night_page.py`): the mat's part as "last night" has it, the machine's numbers, each
with what was usual of the machine's own nights (`engine.sleep.usual_numbers`: the mat's rule), and one time line for both.

- **The line** counts seconds that really passed, from a quarter of an hour at or before the first moment. Its hours come with it, read from the clock of the place he slept at, so
  the browser does no time arithmetic and a night of nine clock hours in October is drawn right.
- It holds the mat's night (without one: the machine's longest use), every use with three hours or less to that or to the next one, and any use that falls in between. A use far from that is in `apart`: named, counted, not
  drawn. So with a nap in the mask and none at night the line is the time in bed alone, `mask` is empty and nothing says how far the two are apart. An event between the line's ends is on it; any other belongs to the use nearest to it (a recording counts in whole
  minutes, so one of its last seconds lies just after it). `at_s` is null for an event of a use in `apart`, and for one over three hours from the line (its recording is lost). A line has a full hour on it, however short the nap.
- **An event** goes from its start to its end. In `apart` its `at_s` is null.
- **Not whole:** `per_hour` is null, by kind too, and such a night isn't in what is usual of them. `machine_per_hour` is the machine's own number.
- **Recordings missing** (not whole, and ours hold over ten minutes less than the machine's own time): `use_s` is the machine's own here, in the list, the chart and what is usual (`MachineNight.mask_s`); `read_s` says how
  much of it was read; `put_on`, `on_after_s` and `off_before_s` are null.
- **`overlap`**: two recordings lie over each other by more than a minute, so the machine's clock was set in between. The hours count both, as the machine does; the page says that the times of one are off.
- **A nap with the mask this afternoon** is the machine's night of tomorrow (its day goes from noon to noon): the page and the months have it from tomorrow on. When the card was copied before that night, the nap is all of it: `before_the_night`, said on its page.
- **`on_after_s`, `off_before_s`**: how far the two are from each other. No word on which is right. **Nobody knows whether the machine's clock is right**: this is where he sees it.

Five years of nights with 60 events each (dev box): the night 20 ms, `GET sleep` under 0.1 s. Tests: `test_api_night.py`.

**A card only adds** (`nights.decide`). A stored night is replaced when the card knows at least as much of it in every way and
more in one: use, each kind of event, being whole, the machine's numbers; and when it isn't whole and the card's is, about as long. The same: not a byte is written. Less, or more of one thing and
less of another: it stays, and is counted. A night that isn't on the card stays. A card is stored in one transaction, under the athlete's
lock. The times are worked out once, in the home zone of that day: changing the home zone later doesn't move stored nights.

**The report** (`importers/card.py`) holds counts of nights and fixed words. Tests give it very different lives with the machine (long and
short nights, few and many events, up often or never, nights without it) and hold that the reports are the same. It is made
before the import is committed: when it fails, nothing is stored.

**Not encrypted**, unlike what Withings sends: that is a promise about their data. It is therapy data all the same: no day,
time or value of it in a log line, an error or a report (`test_training_card_import.py`).

**Back to the release before:** migration 0023 adds one table and changes no other, so v0.7.1 runs on it. Migrating back drops the
nights; the next import of the card brings those back that it still holds.

### The made-up athlete

`trailden-web made_up_athlete` creates one made-up athlete (`made-up-athlete@example.invalid`), types in
its thresholds (not suggestions), builds a year of workouts with the engine's `testing/synth.py` and stores
them through the real store path, then runs the real jobs (a worker that stops when the queue is empty). Home shows
three cards, running, the weight and the sleep. Its nights on the mat (`madeup.plan_nights`) are irregular, with some missing, naps, nights in two parts, and none in the first tenth of the span or on a
summer holiday.
It has nights with a breathing machine too, written as a card and imported; where there is a night on the mat, the mask goes on and comes off within half an hour of it.
Deterministic from `--seed` (default 1); `--start` (default 2025-12-01, a Monday) and `--days` (default 365).
The weekly pattern: Monday rest; intervals on Tuesday (FIT); an indoor ride with power on Wednesday (FIT, no
GPS); hills (GPX) or an easy run (FIT) on Thursday; a pool swim (FIT) every other Friday; a long ride with
power (FIT) or without (TCX, some gzipped) on Saturday; a hike (GPX, gzipped) every fourth Sunday, else a long
run. An easy block (30 to 45 % of the days) and a hard block (60 to 80 %); after the hard block a higher FTP is
typed in. Its home is Budapest (the default home zone): the watch's FIT files carry Budapest's offset, the
indoor rides (an app) and GPX and TCX files none. **A trip** of nine days from 10 % of the span on is in New
York: the watch's files there carry UTC-5, and its runs start at 23:15 local, so their day is the day before
in UTC and in Budapest. Two single workouts, placed by share of the span too (so the browser check's 84 days
have them): the first long run from 20 % on ends with **a car drive** home (the run is the first half of a loop,
a car brings the athlete round the other half with the watch still running: the cleaning cuts it, the map draws
it dimmed, beside the run, not under it), and the
first Wednesday from 50 % on is **a virtual ride** (an app's ride with positions in its own world: a route,
indoors, never on the heatmap); `madeup.car_drive_day` and `virtual_ride_day` say which days, and
`PlannedWorkout.variant` marks them. A year is 286 workouts (143 runs, 104 rides, 26 swims, 13 hikes), about
110 MB, about 70 s on the dev box (68 s before the routes had shapes). It ends with its fitness rows, its best
efforts, its records and its route lines in place: the worker runs the one fitness job and the one records job
after the files. **Its routes** are `synth.py`'s courses (step 7b), drawn from a random generator of their own
for each day, so the lengths, paces and starts stay what they were: loops and out-and-backs from a made-up
home, the hikes on paths in the hills, the trip's workouts at a made-up park there
(its loops as laps of the park), the virtual ride as laps in its world. A year has 209 lines (190 from home,
13 from the trailheads, 5 at the park, the virtual ride); the indoor rides and the pool swims have no route.
**The hikes' paths** (`madeup_trails.py`; loops round one point looked like a flower, and like a fault of the heatmap):
four trailheads, each with one path to a fork, two paths on from there and a round over a top. They are drawn by a rule from
the seed, in real metres, so hikes from one trailhead walk on the same ground and then part; some go there and back,
some round. The climb fits the ground: up to the farthest place, flat round it, and down as many metres.
The places were picked to be nobody's address (home in open country, the trailheads in the high mountains,
the park inside a large public park in New York, the virtual world in open sea), without a map at hand.
**Routes on real roads** (heatmap round 3): `--routes FILE` lays the runs and the rides from home (the car drive's
too) on routes from a file, so that a heatmap looks like one. The file is a JSON list of routes, each a list of at least two
`[longitude, latitude]` points. A workout takes a route within 15 % of its planned length, or one of the eight
nearest when fewer fit (a random generator of its own; each route once until all are used; a loop that is in the file many
times is taken often, as a habit is), so its length and its time become the route's; a route that doesn't come back to its
start is run out and back. The trip, the hikes and the virtual ride keep their made-up places. The file is
read and checked before anything is made; a bad one is refused with a sentence that names no place. **No such
file is in the repo and none goes in**: routes made from OpenStreetMap stay outside. Without the option nothing changes.
**Workouts entered by hand** (importer part 2, `madeup.plan_entered`, a random generator of its own so the files
stay what they were): every Monday, through the real path of a source's list (`entered.create`, connection
`made_up`): a gym session with a rating in even weeks, a walk without one (a distance, some climbing) in the weeks
after them, a circuit with a rating and no distance in the weeks before. A year has 53 (27 gym sessions, 13 walks,
13 circuits); the command prints how many (`entered=N`).
**Two motorboat trips** (`madeup.plan_boats`, a list of their own so the files stay what they were): "Other", with
positions and no heart rate. The command marks the first "Not training"; the second is left as he would find it. A span
of 40 days or more has both.
**Years for the page "Progress"** (`madeup.plan_years`, only with `--progress-years N`): N years up to the last day of short
swims, rides, hikes and five runs, with one true change: the swims 12 % faster in the last 240 days. A break of 220 days
without a swim, and a new power meter 200 days before the end. Three years are some 440 files and take about 45 s.
**His resting heart rate** (batch 5): the watch's FIT files carry one, from about 56 down to 50 by the end of the hard
block, with a bad night's ten too high now and then (a generator of its own). He types none in, so the thresholds page
shows the guess of 60 and the suggestion that takes its place.

It refuses: unless the settings allow made-up data (`TRAILDEN_MADE_UP_DATA_ALLOWED`, only in
`settings_dev`), and always under the production settings or with the production data folder; an email outside
`example.invalid`; and a second run (the athlete exists: nothing is changed; delete the development database to
start again).

### Tests of this part

In `tests/training/` (a conftest gives each test its own data folder): store to activity for FIT, GPX and TCX
(in the test's transaction, and once through a real worker); duplicates; refused files; a rollback leaves no
file, row or job; the sweep; thresholds typed in and accepted recompute exactly the activities from their
`valid_from` on; the same input gives the same rows; every jsonb column is plain JSON and gives back the
engine's results (equal to a fresh read of the file); the threshold tables round-trip exactly; a second
athlete's rows never show up, and the database refuses a row that mixes two athletes; the version recompute
and its idempotence; the RPE and the sport override of an edit; the made-up athlete on three weeks; no planted
marker reaches a log (also through an unexpected failure at the real place, a rename on a full disk; the
planted markers include an offset and a home zone, and job arguments are checked to be ids only); the day of
workouts near midnight, abroad, around the start of summer time and after a change of home zone
(`test_training_days.py`); a zone loads without the system's zone files; a full disk or a missing data
folder is not a refused file; unreadable streams are read again from the raw file; nothing is written outside
the data folder (Python audit hooks). Together about 16 s, and the day tests about 5 s more. No test of these runs
two workers at once: their locks are proven by design (the merge's test of twins, below, does run two).

The fitness rows (`test_training_fitness.py`, `test_training_fitness_read.py`, about 12 s): after every kind of
change (an import, a later, an earlier and a middle workout, a threshold change with a workout on a trip west,
an RPE edit, a sport override that ends a sport and one that brings it back, a version recompute that moves a
workout's day, a load row removed for unreadable streams, also the last workout's, a home-zone change, other
settings, rows of another engine version, loads without rows) the stored rows equal a full run from scratch
over the stored loads, made independently from each load row's jsonb, to the last bit; each test also checks
whether the job went on from a stored day or ran everything, and that a continued job left the rows before its
day untouched. An import saves one fitness job; a real worker runs it after the files; a failed job's mark gets
a job again; one athlete's rows never touch another's. Reading: the rest days up to today equal a full run up to
today and nothing is written; settled and "not enough fitness"; pending and outdated; today in the home zone;
contributions add up to the stored value and name the activities. Eleven wrong changes to the code (a missing
mark, the UTC date instead of the local day, always a full run, no check of a sport's last load ...) each fail
them, except one guard that a second one covers. The leak test plants a second home zone, the mark's day and
the stored numbers.

A sport's usual level and the form chart's API (step 7c: `test_training_fitness_usual.py`,
`test_api_fitness.py`, about 12 s, on a season planted by `training_helpers.plant_loads`: workouts with a load
row only, the rows worked out by the real `fitness.recompute_from`): the chart's levels equal the engine's
`usual_slow` over the rows `series` reads, `==`, every code too, for every sport, from four kinds of first day;
a range past today or before the history; outdated rows, a missing fitness, an engine refusal (the level goes,
the chart stays); the same few queries; a day explained adds up (the listed shares, the others and what is
carried are the number) and names its workouts; the API is the reader's, every parameter bounded, today from
the clock, pending and outdated said, another athlete's rows never shown, no day in a log or an error. The fix
round after the review of 7c: whether a day's workouts add up (an RPE edit and a new workout before the
worker runs: not, and pending; after it: they do; rows made under other time constants: not, and outdated;
ten made-up years checked once by hand: within about 2e-15), `form_floor`, a day after today answered (a trip
east), and stored values no longer known (a scope, a form's reason, a load's or a share's sport) left out and
logged, never a 500, the rest days too.

The records page (step 7c: `test_training_records_page.py`, `test_api_records.py`, about 13 s): every family's
records at once equal `family_records` of each, all-time and by year; which families have records of which
years (a retired entry not listed); "new" by `new_entries`' rule; the last weeks, months and years (a month's
ends, the calendar's first day); the API is the reader's for all four calls, every period of the totals
listed (an empty one as zeros, every planted workout counted once), every parameter bounded and never echoed
or logged, pending and outdated said by every call, another athlete's rows never shown, the queries counted;
the week after today's listed when a trip east dates a workout there (C2); a sport no longer known left out and
logged (C3).

His word on a workout's records (swim records fix, part 2: `test_training_records_choice.py`,
`test_training_records_check.py`, `test_api_records_check.py`, and in `test_training_merge.py`,
`test_training_swim_check.py`, `test_training_leaks.py`): the three words and the database's default; migration
0014 down and up; the edit form keeps the word; the switch (what marks the records and what not, no streams
read, the same word writes nothing, another athlete's workout); a left-out workout in no record, "longest"
included, and in every total and streak, with workouts without an edit row kept; every workout left out is not
"outdated" at every update; the merge never deletes a row whose only edit is the word; the check's reasons on a
made-up season (old pool swims, a lengths swim, runs that are never checked), each record's own, a longest time
with none; a lengths swim with rests against a watch swim on its race clock, both ways, and with no race clock;
a watch swim second or third listed for those places (the review's hidden holder: once it is left out, the far
ahead holder is listed); the check while a holder or a second deleted by the merge waits for the records job; a
workout entered by hand refused a word; a home-zone change leaves a left-out workout out; "fine" and "left out"
taken off at once, the next holder checked, its few queries, one athlete's; "far ahead" on each kind of record; the calls, their refusals, the 409
when busy, the contract; the swim check leaves a left-out swim out of the best times and counts it.

The heatmap (step 7c: `test_api_heatmap.py`, a few seconds, on route rows planted as
`test_training_display_read.py` plants them): one year equal to the reader's for that year (local days: New
Year's Eve abroad, already the next year in UTC, counts in its own year, and the home zone decides without an
offset); never an indoor workout, a workout that is only a cut stretch, or a car drive's cut segment; one sport;
no box (S1: a box sent is ignored, the answer the whole world's, none of its numbers in the answer or a log;
the contract names `year` and `sport` only); every parameter bounded, no value sent in the answer or the log;
points to 5 decimals; `pending`, `missing` and `outdated` as the route's, of the year asked (S4: New Year's Eve
abroad counts in its own year); a line of a sport no longer known left out and logged (C3); the cap keeping
the newest lines; another athlete's lines never shown; the queries (at most 4, none naming `detail`). Heatmap
round 2: no year is every year (the whole history's lines and flags, at most 3 queries).

The heatmap's detailed lines (heatmap round 2: `test_training_heatmap_detail.py` and `test_api_heatmap_detail.py`,
a few seconds, on made-up lines at sea): a line clipped in parts of stored points (in, out, back in; a piece
across the box with both ends outside kept), the clip against a plain rule of its own on random wandering lines
past 180 and boxes a turn away; outdoor training lines of the sport and the local days asked only; newest first
under both caps; the one query that reads `detail` run again and its rows counted (only workouts whose box meets),
one query or two with days; the overview reader still never naming `detail`. The call: the reader's answer for
the box grown by the margin (also near the pole), the box never in the URL (a GET is a 405, a query string
changes nothing), every refusal at its field with its code and no value sent in the answer or the log (marked
numbers), no position logged, both caps, a sport no longer known left out and logged, another athlete's lines
never shown, the queries (at most 3, one naming `detail`), the contract (a POST, its box in the body, nothing in
the URL) and the limits against the page's widest map.

The records (`test_training_records.py`, `test_training_records_read.py`, about 17 s): after every kind of
change (an import, older history, a deleted activity and its re-import, a best-efforts row removed, a sport
override and back, a home-zone change across New Year, other record settings, entries of another engine
version, rows stored before this step and filled in by the update) the stored entries equal a fresh
`records_of` over the stored rows, made independently from each row's jsonb, and every key keeps its
first-found time. A pass with nothing changed writes nothing; a version recompute with a pass halfway never
makes an entry come back as new; a year of history announces nothing and yesterday's workout does. Reading:
the records, an activity's badges, the new entries, and streaks and totals equal to the engine's over the full
rows (weeks, months and years at their ends, a trip west, a workout without a load row). The stored best
efforts equal stage A on a fresh read of the file (`test_training_roundtrip.py`).

Home (`test_api_home.py`, `test_training_home_read.py`): every part against the page it comes from, to the digit; the
usual week by hand (the same weekday, weeks off, the first partial week, too few weeks); a trip east, workouts without
numbers, an empty app; the record before each new one; nothing of it in a log; its queries counted.

The thresholds page (`test_api_thresholds.py`): what is in force and where it came from; a value typed for a day in the
home zone and for all past workouts; every refusal, with nothing stored; accepting one, and a threshold heart rate with
its max; "Not now" in both lists; a removal, only of the value he saw, and the max that stays; a workout without a file
at the same instant as one with a file; a recompute that was cut off, finished by an update or the next change; the swims' load moves with a critical swim speed;
two changes in a row, and one during a recompute, end as a full recompute would; a busy lock; another athlete; the
query counts; no value and no day in a log (also `test_training_leaks.py`).

The route lines (`test_training_routes.py`, `test_training_display_read.py`, about 10 s): one row per workout
(FIT, GPX and TCX runs, a ride, a run with a car drive, a virtual ride, an indoor ride, a pool swim, strength),
equal to the engine's on a fresh read of the file, also after a sport override and back; a threshold recompute
leaves them; missing rows, another engine version, other settings and another sport are stale, and `recompute
--defer` fills them in; a refused route leaves the workout and is tried again. Reading: pending, no route and a
line (the cut segment's kind, the box, indoor, outdated); the heatmap's boxes against a plain rule of its own
on 300 random boxes past ±180, the cut and indoor rules, sport and local days, pending and outdated (and of the
days asked only: a line missing in one year marks no other, a workout's year its local day's; review of 7c, S4); the
heatmap's SQL never names `detail` and it runs under a database role without that column; the chart equal to
the engine's, zoomed, with an override, without its streams file; query counts, taken as numbers (a failed
`django_assert_num_queries` would print the box); a failed assert on two results prints counts. Twenty wrong
changes to the code (a plain overlap of longitudes, cut segments or indoor workouts drawn, the detail read, the
UTC date instead of the local day, no override for the chart or the line, the line written on a threshold
recompute, a sport change not stale, the old line kept after a refusal, a half-empty box let through, the
engine's default `repr`, the dataclass's own `==` ...) each fail them, but one: a missing route row is stale
through the other rules too.

The merge (`test_training_merge.py`, `test_training_merge_exports.py`, about 40 s): the rule alone (each
tier, the tolerance at its edge, a key without one of its parts, three files on one key in every order, a
placeholder serial, the ranks, a refused copy, the simple pair and a second candidate, everything that is
counted, the same answer for any order of the facts). In the database: the same recording from two sources in
both orders and with shuffled jobs; an edit that survives Garmin's copy becoming the primary; Strava's name on
a workout Garmin is the primary of; three files on one key in all six orders, twice; a placeholder serial and
time; a refused Garmin copy, and a later engine that reads it; a recompute of a secondary that writes nothing
of the workout; a primary change that marks both days; a recompute that refuses the primary, a secondary, and
a workout's only file; every file of a workout refused, in either order (the same end); a reread lost after
a split, and one of a new primary, put right by a plain recompute (and by `--all`); a holder of the athlete's
lock adding an origin to a file a worker holds (no deadlock), and a refused file waiting for the athlete's lock
(two connections each); the sweep and the old primary's streams; a duplicate from another source; an importer's
settle step (its job saved with the origin); two workouts that exist and are one by the rule (made one, by a
plain recompute too; the row with his edit kept; two edited rows left and counted); the database's own rules (exactly
one primary, also when a transaction ends without one; the tier codes); **two workers' threads on twins** (it fails when the athlete's lock is taken
after the lookup); the simple pair in both orders with an edit, a start that moves the day, two candidates in
either order and a later one; the migrations on rows as they were before. On the made-up exports: ten orders
of the two imports and their jobs (shuffled, imported twice and three times) end in the same state, and a
further import of both writes nothing; what the merge makes of them (23 workouts of 27 records); the rule over
the two folders alone against the stored rows, on the combined dry run's exports (`build_combined_exports`: 53
workouts), in either order of the two imports, every job run until none is left: the members fact by fact, the
rule's summary, the whole merge section, the workouts file by file, and Garmin's links (both passes) as stored.

The same workout twice in one export (part 4b, in the same files): the rule alone (two files of one export
at 2 minutes and a second past it, another family, times that don't meet, another export; a FIT over a GPX, more
samples, the tie break on the facts whatever the handles; a workout of the stronger tiers taking one export's
second copy; a chain in every order, across the exports, with its stronger joins kept; a file and an entry of one
export counted; two entries of one list). In the database, **in every order of storing, with the jobs after each
file and shuffled at the end**: a FIT and a GPX of one export (one workout, the FIT shows; two workouts when they
are in two exports), two FIT files with other sample counts, an edit that survives the second copy becoming the
primary, a chain of three (three workouts), **a file read last that connects two workouts that exist** (made
one), a source noted later that makes two workouts one (by the settle job, and by a plain recompute when that job
is lost), three files on one key (one workout now) and a file 200 s off its key (the split, as before); a
workout entered twice in one list, with and without Garmin's entry, in six orders. **The order gate on
`build_twice_exports`** (two watches with one of them in both exports, a FIT and a GPX, two FIT files with other
sample counts, a file and a row by hand of one export, a swim entered twice in each list, a chain of three with
its middle one in both exports): the same ten orders, 15 workouts every time.

The importers' settle step (`test_training_merge_settle.py`, about 2 min; review of part 4a, S1), on
`build_settle_exports` (`settle_workouts`: a content of both exports with another file on its key in Strava's
export, and one with another in Garmin's, next to the plain cases; since part 4b those are one workout each, so
the exports also hold what a source noted later still changes: **a chain** whose middle file is in both exports
and whose ends are in one each, which the settle step must take apart, and **a content of both exports with
Strava's own second recording of it**, which it must make one workout of two) and, for the first two gates, on
`build_twice_exports` too: both plain orders end the same, as the rule
over the two folders says; with the worker keeping up (every job run as each file is stored, before the
importer writes its origins: a file placed by the rule as it stood, put right by the settle step) both orders
end the same; each import killed at every point between its steps (after its first file, its files, its
records, its origins, its entries without a file), as the first and as the second, in both orders, then
imported again: the same end; the rereads lost by the worker, and the settle jobs lost: put right by a plain
recompute. Removing the settle step, the M1 fault and the M2 fault (the settle loop after the origins, no job
with them) each turn it red.

The combined dry run (`test_training_both_import.py`, about 20 s, on `build_combined_exports`: the same bytes, the
same file_id with differences in every bucket, a placeholder serial, three files on one key, the simple pair,
an overlap inside each export of each kind, files 30 and 40 s off their list entries, a FIT named `.gpx`, a FIT
without samples): the whole output line by line (each export's own dry run as its command prints it, and the
merge section written out in the test, each count explained); without an athlete; the refusals (no mode or
both, a missing name, a folder of the wrong kind or none, before anything is read); it writes nothing (SELECTs only,
no file); no name, date, id, serial number, sha256 (whole or its first 12 characters), path or start in the
output, the log at DEBUG or an unexpected failure's error. The merge section alone, on made-up facts: two
workouts each in both exports that overlap (counted once, on the "both exports" lines), every overlap line adding
up to the rule's counts, a same file_id of another source; and a refused file's member without the engine's facts.
**The real import of both** (the same file, on `build_twice_exports`, with a stand-in for the clock behind which
the test's worker runs): Strava's then Garmin's, each one's counts, the wait's lines, the check final; run again:
no statement that writes, and it says so; a refusal of either export's real path (or both) before anything is
written, of neither export; no athlete, a wrong kind; a wait that runs out (provisional, the command to print
the check again, which then says final); a worker that does nothing (ten minutes, then it stops waiting) and
failed jobs counted since the import began and before; `merge_audit`'s own refusals; nothing of the archives
in the real output or the log; an unexpected failure as a code and a class name, and the import run again
going on from there. The second link pass (`test_training_garmin_import.py`):
on made-up facts (30 s and 60 s apart linked, 60.5 s not, two candidates either way, a first-pass link and a name
link never moved, a conflict, an ambiguous file, an unclear entry and a repeated id never taken) and on the made-up
export (30 s off: linked in the dry run's counts and stored with its id and name; two candidates: nothing; 90 s
off: still `near_an_unlinked_file`, never a simple workout; near a file without samples, which isn't stored, it comes in).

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
  the tunnel reads `unknown` and no test depends on the machine it runs on). The reading of the built pages
  (`build_incomplete`): `conftest.py` makes it say "whole" for every other test (the test settings have no
  build), and these tests put the real one back.
- `test_status_leaks.py`: nothing planted shows up in the page, the report or the log.
- `test_web_jobs.py`: the heartbeat task is registered and periodic, and a real worker
  (`procrastinate worker --one-shot`) runs a queued heartbeat and deletes the finished job.
- `training/test_training_lost_jobs.py` (about 45 s): real workers, killed with SIGKILL in a load recompute and in the
  reading of a file, or their PostgreSQL started again, and the next worker ends it right; one asked to stop (with and without a grace time) keeps its job
  or hands it on; a job lost 3 times fails; one that waits already is not doubled.
- `test_api.py` (step 7.0): walks the API's own list of operations, and the probe API's, each at a real URL: a
  `{parameter}` in a path is filled from `SAMPLE_PATH_VALUES` (a parameter with no sample fails the walk), a
  required query parameter from `SAMPLE_QUERY_VALUES`, by operation (review of 7c, C7: every reading operation
  without a path parameter must then answer 200, so `fitness`, `fitness/day`, `totals` and `heatmap` are reached
  past their 422), and every answer of the operation's own method must come from the operation itself (it puts its id on the
  request: `core.operation_id_of`), never from the catch-all, which answers a JSON 404 too. No login is 403; an
  unsafe call without the Origin, from another site or without the CSRF token is 403 (the last from the
  operation's own sign-in), and with them passes; every signed-in answer is JSON with `no-store`, a wrong
  method the API's 405; an unknown path under `/api/` is a JSON 404 and there is no docs or schema route. NaN or
  infinity in a result is a 500; an exception logs its class and operation only; a 422 says where and which
  rule, never the value and never a key the client chose; a body must be strict JSON, a float finite (`1e999`,
  `nan`, `inf`: a 422 in a body and in a query), a body over the size limit is a 413. `me` and the home zone.
  Privacy: no value, date or name sent comes back in an error or reaches a log. A probe API made by the same
  factory (`api_probe_urls.py`) has the routes the real one doesn't.
- `test_api_contract.py`: `web/openapi.json` is the API; every answer it declares is JSON or a 204; every
  operation signs in through the API's one `SignedIn` and no code in `api/` passes `auth=`; no input schema
  takes a bare `float`; the API's code never uses the ORM or a clock of its own.
- `test_serving.py`: the built files behind the login (403 without, 200 with), their exact headers (also on a
  304), a missing file is a 404 never the shell, the shell and the not-built page, the exact `Cache-Control` of
  a hashed file, the shell and a JSON answer, the middleware order, and the system check: a planted build with a
  missing file or without `index.html` is an Error, `trailden-web migrate` and `check` stop on it (real runs in
  a fresh process) and `migrate` runs with a whole one; `status-report` runs on it and says `build_incomplete`.
- `test_frontend_build.py`: the committed build of the pages is whole, every file of it is tracked by git and
  nothing else is in the folder (no stale file of an earlier build), the entry chunk and no page (the list, the
  calendar, a workout's, the form chart, the records, the heatmap) loads MapLibre or ECharts, MapLibre is one
  chunk the workout page's map and the heatmap's share, and a real built file (from the committed manifest) and the shell are served with the exact headers.
  It reads git's index: it fails until a new build is added (`git add web/src/trailden_web/frontend`). It also
  runs the pages' gates in `ui/` (`npm run typecheck`, `npm test`, `npm run check:build`; about 5 s), and fails
  when `ui/node_modules` is missing.
- `training/test_training_activities_read.py` and `training/test_training_fitness_chart.py`: the readers of
  step 7.0, with their query counts.
- `training/test_training_routes.py` and `training/test_training_display_read.py` (the route-line step): the
  route lines stored, kept up to date and read (one workout's route, the heatmap, the chart), with their query
  counts. `training/test_training_explored.py`: the explored squares, stored, filled, read and called, and the migration
  there and back. `training/test_training_heatmap_detail.py` and `training/test_api_heatmap_detail.py` (heatmap round 2):
  the heatmap's detailed lines, read and called.
- Step 7a: `test_api_workouts.py` (the three endpoints: what they hold, the bounds of what they take, each week's
  totals equal to the sum of the workouts the same answer lists, query counts), `training/test_training_calendar_read.py`
  (the grid, the week totals and how they compare with the records' totals), `training/test_training_freshness_read.py`
  (the four states, the athlete scoping of "stalled", agreement with the records' and the fitness readers'
  freshness, one query), and `between` and the half-made pending workout in `test_training_activities_read.py`.
- Batch 5, the pages: `training/test_training_changes_read.py` (`changed`: every kind of write moves it, for him alone, also
  one in plain SQL; every table is in one of the two lists; one query), the list by sport and by name (case, accents,
  his own and the source's name, both athletes, the bounds, the query counts: `test_api_workouts.py`,
  `training/test_training_activities_read.py`), and the status page's own rows (`test_status_report.py`,
  `test_web_status.py`).
- Page fixes: a year of the list and its bounds, across a New Year and a change of the home zone (`test_api_workouts.py`,
  `training/test_training_activities_read.py`); the totals paged back (`training/test_api_records.py`,
  `training/test_training_records_page.py`); the title a workout came with and what an empty rating gives
  (`training/test_api_workout_page.py`).
- Step 7b: `training/test_api_workout_page.py` (the workout page's four endpoints through the real store path and
  jobs: the numbers, the averages held to the load's own, the records at the time and their units, a pending
  workout, a sport override shown at once, rows of another version or another sport, another athlete's id and ids
  out of range, the route of each kind of workout with each point's second, a pending and an outdated route, a
  route that reaches no log, the chart held to the reader's, every chart parameter bounded, a chart without its
  streams; the edit stored and answered, every refusal storing nothing, another athlete's never edited, an edit the
  engine refuses rolled back; query counts), the route lines in `training/test_training_freshness_read.py`, and the made-up routes in
  `training/test_training_madeup.py` (part 0).
- The importers: `training/test_training_strava_import.py` (part 1: the dry run, the real mode, the name, the
  leak test) and `training/test_training_entered.py` (part 2, workouts without a file: one per Strava row and a
  second import that writes nothing, an id never holding a file and a workout without one, the numbers taken from
  the row, the dry run's counts, every "a row is missing" rule kept from firing, the load from Strava's rating, his
  own over it and the time alone, the edit form, the list, the calendar and the detail, the totals and streaks, no
  record however long, the fitness rows, the threshold and version recomputes, the database's rules, the API's
  answers; and a TCX stored as failed before the tolerant reader, read by the version recompute and by
  `recompute --all`); `training/test_training_garmin_import.py` (part 3: the dry run and its compare with Strava's
  export, writing nothing, the wrong kind refused before anything is read, the link rule's cases, a unit the counts
  don't back never read, an entry near an unlinked file never made a simple workout, the real mode once and twice,
  Strava's name on a shared file, the list read by key, the leak test with the e-mail in file names).

**Fixtures for the API** (`conftest.py`, `api_helpers.py`): `owner` (the athlete of the signed-in address:
store an API test's rows for this one, or the test passes on no data), `api` (a client that sends the signed
headers, and on an unsafe call the site's Origin and the CSRF token from `GET me`), `history` (a small made-up
history: a trip west, a file without an offset, a sport override, a pending workout, a workout whose UTC date and
local day are in different months, a file waiting and one refused; each workout with rows has a current route row
without a line, step 7b; made once per test session and written into
each test's own transaction: committed rows would be wiped by the tests that flush the database), and `clock_at`
(sets the app's clock). `test_training_scope.py` reads the code of the whole `trailden_web` package (it read only
`training/` before), so a query of the API or anywhere else must name its athlete too.
