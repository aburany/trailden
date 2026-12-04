# trailden-web

The Trailden web app: Django, PostgreSQL, run by gunicorn on the NAS container. This step has the login
check, a health check and a placeholder home page that shows who is signed in. The status page, the JSON
API (Django Ninja is already a dependency) and the systemd units come later.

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
| `TRAILDEN_DATA_DIR`            | Where the app's files live (not used yet)                             | `/srv/training/data` |

Until the team domain, the audience and at least one email are all set, every request except `/healthz`
gets 503. That is on purpose: the app can run before Cloudflare is set up, and shows nothing.

Other things the settings do:

- `CSRF_TRUSTED_ORIGINS` is `https://` plus each allowed host that isn't `127.0.0.1` or `localhost`.
  Cloudflare ends TLS, so the app sees plain http while the browser sends an https origin.
- `CSRF_COOKIE_SECURE` and `SESSION_COOKIE_SECURE` are on. There is no `SECURE_SSL_REDIRECT`, and the
  app does not trust `X-Forwarded-Proto`: nothing the client sends decides what the app thinks of TLS.
- The production settings refuse to load when `TRAILDEN_DEV_LOGIN_EMAIL` is in the environment at all, even
  empty.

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
gunicorn runs `trailden_web.wsgi:application`.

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
