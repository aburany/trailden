# ops: running the app on the NAS

The app runs in its own container, `training`, on the NAS (Ubuntu 24.04). Claude has no login there:
Ákos runs these scripts as root inside it (`ssh truenas`, then `sudo incus exec training -- bash`) and
pastes what they print. Every line they print is safe to paste: no secrets, nothing from the data.

| Script | What it does |
|---|---|
| `bootstrap.sh` | Checks the container, then installs what is missing, starts the web app and the worker, and checks they answer. Safe to run again. `--preflight` only checks. |
| `set-secret.sh garmin` | Asks for the Garmin key (hidden) and stores it. Run again to replace it. |
| `garmin-check.sh` | Does the key work, and does Garmin send the full FIT file? Counts and yes/no only. |
| `manage.sh <command>` | Runs a `trailden-web` command as the app user with the app's settings, for example `ops/manage.sh status-report` (the report to paste into the chat) or `ops/manage.sh migrate --noinput`. No terminal, so not for commands that ask questions. |
| `systemd/` | The two service files (`trailden-web.service`, `trailden-worker.service`). `bootstrap.sh` installs them. |

## Where things are in the container

| Path | What | Owner, mode |
|---|---|---|
| `/opt/training/app` | this repository, checked out at a release tag | root, 755 |
| `/opt/training/venv` | the Python packages (`uv sync --locked --no-dev --no-editable`) | root, 755 |
| `/usr/local/bin/uv` | uv, pinned version, checked against its sha256 before use | root |
| `/etc/training/deploy_key` | the container's read-only GitHub deploy key | root, 600 |
| `/etc/training/known_hosts` | GitHub's published host key | root |
| `/etc/training/secrets.env` | secrets, as `NAME='value'` lines (the Garmin key, the app's secret key) | root, 600 |
| `/etc/training/app.env` | settings that are not secret, as `NAME='value'` lines (the allowed host names; the Cloudflare Access values come in step 2) | root, 600 |
| `/etc/systemd/system/trailden-web.service`, `trailden-worker.service` | copies of `ops/systemd/` | root, 644 |
| `/opt/training/deployed-rev` | the git commit the services were last (re)started on | root |
| `/var/lib/training/release` | one line, the release tag (`v1.2.3`, or `unknown`); the status page shows it | root, 644 |
| `/var/lib/training` | the app user's home: state such as the Garmin token cache | training, 700 |
| `/srv/training/inbox` | NAS dataset: your exports. The app can read but never write | NAS ACL |
| `/srv/training/data` | NAS dataset: the app's files and the nightly database dump | training, 750 |
| `/var/log/training-bootstrap.log` | output of apt, uv and the database tools during setup | root, 600 |

The app user is `training`, uid and gid **568**: on TrueNAS, the one id that is the same on the NAS and in
the container (`uid_map` row `568 568 1`), so it owns `data` on both sides. PostgreSQL 16 keeps its
database on the container's own disk; the app connects as `training` over the local socket (peer login,
no password).

## What bootstrap does

`bootstrap.sh` runs the checks (`--preflight` stops there), then these steps in order. Each prints one line
and a re-run changes only what is missing or different.

| Step | What it does |
|---|---|
| packages, uv, user, python, database | as before: apt packages, the pinned uv, the `training` user, `uv sync` into `/opt/training/venv`, the PostgreSQL role and database |
| updates | points git at the read-only deploy key |
| secret key | if `TRAILDEN_SECRET_KEY` isn't in `secrets.env`, makes one (64 URL-safe characters from Python's `secrets`) and stores it. Never printed, never on a command line. A key that is there but shorter than 32 characters is not replaced: the step fails and says so |
| app config | creates `app.env` with `TRAILDEN_ALLOWED_HOSTS` if the file is missing. An existing file is never rewritten (only its mode is put right) |
| release | writes the checkout's exact git tag (or `unknown`) to `/var/lib/training/release` |
| migrate | `ops/manage.sh migrate --noinput` (the app's tables and Procrastinate's) |
| services | copies the two unit files into `/etc/systemd/system` if they differ, reloads systemd, enables both, and restarts them when a unit file changed, when the git commit is not the one recorded in `/opt/training/deployed-rev`, or when one isn't running |
| health | polls `http://127.0.0.1:8000/healthz` for up to 30 seconds and expects exactly `ok`; then checks both units are running. On failure it prints each unit's `ActiveState`, `SubState`, `Result` and `ExecMainStatus` (codes only, no journal text), which tells a sandbox failure from the app refusing to start |
| secrets | the Garmin key prompt, always last |

Changing `app.env` or `secrets.env` by hand does not restart anything. Run
`systemctl restart trailden-web trailden-worker` afterwards.

The two services: gunicorn on `127.0.0.1:8000` only (2 workers, no access log, no control socket, no
forwarded-header trust), and the Procrastinate worker. Both run as `training` with `NoNewPrivileges`,
`ProtectSystem=strict` (only `/srv/training/data` and `/var/lib/training` are writable), `ProtectHome`,
`PrivateTmp`, `PrivateDevices`, `RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6`, `LockPersonality` and
`MemoryDenyWriteExecute`. That last one blocks code that needs memory that is both writable and executable
(a JIT such as numba): if a future dependency needs it, remove that one line. Settings come
from `secrets.env` and `app.env` through systemd's `EnvironmentFile=`; nothing secret is in a unit file.
The Cloudflare tunnel is not part of this step.

### What only the NAS can prove

The tests here cover the shell helpers (secret key, `app.env`, release file, unit copying), the order of
the steps, the unit files (parsed; `systemd-analyze verify` finds no unknown directive) and, in `web/`, the
whole app against a private PostgreSQL. These need the real container and are tried when you run
`bootstrap.sh`:

- the services start with the sandbox settings inside the Incus container (`ProtectSystem=strict`,
  `PrivateDevices`, `ReadWritePaths` on the two NAS datasets);
- peer login of `training` to PostgreSQL through `/var/run/postgresql` under `ProtectSystem=strict` (here
  the trial used `trust` login on a private socket; `migrate` as a plain role that owns its database, with
  no superuser rights, worked);
- `manage.sh` itself (it needs root): its `systemd-run` shape, with `secrets.env` and a missing `-app.env` as
  `EnvironmentFile=`, was tried under `systemd-run --user` and worked;
- the real `uv sync` with the new packages (procrastinate and what it needs) from PyPI;
- `git describe --exact-match` on the checkout at a release tag;
- `MemoryDenyWriteExecute=yes` with gunicorn, psycopg, the worker and `migrate`: tried on the dev box under a
  user systemd (same kernel, Ubuntu 24.04, same Python, all the unit's directives except `ProtectHome` and
  `User=`), where it worked; not tried inside the container;
- name lookups under `RestrictAddressFamilies` (the app makes none yet).

## How a secret travels

You type it into `set-secret.sh` (`read -s`, nothing on screen). It is checked (one line of printable
ASCII, no quotes, backslash, `$` or backtick) and written with the shell's own `printf`, so it never
shows up in a process list. A program that needs it is started by systemd (`systemd-run` with
`EnvironmentFile=`): systemd reads the file as root and hands the value to the program, which runs as
the app user. The value is never on a command line, in this shell or in a log.

## Downloads during setup

- Ubuntu packages through apt (signed by Ubuntu).
- uv from `github.com/astral-sh/uv` releases, pinned version and sha256 in `bootstrap.sh`.
- Python packages from PyPI, every one pinned with its hash in `uv.lock`.
- The code from GitHub over SSH, with GitHub's host key pinned in `/etc/training/known_hosts`.
