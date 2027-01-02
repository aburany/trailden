# ops: running the app on the NAS

The app runs in its own container, `training`, on the NAS (Ubuntu 24.04). Claude has no login there:
Ákos runs these scripts as root inside it (`ssh truenas`, then `sudo incus exec training -- bash`) and
pastes what they print. Every line they print is safe to paste: no secrets, nothing from the data. One exception:
`ops/manage.sh withings_check` (see "Weight from Withings").

| Script | What it does |
|---|---|
| `bootstrap.sh` | Checks the container, then installs what is missing, starts the web app and the worker, and checks they answer. Safe to run again. `--preflight` only checks (and leaves nothing behind). `--non-interactive` asks no question (the Garmin key prompt is skipped): `update.sh` uses it. One at a time, and never while an update runs (a lock). Exit code `0`: every step worked; `1`: a core step failed; `3`: only the optional steps (`recompute`, `tunnel package`, `tunnel`) failed, and the app runs. |
| `update.sh` | Looks for a newer release and updates to it, with a backup first and a rollback if it fails. The status page's buttons start it. `update.sh --check` only looks, `update.sh vN.N.N` updates by hand. See "Updates". |
| `backup.sh` | Dumps the database to the NAS dataset and enters the dump in the manifest. The nightly timer runs it; `update.sh` and `import.sh` (before the real import) take one first. See "Backups". |
| `restore-test.sh` | Proves the newest backup restores: into a scratch database, then compares the row counts. The monthly timer runs it. |
| `restore.sh <dump>` | Replaces the live database with a dump that `backup.sh` made. For a disaster: see "After a disaster" (`--unlisted`). |
| `set-secret.sh garmin` | Asks for the Garmin key (hidden) and stores it, then starts the worker again if it runs (it reads the key only when it starts). Run again to replace the key: that is all there is to do. While an update or a setup runs it asks nothing and saves nothing, and says so: try again a few minutes later. |
| `set-secret.sh tunnel` | Asks for the Cloudflare tunnel token (hidden) and stores it in a file of its own. Run again to replace it, then run `bootstrap.sh` again. |
| `set-secret.sh withings` | Asks for the client id and the client secret of your Withings developer app (both hidden), stores both or neither, and restarts the web app and the worker. Not while an update or a setup runs, like the Garmin key. See "Weight and sleep from Withings". |
| `set-config.sh access` | Asks for your Cloudflare team name, the Access application's AUD tag and your email (not secret, so they show as you type; nothing is printed back), checks them with the app's own rules, saves them in `app.env` and restarts the web app. |
| `garmin-check.sh` | Does the key work, and does Garmin send the full FIT file? Counts and yes/no only. |
| `inventory.sh` | Unpacks one of your export ZIPs (Strava, Garmin, or a ZIP of the ResMed card) from the inbox and says what is in it, with no personal value: names are masked, values never shown. Without an argument it lists the inbox. See "Describing an export". |
| `import.sh` | Imports your export ZIPs (Strava's and Garmin's). `strava N --dry-run`, `garmin N --dry-run` and `both --strava N --garmin M --dry-run` are **dry runs**: they write nothing and print counts and fixed codes only (safe to paste). `both --strava N --garmin M --import-for-real` is **the real import of both exports together** (a backup of the database first, then the import, a wait for the worker and the merge's check). One export alone is never imported for real. `card N --dry-run` and `card N --import-for-real` do the same for the ZIP of the ResMed card. Without an argument it lists the inbox. See "Importing an export" and "The nights of the ResMed card". |
| `manage.sh <command>` | Runs a `trailden-web` command as the app user with the app's settings, for example `ops/manage.sh status-report` (the report to paste into the chat) or `ops/manage.sh migrate --noinput`. `ops/manage.sh merge_audit` prints the merge's check again (see "The real import of both exports"). `ops/manage.sh swim_check` counts what your swims' files hold (see "Checking the swims"), `ops/manage.sh progress_check` checks the page Progress on your data (see "Checking the progress answers"). `ops/manage.sh route_check` counts the routes you do again (see "Counting your repeated routes"). No terminal, so not for commands that ask questions. |
| `systemd/` | The service files: `trailden-web.service`, `trailden-worker.service` and `trailden-tunnel.service`, and for updates and backups `trailden-update.path`, `trailden-update.service`, `trailden-update-check.timer` and `.service`, `trailden-backup.timer` and `.service`, `trailden-restore-test.timer` and `.service`. `bootstrap.sh` installs them. |
| `keys/cloudflare-main.gpg` | The key that signs Cloudflare's package repository. The NAS copies it from here and never downloads it (see "The signing key" below). |

## Where things are in the container

| Path | What | Owner, mode |
|---|---|---|
| `/opt/training/app` | this repository, checked out at a release tag | root, 755 |
| `/opt/training/venv` | the Python packages (`uv sync --locked --no-dev --no-editable`) | root, 755 |
| `/usr/local/bin/uv` | uv, pinned version, checked against its sha256 before use | root |
| `/etc/training/deploy_key` | the container's read-only GitHub deploy key | root, 600 |
| `/etc/training/known_hosts` | GitHub's published host key | root |
| `/etc/training/secrets.env` | secrets, as `NAME='value'` lines (the Garmin key, the app's secret key, the key that encrypts what Withings sends and what you type in on the page "Health", the Withings client id and secret). In no dump | root, 600 |
| `/etc/training/app.env` | settings that are not secret, as `NAME='value'` lines (the allowed host names; the three Cloudflare Access values, written by `set-config.sh access`) | root, 600 |
| `/etc/training/tunnel-token` | the Cloudflare tunnel token and nothing else: no `NAME=`, no quotes, no line end. Not in `secrets.env`, so the web app never sees it | root, 600 |
| `/etc/training/tunnel-token.sha256` | the sha256 of the token file the tunnel was last started with, so a changed token restarts it. Never printed | root, 600 |
| `/etc/trailden-tunnel` | the tunnel's own folder: only root writes it, and the tunnel's user can only read it. Made by `bootstrap.sh` (step `tunnel`) when it is missing. A link there, or a folder that isn't root's own (or that anybody else could write), is refused as it is: never followed, never put right | root:trailden-tunnel, 750 |
| `/etc/trailden-tunnel/token` | the tunnel's copy of `/etc/training/tunnel-token`, byte for byte, which the tunnel's own user can read. `bootstrap.sh` writes it again whenever it isn't exactly that (and then restarts the tunnel). Never printed | root:trailden-tunnel, 640 |
| `/etc/systemd/system/trailden-web.service`, `trailden-worker.service`, `trailden-tunnel.service` | copies of `ops/systemd/` | root, 644 |
| `/usr/share/keyrings/cloudflare-main.gpg`, `/etc/apt/sources.list.d/cloudflared.list` | Cloudflare's signing key (copied from `ops/keys/`) and its package line | root, 644 |
| `/usr/bin/cloudflared` | the program, from Cloudflare's package | root |
| `/opt/training/deployed-rev` | the git commit the services were last (re)started on | root |
| `/var/lib/trailden-state` | the one folder root writes for the status page. Only root can write there, so the app user (which could be compromised) reads what is in it and can never change or replace any of it. Made by `bootstrap.sh` (step `state`), or by the first script that writes there, when it is missing. A folder that is there is looked at first and never put right: a link, a folder that isn't root's own, or one that anybody else could write is refused as it is | root, 755 |
| `/var/lib/trailden-state/release` | one line, the release tag (`v1.2.3`, or `unknown`); the status page shows it | root, 644 |
| `/var/lib/trailden-state/update-available`, `update-check`, `update-result`, `backup-result`, `restore-test-result` | what the scripts tell the status page, as `key=value` lines of fixed words (see "What the status page reads") | root, 644 |
| `/var/lib/trailden-state/backups` | the **manifest**: one line for each dump `backup.sh` made (name, size, sha256, kind, time). Only a dump listed here, whose sha256 still matches, is restored, tested or rotated away. It lives on the container's own disk, so it is lost with the container (see "After a disaster") | root, 644 |
| `/var/lib/training` | the app user's home: state such as the Garmin token cache | training, 700 |
| `/var/lib/training/withings-login-<N>.json`, `.lock` | the Withings login (its two tokens), encrypted, written by the app itself with every fetch. In no backup, on purpose: when it is lost, connect again in Settings | training, 600 |
| `/var/lib/training/update-request` | the one line the status page's buttons leave for root: `check` or `update vN.N.N`. The only file in the app's home that root looks at: it reads it without blocking (a plain file, at most 64 bytes) and deletes it as soon as it is read. Files an older release kept in the app's home (`release`, `update-result` and the others above) are removed by `bootstrap.sh` and never read | training, 640 |
| `/srv/training/data/backups` | the database dumps, `trailden-<UTC time>.dump`. Written by the app user: it is the one user known to reach the dataset. Nothing in it is believed unless the manifest lists it | training, 750 (files 640) |
| `/var/log/training-update.log`, `/var/log/training-backup.log` | the tools' own output for `update.sh`, and for `backup.sh`, `restore.sh` and `restore-test.sh` (never printed) | root, 600 |
| `/run/trailden/trailden-update.lock`, `trailden-db.lock`, `trailden-bootstrap.lock`, `trailden-inventory.lock` | one update or check at a time (a restore takes this one too); one backup, restore or restore test at a time; one bootstrap at a time (an update holds this one too, from before it changes anything until it is done); one inventory at a time. The folder `/run/trailden` is made by the scripts for root alone when it is missing (after every boot): a lock file in a folder the app user can write (`/run/lock`) could be a link it planted. A folder that is there is looked at first and never put right: if it is a link, not root's own, or writable by anybody else, the script says it can't use it (exit 1); "busy" is exit 75. The lock files are root's alone too, and no program that root starts as the app user gets a descriptor on one (see "What root starts as the app user") | root, 700 (files 600) |
| `/srv/training/inbox` | NAS dataset: your exports. The app can read but never write | NAS ACL |
| `/srv/training/data` | NAS dataset: the app's files and the nightly database dump | training, 750 |
| `/srv/training/data/unpacked/<UTC time>/`, `<UTC time>.inventory.txt`, `.inventory.json` | what `inventory.sh` unpacked, and its report, next to it. Yours to delete: `inventory.sh` and `import.sh` both name the folders they find here at their start (`unpacked folders left from an earlier run ...: N`, and the `rm -r` line that deletes them), and never delete one. `import.sh` unpacks here too and removes its folder when it is done (`--keep` keeps it) | training, 750 |
| `/var/log/training-bootstrap.log` | output of apt, uv and the database tools during setup | root, 600 |

The three logs in `/var/log` (`training-update.log`, `training-backup.log`, `training-bootstrap.log`) are never rotated:
they grow until you empty one by hand (`truncate -s 0 /var/log/training-backup.log`; the scripts only ever append).

The scripts read a few `TRAINING_*` environment variables that only the tests set: each points a path, a time limit or
a program somewhere else, and `TRAINING_CONF_DIR` also switches off the check that the script runs as root. The
systemd units start with a clean environment and nothing the app writes can set one, but an `export TRAINING_...` left
in root's shell would quietly redirect a script you run by hand: `env | grep TRAINING_` should print nothing first.

The app user is `training`, uid and gid **568**: on TrueNAS, the one id that is the same on the NAS and in
the container (`uid_map` row `568 568 1`), so it owns `data` on both sides. PostgreSQL 16 keeps its
database on the container's own disk; the app connects as `training` over the local socket (peer login,
no password).

The tunnel runs as a system user of its own, `trailden-tunnel` (and a group of the same name; no home, no login
shell). `bootstrap.sh` makes them when they are missing; a user of that name that is already there (made by hand, say)
is used as it is. It can read the token's copy in `/etc/trailden-tunnel` and nothing of the app's.

## What bootstrap does

`bootstrap.sh` runs the checks (`--preflight` stops there), then these steps in order. Each prints one line
and a re-run changes only what is missing or different.

| Step | What it does |
|---|---|
| packages, uv, user, python, database | as before: apt packages, the pinned uv, the `training` user, `uv sync` into `/opt/training/venv`, the PostgreSQL role and database. `database` also tells PostgreSQL, on every run, to keep the app's values out of its own log (see below the table). `packages` asks apt only when a package is really missing (`dpkg-query`), so an update doesn't fail because a mirror is down for a day; when it does, it first brings Cloudflare's signing key up to date from `ops/keys/` (the `apt-get update` there reads Cloudflare's list too) and installs only what is missing |
| state | makes `/var/lib/trailden-state` if it is missing (root, 755; one that is there is refused if it is a link, not root's own, or writable by anybody else) and removes the files older releases left in the app's home (`release`, `update-available`, `update-check`, `update-result`, `backup-result`, `restore-test-result`), by name, with `rm -f`: never read, never followed |
| updates | points git at the read-only deploy key, with `BatchMode=yes` (git never waits for a question; set on every run, so an existing install gets it) |
| secret key | if `TRAILDEN_SECRET_KEY` isn't in `secrets.env`, makes one (64 URL-safe characters from Python's `secrets`) and stores it. Never printed, never on a command line. A key that is there but shorter than 32 characters is not replaced: the step fails and says so |
| encryption key | the same for `TRAILDEN_ENCRYPTION_KEY`, which encrypts what comes from Withings and what you type in on the page "Health" (keep a copy: see "Keep a copy of the key"). Before `migrate`, which encrypts what an older release stored. A key made now also makes the `services` step start the app again |
| app config | creates `app.env` with `TRAILDEN_ALLOWED_HOSTS` if the file is missing. An existing file is never rewritten (only its mode is put right) |
| release | writes the checkout's exact git tag (or `unknown`) to `/var/lib/trailden-state/release` |
| migrate | `ops/manage.sh migrate --noinput` (the app's tables and Procrastinate's). It runs as the unit `trailden-migrate.service`, so it can be found and stopped by name (see "If an update fails", point 4) |
| services | copies the two unit files into `/etc/systemd/system` if they differ, reloads systemd, enables both, and restarts them when a unit file changed, when the git commit is not the one recorded in `/opt/training/deployed-rev`, or when one isn't running. So the Update button brings a changed unit file in too: `update.sh` runs the new release's `bootstrap.sh`. Both units say `Restart=always` without a limit: whatever ends the app or the worker, also a restart of PostgreSQL, systemd starts it again (`systemctl stop` still stops it) |
| timers | makes `/srv/training/data/backups` as the app user, installs the update path, the three timers and their four oneshot services, reloads systemd when a file changed, enables the four `.path` and `.timer` units and (re)starts those that changed or aren't running. It never restarts a `.service`: this step runs inside `trailden-update.service` during an update |
| health | polls `http://127.0.0.1:8000/healthz` for up to 30 seconds and expects exactly `ok`; then checks both units are running. On failure it prints each unit's `ActiveState`, `SubState`, `Result` and `ExecMainStatus` (codes only, no journal text), which tells a sandbox failure from the app refusing to start |
| recompute (optional) | `ops/manage.sh recompute --defer`: saves one job per athlete for the worker and comes back at once. The worker then works out again the numbers of every workout an older engine version worked out (a release with a new engine version), and does nothing for any other release. If the job can't be saved within 2 minutes, the step fails and the app runs on the numbers it has; the step's line says to run that command by hand later. The time limit ends only the waiting: the command may still save its jobs a moment later, which does no harm. A recompute is never a reason to roll an update back |
| tunnel package (optional) | refuses if the container isn't Ubuntu noble. Copies `ops/keys/cloudflare-main.gpg` to `/usr/share/keyrings/` (only if its sha256 is the pinned one, and only if it differs), writes `cloudflared.list`, and asks apt for `cloudflared` if the program is missing, or says a version older than 2025.4.0 (apt then installs the newest). A program that is there and whose version line can't be read is **left as it is**: apt is not asked (it would upgrade it), the step passes, and its line and the log say so. The program must be `/usr/bin/cloudflared` (a link to it is fine): the unit file runs that path. Prints `tunnel package (cloudflared N.N.N)` |
| tunnel (optional) | no token file yet: prints `tunnel: waiting for the token (ops/set-secret.sh tunnel)` and goes on (not a failure; nothing is installed or made). With a token: makes the user and group `trailden-tunnel` if they are missing, the folder `/etc/trailden-tunnel` (root:trailden-tunnel 750; a link, or a folder that isn't root's own, is refused as it is) and in it the token's copy `token` (root:trailden-tunnel 640, exactly the bytes of the token file; written again only when it isn't exactly that, to a temporary name that is then renamed into place). Then it installs the unit, reloads systemd, enables it, and (re)starts it when the unit file changed, the token changed (its sha256 against the one in the marker), the copy was written again, or it isn't running. Then it waits a few seconds and checks the unit is active and still the same process. The marker is written only after that works, so a bad token is tried again on the next run. A token file with odd characters is refused and never shown |
| secrets | the Garmin key prompt, always last |

If an optional step (`recompute`, `tunnel package`, `tunnel`) fails, the run goes on with the rest, says so, and ends with exit code **3**
instead of 0 (a failure of a core step still stops there with 1). With `update.sh` that is an update that worked
(`updated_with_warning`, see "Updates"), never a rollback. (An optional step that **hangs** until the bootstrap's time
limit is not a failed step: see "What rolls an update back, and what does not".) `bootstrap.sh` takes the lock `trailden-bootstrap.lock` after its
checks, so two runs can't overlap: the second waits up to 15 minutes, then says
`bootstrap: another bootstrap, or an update, is running, nothing done` (exit 75). An update takes the same lock itself,
before it changes anything, and hands it to the bootstraps it starts (they never wait for it). So a `bootstrap.sh` by
hand waits for a running update, and an update that finds a bootstrap running does nothing and says
`update: a bootstrap (ops/bootstrap.sh) is running, nothing done` (exit 75; a request from the page is answered `busy`).
A run by hand gives the lock back before the last step, the Garmin key prompt: the setup is done by then, and the
prompt may stay open for as long as your terminal does.

**PostgreSQL's own log** (`/var/log/postgresql/`) would otherwise hold the app's values (where you train, say) whenever a
write fails: the statement, values inline, and a `DETAIL` line ("Failing row contains (...)"). So `bootstrap.sh` (step
`database`, on every run) sets two things on the `training` role: `log_min_error_statement = panic` (no statement) and
`log_error_verbosity = terse` (no `DETAIL`, `HINT` or `CONTEXT`). The error line itself is still logged
(`... violates check constraint ...`), and only a superuser can change either setting. It applies to sessions that start
afterwards (an update restarts the web app and the worker). To see them: `runuser -u postgres -- psql -XtAc "SELECT setconfig FROM
pg_db_role_setting WHERE setrole = 'training'::regrole"` prints
`{log_min_error_statement=panic,log_error_verbosity=terse}`. What is still logged: an error whose own message quotes a value
the database could not read, such as `invalid input syntax for type integer: "..."`; that needs a bug that sends text
where a number belongs.

Changing `app.env` or `secrets.env` by hand does not restart anything. Run
`systemctl restart trailden-web trailden-worker` afterwards.

The two services: gunicorn on `127.0.0.1:8000` only (2 workers, no access log, no control socket, no
forwarded-header trust), and the Procrastinate worker. Both run as `training` with `NoNewPrivileges`,
`ProtectSystem=strict` (only `/srv/training/data` and `/var/lib/training` are writable; `/var/lib/trailden-state` is only
readable), `ProtectHome`, `PrivateTmp`, `PrivateDevices`, `RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6`,
`LockPersonality`, `ProtectKernelTunables`, `ProtectKernelModules`, `ProtectControlGroups`, `RestrictNamespaces`,
`SystemCallFilter=@system-service` and `MemoryDenyWriteExecute`. That last one blocks code that needs memory that is both writable and executable
(a JIT such as numba): if a future dependency needs it, remove that one line. Settings come
from `secrets.env` and `app.env` through systemd's `EnvironmentFile=`; nothing secret is in a unit file.
Both start in `/opt/training/app` (`WorkingDirectory=`), root's own checkout, and not in the app's home: gunicorn runs
`./gunicorn.conf.py` from the folder it starts in and puts that folder first on Python's module search path, so it must
be a folder the app user can't write, with nothing below it that it can write. `HOME` is still `/var/lib/training`.
A test checks that no unit starts in a folder the app user can write.
The tunnel is a third unit, `trailden-tunnel.service`. It is not in the list the `services` and `health`
steps use: with no token there is no tunnel, and that must not stop the app or the worker.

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
- name lookups under `RestrictAddressFamilies` (the app makes none yet);
- the five lines added to both units later (`ProtectKernelTunables`, `ProtectKernelModules`, `ProtectControlGroups`,
  `RestrictNamespaces`, `SystemCallFilter=@system-service`). `systemd-analyze verify` accepts them, and gunicorn (two workers,
  `/healthz` answered, with the database missing), the imports of psycopg, cryptography, numpy, procrastinate and Django, and the
  status page's `systemctl show` call all ran under a **user** systemd with exactly these lines and the old ones. A user
  manager is not the NAS's system manager inside the Incus container: **check on the NAS** that both units start and stay
  up. If one is killed at once (`ExecMainStatus` 31, SIGSYS), remove `SystemCallFilter` first; then
  `RestrictNamespaces`, then the three `Protect…` lines.

For the web address (step 2) the tests run the scripts and the bootstrap steps with stand-ins for `systemctl`,
`curl`, `apt-get`, `getent`, `groupadd`, `useradd` and `chown`, check the unit files (parsed; `systemd-analyze verify`
finds no unknown directive), and check the pinned key (checksum, and the primary key's fingerprint with `gpg` in a
throwaway home). The tests never run as root: the real `groupadd`, `useradd` and `chown` only ever run on the NAS, and
the stand-in for `chown` only records what it was asked. The real `cloudflared` is never run and nothing contacts
Cloudflare (for the version check a three-line script that prints a version line stands in for the program). Only the
NAS can show:

- that Cloudflare's repository accepts the shipped key and the line `... noble main`. (The dev machine's own
  `cloudflared.list` uses the suite `any` instead of `noble`: if apt says the `noble` suite isn't there, that is the
  other line to try. The key file the dev machine installed in April 2026 has the same sha256 as `ops/keys/`.)
- `dpkg -L cloudflared`: the dev machine's copy of the package lists only `/usr/bin/cloudflared`, a man page and a
  changelog, and no unit files. (That machine has units named `cloudflared.service` and `cloudflared-update.*` that
  are not in the package: they were made some other way, probably by `cloudflared service install`, which this setup
  never runs.) Check the same on the NAS, and that no unit or timer named `cloudflared*` appears:
  `systemctl list-unit-files 'cloudflared*'`.
- the words `cloudflared --version` prints. The check takes the first `N.N.N` in them (the dev machine's package is
  version 2026.10.4, so the shape is `year.month.number`). If the step says it found no `N.N.N` (it then leaves the
  program as it is and goes on), paste the line it printed.
- that the tunnel's own user can read its copy of the token inside the unit's sandbox. Tried by hand on the NAS on
  8 December 2026 with exactly this setup (the user, the folder and the copy made by hand, the unit as
  `User=trailden-tunnel` with every hardening line): active, four connections to Cloudflare. systemd's credentials
  (`LoadCredential=`) were tried first: v0.2.0 named the copy `${CREDENTIALS_DIRECTORY}/token`, which systemd leaves
  empty on a command line; v0.2.1 named it `%d/token`, and cloudflared got `permission denied` on the credentials
  folder, with `DynamicUser=yes` and with a fixed user alike. In this container they don't reach a service that isn't
  root. The tests can't show that `groupadd`, `useradd` and `chown` really do what the stand-ins record: after the
  first `bootstrap.sh`, `stat -c '%U:%G %a %n' /etc/trailden-tunnel /etc/trailden-tunnel/token` should print
  `root:trailden-tunnel 750 /etc/trailden-tunnel` and `root:trailden-tunnel 640 /etc/trailden-tunnel/token`.
- that cloudflared accepts these lines of the unit: `--no-autoupdate` before `tunnel`, `MemoryDenyWriteExecute=yes`,
  `RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK`, `CapabilityBoundingSet=` (empty). They are marked
  "check on the NAS" in the unit. If the unit fails at once, `bootstrap.sh` prints its codes: remove those lines one
  at a time, the memory and the address-family line first.
- that the tunnel really connects. **"tunnel: running" means the process is up and stayed up for a few seconds, nothing
  more**: a token that Cloudflare doesn't accept also makes a running process. The proof is the tunnel's status in the
  dashboard (Networking > Tunnels) and the page opening in a browser. Outbound port 7844, TCP and UDP, must be open
  (Cloudflare's "tunnel with firewall" page).
- that the web unit's sandbox lets the status page ask systemd about the tunnel (`systemctl show` over the system bus,
  which needs a unix socket, allowed). Tried here: the status code's own call against the real `/usr/bin/systemctl`
  says `not set up` for the missing unit, and the same call with the same four-variable environment under a user unit
  with `RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6`, `MemoryDenyWriteExecute`, `NoNewPrivileges`,
  `ProtectSystem=strict`, `PrivateTmp` and `PrivateDevices` answers `LoadState=not-found` and, for a running service,
  `loaded` and `active`. Not tried: as user `training` in the container, where the bus must exist (the `dbus`
  package). If the page and report say `tunnel: unknown` while the tunnel runs, the bus is not reachable from the
  sandbox: tell Claude.
- the Service URL `http://127.0.0.1:8000`. Cloudflare's own example uses `localhost`, but gunicorn listens on IPv4
  only, and `localhost` might be tried as IPv6 (`::1`) first.
- a real install of cloudflared by apt. The three branches of the version check (new enough: apt is not asked; too
  old: apt is asked; a version line that can't be read: apt is not asked, a warning) are tried here with the stand-in
  script, never with the real program.
- the wording of the Cloudflare dashboard pages below (read on 4 December 2026; they change).

For updates and backups (step 3) the tests run the real scripts against a made-up git repository (every release tag holds
stand-in setup scripts), a private PostgreSQL 16 with the app's own tables (made by its real `migrate`, owned by a plain
role, filled with made-up rows), and stand-ins for `systemctl`, `systemd-run`, `curl`, `runuser` and `setpriv`. The unit
files are parsed and `systemd-analyze verify` finds no unknown directive. Only the NAS can show:

- that **root in the container can't be relied on** to write the dataset, so the scripts never ask it to: the dumps and the
  backup folder are made by the app user (`setpriv`), and `pg_dump` runs as the app user too and writes into a pipe. The test
  stand-in for `setpriv` does not switch the user, so "the file is owned by the app user, mode 640, on the dataset" is only
  seen on the NAS: `ls -l /srv/training/data/backups` after the first `ops/backup.sh`. If the dataset has NFSv4 ACLs,
  look at what `chmod 640` really did there;
- `systemd` itself: that `trailden-update.path` starts the service once per request, and again for the next request
  after the first has finished, and that a run of requests does not stop the watching. Both units allow 100 starts in
  a minute (`TriggerLimitBurst=` in the path unit, `StartLimitBurst=` in the service; the tests only do the sums with
  the rule as the man pages state it). To try it, as root (eight requests, five seconds apart, written the way the
  page writes them; the old limit was 5 in a minute):
  `for i in 1 2 3 4 5 6 7 8; do setpriv --reuid=568 --regid=568 --clear-groups sh -c 'printf "check\n" >/var/lib/training/.r && mv /var/lib/training/.r /var/lib/training/update-request'; sleep 5; done; systemctl is-active trailden-update.path; cat /var/lib/trailden-state/update-check`
  should print `active` and a check from the last few seconds with `outcome=ok`;
- that the web app's sandbox (`ProtectSystem=strict`, `UMask=0027`) really lets it write `/var/lib/training/update-request`
  and read `/srv/training/data/backups` and the files in `/var/lib/trailden-state`: the first press of a button, and
  `backups_kept` and the update and backup lines in the report;
- that the database tools run **as the app user** reach PostgreSQL through the local socket as the role `training` (peer
  login) with `ProtectSystem` not in the way: `pg_dump`, `pg_restore --no-owner --no-acl --single-transaction`, `psql` and
  the `ANALYZE`. The tests use a stand-in for the user switch and say which role they are with `PGUSER`; on the NAS the
  proof is `ops/backup.sh`, `ops/restore-test.sh` and the first real `ops/restore.sh` (a restore with `--unlisted` is
  the way to try it without a manifest);
- that a restore into a database the app role owns is complete: the tests show it for the app's own tables, Procrastinate's
  types, functions and triggers. If the real dump holds something only a superuser may restore (an extension, say), the
  restore stops with `the dump didn't load`: the log says what;
- that `/run/trailden` is made at the first script run after a boot (`/run` is empty then) and that
  `python3 -I` is the system's (the scripts read the update request and hash dumps with it);
- the first real button press through Cloudflare. A browser there sends `Origin: https://trailden.wolfsden.zone` while the
  app sees plain http; the tests send that header with the test client and it passes only through
  `CSRF_TRUSTED_ORIGINS`, but only the real thing shows that Cloudflare doesn't change it;
- that `trailden-backup.service` and `trailden-restore-test.service` work with `NoNewPrivileges=yes`. It only stops
  gaining rights through a set-uid program or file capabilities (`systemd.exec(5)`); `setpriv` and `runuser` step
  down with a system call that root makes, and the scripts run no set-uid program. Not tried under the real system
  manager: after the update, run `systemctl start trailden-backup.service && cat /var/lib/trailden-state/backup-result`
  (it should say `outcome=ok`). If it fails with that line and works without it, remove the line;
- how root's helpers are started as the app user (`as_app` in `lib.sh`): `setsid --fork --wait env -i ... setpriv
  --reuid=568 --regid=568 --clear-groups --no-new-privs --pdeathsig KILL -- command`. The tests run all of it but the
  switch of the user id (that needs root): the stand-in for `setpriv` drops those three options and hands the rest to
  the real `setpriv`;
- that `git fetch --tags --prune --prune-tags origin` with the read-only deploy key reaches GitHub from the container
  (`ops/update.sh --check`), and that `git checkout` of a tag then succeeds in `/opt/training/app` (owned by root);
- the first real `ops/restore.sh` and `ops/restore-test.sh` on the NAS's PostgreSQL (the tests ran PostgreSQL 16.x from
  Ubuntu; the container has the same package), and how long the nightly dump and the monthly test take on the real data;
- a rollback with a real failing release. Try it once on purpose before relying on it: tag a test release whose
  `bootstrap.sh` fails, and press the button.

## What root starts as the app user

Root never reads or writes the NAS dataset itself, and never talks to the app's database as itself: `ls`, `find`,
`pg_dump`, `pg_restore`, `psql`, `python3` and the like are started **as the app user** (`as_app` in `lib.sh`). Such a
helper has the app's own user id, so the app, if it is ever taken over, could look at it and signal it. So a helper
gets nothing of root's:

- **no open file**: every descriptor but input, output and error output is closed first. Above all that is root's
  lock descriptors: with one of those the app could hold root's lock and stop backups, restores and updates;
- **no environment**: only `PATH` and `HOME=/var/lib/training`, plus what a call adds for its own command. The
  PostgreSQL programs need no variable: they use the local socket, and the role and the database are named on their
  command line;
- **no terminal and no input**: a session of its own, and `/dev/null` as input (the one helper that is fed through
  a pipe, the writer of a dump, says so);
- **no way up**: `--no-new-privs`.

A helper never outlives the script that started it: it is killed when the script is (a time limit, Ctrl-C).
What this does not change: the app user can still kill or stop such a helper (it has the same user id), so a
taken-over app can make any backup or update fail. And a helper's output still goes where the script's goes; by
hand that is your terminal. The kernel setting `kernel.yama.ptrace_scope` (1 or more) is what keeps another process
of the app user from using it: `cat /proc/sys/kernel/yama/ptrace_scope /proc/sys/dev/tty/legacy_tiocsti` should print
`1` and `0` in the container.

## How a secret travels

You type it into `set-secret.sh` (`read -s`, nothing on screen). It is checked (one line of printable
ASCII, no quotes, backslash, `$` or backtick) and written with the shell's own `printf`, so it never
shows up in a process list. A program that needs it is started by systemd (`systemd-run` with
`EnvironmentFile=`): systemd reads the file as root and hands the value to the program, which runs as
the app user. The value is never on a command line, in this shell or in a log.

The tunnel token travels differently, so that it is never in the environment or on a command line. It sits in its own
root-only file, `/etc/training/tunnel-token`. `bootstrap.sh` copies it, byte for byte, to `/etc/trailden-tunnel/token`
(root:trailden-tunnel 640, in a folder only root can write), and `trailden-tunnel.service` runs as the user
`trailden-tunnel`, which can read that copy and nothing else of ours. The program is started with
`--token-file /etc/trailden-tunnel/token`. systemd's own way of handing one service a file (its credentials) was tried
first, in v0.2.0 and v0.2.1: in the NAS's Incus container a service that isn't root could not read it ("permission
denied"). Cloudflare's own example puts the token on the command line, where `systemctl status` shows it: this does
not. The file holds the token without a line end because Cloudflare's page doesn't say whether a line end is trimmed.

## Downloads during setup

- Ubuntu packages through apt (signed by Ubuntu).
- uv from `github.com/astral-sh/uv` releases, pinned version and sha256 in `bootstrap.sh`.
- Python packages from PyPI, every one pinned with its hash in `uv.lock`.
- The code from GitHub over SSH, with GitHub's host key pinned in `/etc/training/known_hosts`.
- `cloudflared` through apt from `https://pkg.cloudflare.com/cloudflared`, checked with the key in `ops/keys/`.
  The version is not pinned: the first install takes the newest one. After that bootstrap asks apt for it again
  only if the installed program says a version older than 2025.4.0 (apt then installs the newest). It never does
  for a program that is new enough, and never for one whose version line it can't read (it warns instead).

## The signing key

`ops/keys/cloudflare-main.gpg` is the key of Cloudflare's package repository, from
`https://pkg.cloudflare.com/cloudflare-main.gpg` (the "Ubuntu 24.04 (Noble Numbat)" section of
`https://pkg.cloudflare.com/index.html`). It was downloaded once on 4 December 2026, so the NAS never downloads it.

| | |
|---|---|
| size | 2279 bytes |
| sha256 | `1bd95f4082b320d541bee351560fc2765aa9f9cd8efa4c9e32135e63f252721d` |
| primary key | `CC94B39C77AE7342A68B89628A682D308D4E5E73`, "CloudFlare Software Packaging 2025", RSA 4096, created 23 October 2025, no expiry |
| signing subkey | `06C89DB3B80A8F4349697C76029E1444B7D9F50F` |

Cloudflare publishes no fingerprint to check against, so the checksum is pinned here, in `lib.sh` and in a test:
bootstrap installs only a file with that checksum, and a test also reads the fingerprint with `gpg`. (The dev machine
holds a copy installed in April 2026 with the same checksum, which is the only independent check there is.)
Cloudflare rolled this key on 30 October 2025 and removed the old one on 30 April 2026, so it can happen again. Then
`apt-get update` fails with a signature error on every machine that has `cloudflared.list`. The fix is a new key file
with its new checksum in `lib.sh` and in the test, in a new release: the `packages` step brings the installed key
up to date before it runs `apt-get update`, so the new release is not locked out by the old key.

## Web address

The address `https://trailden.wolfsden.zone` works through a Cloudflare Tunnel: `cloudflared` runs in the container
(`trailden-tunnel.service`), connects **out** to Cloudflare, and hands each request to the web app on
`127.0.0.1:8000`. Nothing listens for the internet. The tunnel needs outbound port 7844, TCP and UDP.
The order below matters: the Access application comes first and the route last, so the address never points at the
app before the login is in place. The steps are from Cloudflare's pages as read on 4 December 2026:

- `https://pkg.cloudflare.com/index.html` (the package and its key)
- `https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/run-parameters/`
  (`cloudflared tunnel run --token-file`, which needs cloudflared 2025.4.0 or later; `--protocol`, default `auto`)
- Cloudflare's pages `create-remote-tunnel` (the dashboard steps for tunnels, the token and routes, last changed
  23 June 2026) and `remote-tunnel-permissions` (3 December 2026), and its "tunnel with firewall" page (port 7844).
  The facts were taken from those pages; their full addresses were not written down, so search for the names.

The steps, once:

1. **Access application.** In the Cloudflare dashboard: Zero Trust > Access controls > Applications > add an
   application, type self-hosted. Domain `trailden.wolfsden.zone`. Policy: action Allow, include your email. Login
   method: one-time PIN. Save it.
2. **Copy two things.** Open the application again (edit), go to Additional settings and copy the "Application
   Audience (AUD) Tag". Your team name is the first part of your team domain: the `myteam` of
   `myteam.cloudflareaccess.com`.
3. **On the NAS:** `ops/set-config.sh access`. Type the team name (or the whole domain), paste the AUD tag, type your
   email (more than one: separated by commas). It answers `Access settings saved`, restarts the web app and checks
   that it answers. Nothing is saved unless all three are good, and nothing you typed is printed back.
4. **The tunnel.** Dashboard: Networking > Tunnels > Create a tunnel > name it (`trailden`) > Create Tunnel. The page
   then shows an install command: **skip it, don't run it, don't paste it anywhere**, and click Continue. Open the
   tunnel > Overview > the "Tunnel token" card and copy the token.
5. **On the NAS:** `ops/set-secret.sh tunnel`. Paste the token (just the token: a line with spaces in it, like the
   install command, is refused). It answers `Tunnel token saved (N characters)`.
6. **On the NAS:** `ops/bootstrap.sh` again. The two new lines should read `tunnel package (cloudflared N.N.N): ok`
   and `tunnel (running, started): ok`.
7. **The route.** Dashboard: the tunnel > Routes > Add route > Published application. Subdomain `trailden`, domain
   `wolfsden.zone`, Service URL `http://127.0.0.1:8000` (not `localhost`: the app listens on IPv4 only). Add route. (There is also a "Protect with Access" switch on
   the route, which makes cloudflared check the Access token too. It is optional and not needed: the app checks the
   login itself.)
8. **Try it.** Open `https://trailden.wolfsden.zone` in a browser. Cloudflare asks for your email and sends a code;
   after that Trailden opens, and its Settings page says who you are. On the NAS, `ops/manage.sh status-report` should now say
   `login_configured: yes` and `tunnel: running`.

Later:

- **A new token:** `ops/set-secret.sh tunnel`, then `ops/bootstrap.sh` (it writes the tunnel's copy again and restarts
  the tunnel, because the file changed).
- **Switch the tunnel off:** `systemctl disable --now trailden-tunnel`. Deleting the token file alone does not stop it.
  To take the token off the container as well, delete both `/etc/training/tunnel-token` and its copy
  `/etc/trailden-tunnel/token`.
- **The test drop-in made by hand on 8 December** (the fixed user, before this release) is no longer needed: the unit
  file now does the same. Once `ops/bootstrap.sh` has installed this release's unit file, remove it with
  `rm -r /etc/systemd/system/trailden-tunnel.service.d && systemctl daemon-reload` (only that folder: the setup never
  writes drop-ins). The running tunnel goes on; the next restart uses the unit file alone.
- **A newer cloudflared:** `apt-get update && apt-get install --only-upgrade cloudflared`, then
  `systemctl restart trailden-tunnel`. Bootstrap installs the program when it is missing or older than 2025.4.0 and
  leaves it alone otherwise, also when it can't read its version (the `tunnel package` line then says so).
- **Don't paste `systemctl status trailden-tunnel` or journal lines** without reading them first: the program's own
  messages are not filtered. What is safe: the lines `bootstrap.sh` prints, and `ops/manage.sh status-report`.
- **The status page and report** have a `tunnel` line: `running`, `not running` (the unit is there and isn't running:
  a problem), `not set up` (no unit yet) or `unknown` (systemd could not be asked). It says whether the service is up, not
  whether Cloudflare accepted it.

## Weight and sleep from Withings

Only if you want the scale's weights and the nights of the sleep mat by themselves: the page "Weight" also works with weights you type in. The page "Sleep" shows them, and the nights of a ResMed card.

**Who can:** it is free for Withings accounts made before 13 October 2026. A newer account needs their paid Withings+. Their terms of that date
are kept in the vault.

**Never give an AI (Claude, for example) anything that comes from Withings.** Their terms (11.2) forbid it: no weight, no night, no count, no line of
output that holds one. Below it says each time what you may paste.

1. **Make the free developer app** (once). At https://developer.withings.com sign in with your Withings account, open the Developer
   Dashboard and create an application for the **public API** (free, no contract, their European servers). It asks for a name and a
   description (anything, for example "Trailden", personal use) and for the return address, also called callback or redirect URI. That one must be
   exactly:

   `https://trailden.wolfsden.zone/withings/return`

   We could not see the form without an account, so its fields may be named a little differently. If it refuses the address because it
   "can't be reached" (Cloudflare Access answers in the app's place), stop there and tell Claude: nothing is broken.
2. It shows a **client id** and a **client secret** (perhaps called consumer secret).
3. **On the NAS:** `ops/set-secret.sh withings`. Paste the two when asked; nothing shows on the screen. Safe to paste into the chat: what it
   prints (two lengths of your own keys, two restarts; nothing from Withings).
4. **Try them, before anything of yours is asked for:** `ops/manage.sh withings_check`. It reads the weights and the nights of Withings' own demo account (made-up data) and
   stores nothing. **Don't paste what it prints.** In the chat, say in your own words whether it ended with `OK`. If it didn't, you may paste the
   one line with `FAILED` in it (our own words and codes), and no other.
5. **In the app:** Settings, "Connect Withings". **Look whose Withings account it is** before you allow anything: if somebody else in the house
   is signed in there in this browser, their weights and nights would come in as yours. (It happened? Disconnect, choose to delete them, sign out at
   Withings, connect again.) It asks for two permissions: your measurements, and your activity (sleep is part of it). Without the
   second one the weights come and the nights don't; Settings then says so and lets you connect again. Don't stay on the page for long.
   You come back to Settings, and the whole history is fetched. Many years of nights may take a few hours, a part every ten minutes. After that the app
   asks at 9 and at 21, or when you press "Fetch now". Open Sleep or Home before last night is there, and it asks for it too (at most every 30 minutes).

**Connected already, from before the sleep page?** There is nothing to do: you allowed both permissions then. The nights come with the first fetch after
the update, at 9 or at 21, or at once with "Fetch now" in Settings. If Settings says that Withings doesn't let the app read your sleep, connect again there.

Withings keeps who weighed how: weighings it isn't sure are yours are left out and counted. Say in the Withings app that one is yours and
it comes with the next fetch. One you delete there goes here after two fetches in a row without it. Weights that another app hands to
Withings (Apple Health, for example) are in its list too, and come along.

**If it fails**, paste these two. They hold ages and our own codes only: nothing Withings sent, no count, no name, no key:

```
/opt/training/app/ops/manage.sh status-report
journalctl -u trailden-web -u trailden-worker --since -2h --no-pager | grep -i withings | grep -v withings_status
```

### What is encrypted, and what is not

Withings' terms (10.1, 10.2) ask for it, for the data and the login.

| | |
|---|---|
| Encrypted | each weight of the scale, each night of the mat (its times and all its numbers), and the login's file. Changed, or moved to another day's row, it doesn't open |
| Readable | when each of those weighings was, on which date each night ended, and Withings' number for each (the app finds and orders the rows by them); how many a fetch brought; a hash of Withings' number for you |
| Encrypted, not Withings' | what you type in on the page "Health". Readable of it: which of the six it is (height, blood pressure, cholesterol, blood sugar, smoking, food) and its day |
| Readable, not Withings' | the weights you typed in yourself. They never need the key |

- **The key** is `TRAILDEN_ENCRYPTION_KEY` in `/etc/training/secrets.env`. `ops/bootstrap.sh` makes it once, so every update does if it is missing.
  It is never printed, and in no dump. The status report says only `encryption_key: there` or `missing`.
- **Keep a copy of the key.** What comes from Withings can be fetched again. What you typed in on "Health" can't: without the key you type it
  in again. Never put it into the chat with an AI, a mail, or git: with the key and a dump, anybody can read those values.
  1. In the container, as root (`ssh truenas`, then `sudo incus exec training -- bash`), this shows one line, `TRAILDEN_ENCRYPTION_KEY=` and the
     key. Put the whole line into your password manager:

     ```
     grep '^TRAILDEN_ENCRYPTION_KEY=' /etc/training/secrets.env
     ```
  2. Check the copy. Copy the line from your password manager, run this, paste, and press Enter (nothing shows while you paste). It says
     `the copy is right`, or `the copy is NOT right`: then do step 1 again.

     ```
     read -rs copy; [[ -n $copy && $copy == "$(grep '^TRAILDEN_ENCRYPTION_KEY=' /etc/training/secrets.env)" ]] && echo 'the copy is right' || echo 'the copy is NOT right'; unset copy
     ```
  3. `clear` takes the key off your screen.
- **Lost or changed key:** nothing breaks. Weight, Sleep, Health, Home and Settings say what can't be read.
  - **You have the copy:** put it back before you type anything in on "Health". In the container, as root: `nano /etc/training/secrets.env` (if
    there is no nano: `vi /etc/training/secrets.env`, `i` to type, then Esc, `:wq` and Enter to save), replace the line that begins with
    `TRAILDEN_ENCRYPTION_KEY=` (or add it, if it is missing) with the one from your password manager, save, then
    `systemctl restart trailden-web trailden-worker`. Use the editor: a command line would stay in the shell's history. "Health" shows your
    values again. What was typed in or fetched with the other key in between can't be read then, and a value like that hides the older one of its
    kind. Remove it on "Health" ("Typed in by you"), and the older one counts again; or type it in again. Connect Withings again if Settings says so.
  - **You don't:** connect Withings again in Settings (everything is fetched again and stored with the new key), and type in the values on
    "Health" again. The old rows stay there, marked, until you remove them.
- **Older dumps** (made up to v0.7.0) hold the scale's weights in the clear until they are rotated away: the nightly ones after 14 days, but the
  newest of each month stays for 12 months; the ones before an update after five more updates; the ones before an import after three more, and
  the very first of those is never deleted. They are in `/srv/training/data/backups`; copies and snapshots you made of that folder are yours to
  delete. An older dump that is restored is encrypted again by itself.

### Later

- **New client secret at Withings:** step 3 again, both values. The connection stays.
- **Disconnect** in Settings forgets the login, asks whether to keep the weights and the nights, and tells Withings to take the permission back. When
  Withings can't be told, the page says so: then the Withings app, your profile, the apps that are linked. It ends this app's access as a whole: a
  second copy of the app with the same client id would have to connect again too.
- **After a dump was restored** (`ops/restore.sh`): the login is not in it. A dump from before you connected: the app deletes the login's file by
  itself within five minutes; connect again. A newer one goes on as it was.
- **Going back to a release from before the weights** (an update that is rolled back by hand): the older app runs on the newer database and
  leaves the weights alone. Only a restore of an older dump loses what was typed in since; the scale's weights are fetched again.
- **Going back to v0.9.2** (before the page "Health"): it runs on the newer database and leaves what you typed in there alone. The next update shows it again.
- **Going back to v0.7.2** (before the sleep): it runs on the newer database, goes on with the weights and leaves the nights alone. The next update goes on where it was. If you disconnect in
  between and choose to delete, the nights go within five minutes of that next update.
- **Going back to v0.7.0** (before the encryption): it runs on the newer database and shows the weights you typed in. It can't read the encrypted
  login, so it asks you to connect Withings again; then it has the scale's weights again, in the clear. The next update encrypts them, and the login,
  within five minutes, and nothing is there twice. (An update that fails and goes back by itself may ask for the same new sign-in.)

## What the status page reads

Root writes small files in `/var/lib/trailden-state` and the web app only reads them. The folder is root's own: the app user can read
it and cannot write a file there, replace one or put a link in it. Every file is `key=value` lines of fixed
words, release tags (`vN.N.N`) and numbers, and the web app believes a file only if it is exactly that: the keys in this
order, every value of exactly its shape, at most 512 bytes, a plain file (never a link), ASCII. A file that isn't there
reads as `never`; anything else that is wrong reads as `unknown`. Nothing of a file is ever shown as text.

| File | Keys | Written by |
|---|---|---|
| `/var/lib/trailden-state/update-available` | one line: the newest release tag the last check found (`v0.10.0`) | `update.sh --check` |
| `/var/lib/trailden-state/update-check` | `time`, `outcome` = `ok`, `fetch_failed` or `no_tags`, `step` = `none`, `fetch` or `tag_moved` | `update.sh --check` |
| `/var/lib/trailden-state/update-result` | `time`, `from`, `to`, `outcome`, `step`, `restored` | `update.sh` |
| `/var/lib/trailden-state/backup-result` | `time`, `outcome` = `ok`, `dump_failed` or `write_failed`, `kind` = `nightly`, `pre-update` or `pre-import`, `size_mb`, `kept` (dumps in the manifest), `unlisted_files` (dump-shaped files in the folder that the manifest does not list) | `backup.sh` |
| `/var/lib/trailden-state/restore-test-result` | `time`, `outcome` = `ok`, `count_mismatch`, `restore_failed`, `no_backup` or `no_space`, `tables`, `mismatched`, `mismatched_tables` (names, comma separated; `odd_name` and `private_table` stand for names that are not written), `migrations` = `same`, `differ` or `unknown`, `unlisted_files` | `restore-test.sh` |
| `/var/lib/trailden-state/backups` | the manifest (not read for its words: the status page counts the dumps it lists that are in the folder) | `backup.sh` |

`update-result`'s `outcome` is one of `running`, `updated`, `updated_with_warning`, `current`, `refused`, `rolled_back`,
`rollback_failed`, `bad_request` and `busy`; its `step` is the part of the update that stopped (`fetch`, `tag_moved`, `tag`,
`dirty`, `backup`, `checkout`, `bootstrap`, `restore`, `rollback`; also `request` and `lock`, and `none`; for
`updated_with_warning` the optional step that failed, `recompute`, `tunnel_package` or `tunnel`); `restored` says whether the
database was put back from the dump. `rollback_failed` with the step `none` is an update that was **cut off** (the
container was restarted, or `update.sh` was stopped or killed): nothing was rolled back. See "If an update was cut off". The status report (`ops/manage.sh status-report`) has the lines
`update_available`, `last_update`, `last_check_age`, `last_backup`, `backups_kept` and `last_restore_test` (and two for the Garmin sync and
two for Withings, which come from the database: see "The Garmin sync" and "Weight and sleep from Withings"). These are
problems: a backup that never ran, failed, can't be read or is more than 36 hours old; no dump in the folder; a restore
test that failed or is more than 45 days old; an update whose rollback failed, or that was cut off. A restore test that
has never run is not (the first one runs on the first of the month).

`update-result` is also the only record of an update that failed, and what is in a request is up to the app. So a
request that changes nothing never wipes that record. While the file says `rollback_failed`, no answer to a request is
written into it (`busy`, `bad_request`, `refused`, `current`): the answer is still printed (the journal of
`trailden-update.service`) and noted in the update log. While it says `rolled_back`, `busy` and `bad_request` are not
written; an update request that is refused is, so that the button does not seem to do nothing, and the next update that
really starts (it has taken its dump and is about to switch the code) replaces it.

While the file says `rollback_failed` (also the record of an update that was cut off, step `none`), "Update to vN.N.N" from
the page is **refused** and does nothing at all: no fetch, no dump, no checkout. After a rollback that failed, the database
may be half-migrated or even empty, and an update on top would take its pre-update dump of that and, if it worked, write
`updated` over the only sign that something went wrong. The refusal is in the journal of `trailden-update.service` and in
the update log; the record stays. "Check for updates" still runs. Only `ops/update.sh vN.N.N` run by hand replaces the
record: that is how you clear it once the app is right again (see "If an update fails").

## Updates

The status page has an "Updates" box with two buttons. The web app can't run code as root, so a button only leaves a note:

1. "Check for updates" writes `check`, and "Update to vN.N.N" (shown only when the last check found a newer release) writes
   `update vN.N.N`, as one line in `/var/lib/training/update-request`. The line is written to a temporary name and linked
   into place, which fails when a request is already there (the page then answers 409; the waiting one is kept). The page only offers the release it read itself from `update-available`, and refuses any other version
   in the form.
2. `trailden-update.path` sees the file and starts `trailden-update.service`, which runs `ops/update.sh --from-request` as root.
3. `update.sh` takes the note first of all: it reads it (at most 64 bytes, ASCII, and only if it is a plain file: it is opened
   without blocking and without following a link, so a pipe or a link planted there can't hang root or lead it anywhere,
   and the read has a time limit) and deletes it, before the lock and before anything else that can fail, so the path
   unit can't start it again and again. Only two
   exact shapes are accepted. An update request is only believed when it names **the newest release root's own fetch
   finds** and that release is **newer than the one running**: a forged note can't send the app back to an old release.
   By hand (`ops/update.sh vN.N.N`) any release that exists is allowed.
4. If another update or check holds the lock, the request is answered with `busy` and dropped: press the button again.
   (`busy` is not written over the record of an update that failed: see "What the status page reads".)
   The same goes for an update request while `ops/bootstrap.sh` runs by hand (a check is not held up by that). If
   the lock can't be used at all (`/run/trailden` isn't root's own folder), that is a refusal at step `lock`, not `busy`.
   The page itself also refuses a button press (409) while a request is waiting or an update is running, and for 15
   seconds after its last press (its own record, `/var/lib/training/update-request-sent`; root never reads it). While
   `update-result` says `rollback_failed`, the page offers no "Update to" button and refuses a press of it too (409);
   "Check for updates" still works.
5. If the path unit is down, nothing picks the request up, and it stays in the folder: the page says "A request is
   waiting" and shows no buttons. Run `ops/update.sh --from-request` as root to take it by hand (or delete
   `/var/lib/training/update-request`), and look at `systemctl status trailden-update.path`. systemd stops the
   watching by itself when the service was started more than **100 times in a minute**. Pressing buttons never gets
   there. What does: a program that writes requests one after the other (the app, if it is ever taken over; then
   the watching stops, which ends that), a request that can't be removed, or an `update.sh` that can't start. To watch
   again: `systemctl reset-failed trailden-update.service trailden-update.path; systemctl restart trailden-update.path`
   (`ops/bootstrap.sh` restarts the path unit too). Updates by hand (`ops/update.sh vN.N.N`) and the daily check do
   not need the path unit.

`trailden-update-check.timer` runs `ops/update.sh --check` every day at about 06:00. It only fetches the tags
(`git fetch --tags --prune --prune-tags`, through the read-only deploy key) and notes the newest tag of the shape `vN.N.N`,
by version order (`v0.10.0` is newer than `v0.2.0`). Other tags are ignored.

An update, step by step (each step has a name in `update-result`):

1. `fetch`: fetch the tags. The tag has to exist now. (`tag`: or it is refused.) A fetch that fails because a release tag
   was moved on GitHub is `tag_moved`: see "If a release tag was moved".
2. `dirty`: a checkout with local changes is refused.
3. `backup`: `ops/backup.sh --before-update`, a dump labelled `-pre-update`. No dump, no update. `backup.sh` says which file it
   made (through a file of root's own); that exact file is what a rollback restores, never "the newest pre-update dump in
   the folder".
4. `checkout`: check the tag out (detached).
5. `bootstrap`: run **the new checkout's** `ops/bootstrap.sh --non-interactive`: packages, migrate, services, health.
   Exit code 0 is `updated`. Exit code **3** means only the optional steps (the recompute, the tunnel's package or the tunnel) failed: the
   app, the worker and the database are fine, so that is **not** a failed update and never a rollback. The outcome is
   `updated_with_warning` and the step names what failed (`recompute`, `tunnel_package` or `tunnel`); the status page says so in words. Look
   at the end of `/var/log/training-bootstrap.log` and run `ops/bootstrap.sh` again by hand. Any other failure is rolled back.
   The first update to the release that added the `recompute` step runs the old `update.sh`, which doesn't know that
   word: a failed recompute shows there as a warning at `bootstrap` instead.
   Mind where you can read that warning: the page that shows the warning is reached through that very tunnel. If the
   tunnel is what failed, the page does not open from outside at all, and you see the warning only on the NAS:
   `ops/manage.sh status-report` (the lines `last_update` and `tunnel`).

Every step that can hang has a bound (fetch 2 minutes, a bootstrap 15, a dump or a restore 30; the processes it started
are killed with it), so a hang is a failure that gets rolled back, not a kill of the whole update. The unit's own
`TimeoutStartSec` (2 hours) is only the last stop. An update that is **killed as a whole** (that last stop, a restart
of the container, `systemctl stop trailden-update`, a kill for memory) is not rolled back: nothing is left running
that could. See "If an update was cut off".

If step 4 or 5 fails, the update is rolled back: if the new release's bootstrap was cut off, `trailden-migrate.service` is
stopped first; the old commit is checked out again; the pre-update dump is restored
(`ops/restore.sh --yes --db-only`, which first checks it against the manifest and its sha256) **when the database may have
been changed** (the three cases are listed below); then **the old checkout's** `bootstrap.sh --non-interactive` runs
(its exit code 3 counts as fine here too), which puts the old packages, the old migrate and the old services
back; then the web app and the worker are **restarted and asked** (`/healthz`), because the old bootstrap restarts them
only when something changed, and a new release that failed early left them running with the new code in the virtualenv. The
outcome is `rolled_back`; the step says where it failed. Why not always restore: a failed update may have
changed nothing in the database, and a restore throws away the minutes of data since the dump. Why the restore is
database-only: the virtualenv holds the *new* release's code until the old bootstrap syncs it, and `migrate` run from
there would apply the new migrations to the restored database again. If the restore or the old release's bootstrap
fails too, the outcome is `rollback_failed` and the services may be stopped: see "If an update fails".

### What rolls an update back, and what does not

An update is rolled back when:

- the checkout of the new release fails (step `checkout`);
- any core step of the new release's `bootstrap.sh` fails (step `bootstrap`). That is every step but the three optional
  ones (`recompute` and the two tunnel ones): `packages`, `uv`, `user`, `state`, `python`, `database`, `updates`, `secret key`, `encryption key`, `app config`, `release`,
  `migrate`, `services`, `timers`, `health`, `secrets`. The health check is only one of them;
- the new release's bootstrap does not end within 15 minutes, or is killed (step `bootstrap` too). A tunnel step
  that **hangs** until then is a rollback like any other; in practice that can only be `apt-get` installing
  `cloudflared`. Only a tunnel step that *fails* is a warning.

It is not rolled back when:

- only the tunnel steps failed: `updated_with_warning`;
- it was refused before anything was changed: `refused` at `fetch`, `tag_moved`, `tag`, `dirty`, `backup` or `lock`, or
  `busy` (another update or check, or a `bootstrap.sh` run by hand, was running);
- `update.sh` itself was killed. Then nothing is left to do a rollback: see "If an update was cut off".

In a rollback the database is put back from the pre-update dump when one of these is true:

- the list of applied migrations is not what it was before the update. What is compared is the list of names in
  `django_migrations` (app and migration), not the tables themselves: a migration that changes no table counts, a
  change made outside a migration does not;
- that list can't be read, before the update or after it: the database did not answer at that moment, or the program
  that reads it was killed. It runs as the app user, so an app that was taken over can force a restore this way;
- the new release's bootstrap was cut off (its 15 minutes, or a kill). Nobody knows then how far its migration
  got, so the dump is always restored. This costs the data written since the dump (minutes), also when the hang was
  in a step after `migrate`.

In every other rollback the database is left as it is.

`update.sh` is never changed under its own feet: every line is in a function and the last line runs `main` and exits,
because `git checkout` replaces the file while it runs. The detail of every step goes to `/var/log/training-update.log`.
What `update.sh` prints, and writes to `update-result`, is fixed words and release tags only. A log that can't be written to
(a full disk) is replaced by nothing, for `update.sh`, `backup.sh`, `restore.sh` and `restore-test.sh` alike: it never stops an
update, and above all never a rollback. That also holds when the disk fills up **during** an update: what the scripts
`update.sh` starts print (`backup.sh`, `bootstrap.sh`, `restore.sh`) goes through a pipe into the log, and a line
that can't be written there is dropped instead of ending the script that printed it. What a full disk still does: the
steps themselves may fail (a dump, `uv sync`), and `update-result` is on the same disk, so the page may go on saying
`running` (then see "If an update was cut off").

**The first update to the release that has the `/var/lib/trailden-state` folder.** The `update.sh` that runs it is still the
old one, held in memory: it writes its result to the old place (`/var/lib/training/update-result`), which the new web app no
longer reads, so the status page says `none yet` until the next update or check (and a new `update-check` after the next daily
check). The old `update.sh` also treats exit code 3 as a failure; the new `bootstrap.sh` exits with 3 only when the tunnel steps
failed, so if they do on that one update it is rolled back as before. The old dumps in the backup folder are not in the manifest
(see "Backups"); the pre-update dump of that update is made by the old `backup.sh` and isn't either, and the old `restore.sh`
restores it by itself. The new `bootstrap.sh` removes the old files in `/var/lib/training` (step `state`).

**The first update to a release that changes `update.sh`.** The same holds every time: the `update.sh` that runs an update
is the one of the release you are coming **from** (it is held in memory), while the `bootstrap.sh`, `manage.sh` and `lib.sh`
it starts are the new release's. For the release that brought the `trailden-migrate` unit and the bootstrap lock held by
the update, that means, for that one update only: the update does not hold the bootstrap lock (don't run
`ops/bootstrap.sh` by hand while it runs: the update would be rolled back, or end as `rollback_failed`, as before); and if
the new release's bootstrap runs into its 15 minutes, the old `update.sh` does not stop `trailden-migrate.service` and
restores the dump only when the list of applied migrations has changed by then. After such a rollback look yourself:
`systemctl is-active trailden-migrate` (see "If an update fails", point 4). The other things `update.sh` itself does
since that release are not there for that one update either: a full disk can still end `restore.sh` in the middle of
its rollback, its own `busy` or `bad_request` can still replace an older record, and an update request on top of a failed
rollback is not refused. The new `update.sh` runs from the next check or request on.

The first release that has these scripts has to be installed by hand (the old checkout has no `update.sh` yet):
`git -C /opt/training/app fetch --tags && git -C /opt/training/app checkout vN.N.N && /opt/training/app/ops/bootstrap.sh`.
After that, updates come through the page, or `ops/update.sh vN.N.N`.

To release: tag a commit `vN.N.N` and push the tag. The NAS notices it at the next check.

## Backups

`trailden-backup.timer` runs `ops/backup.sh` every night at 03:30 (up to 15 minutes later; a night missed because the box
was off runs at the next start). The dump is `pg_dump --format=custom` of the `training` database, made logged in as the app's own database role (not as
PostgreSQL's superuser: what is in the database is the app's), written into a temporary name by the app user, **read back
completely** (`pg_restore -f /dev/null` as the app user reads every block; the table of contents alone would not notice a file
cut short), made mode 640, renamed to
`/srv/training/data/backups/trailden-<UTC yyyymmddTHHMMSSZ>.dump` and **entered in the manifest**, `/var/lib/trailden-state/backups`
(root's own: the app user can't write it). The size and sha256 in the manifest are **root's own**: root takes them from the
bytes on their way from `pg_dump` to the file, not from the file afterwards. After the rename the file in the folder must have
exactly that size and sha256; if it hasn't (the app put another file in its place while it was written, or the disk did not
keep it), it is removed, nothing is listed and the run is a `write_failed`. The update's dump has `-pre-update` before `.dump`, and the one
`ops/import.sh` takes before the real import of both exports (`ops/backup.sh --before-import`) has `-pre-import`. If the manifest can't be written
the new dump is removed again and the run is a `write_failed`. `pg_dump` has a time limit of its own, **10 minutes**: a
dump that hangs (a lock it waits for, a stalled disk) fails as `dump_failed` and gives the database lock back, instead of
holding it until the unit's hour is up. The limit runs as the app user, like `pg_dump` itself, so a taken-over app can
stop it too: such an app can make any backup or update fail (see "What root starts as the app user").

**The backup folder belongs to the app user, so a file in it proves nothing.** Only dumps the manifest lists, whose size and sha256
still match (read as the app user, only as a plain file: a link or a pipe in its place is refused, never waited for), are
restored, tested or rotated away. Any other dump-shaped file is **never deleted and never restored**, and is counted as
`unlisted_files` in `backup-result` and `restore-test-result`. A listed dump that has changed is not rotated away either, and
leaves the manifest. What a listed dump proves is that its bytes are the ones `pg_dump` sent to root, nothing more: what is
in them is the app's own database, which an app that was taken over can change before the dump. What this stops is a crafted
or swapped file being put to use by root, whenever it was put there; it does not stop the app user
deleting dumps (it owns the folder: the NAS dataset's snapshots are the protection there).

`restore.sh` takes its two locks (the update lock, then the database lock) first, then checks the file against the manifest,
then loads it while it still holds both. So the rotation of a backup can't remove the file in between, and a file that changed
while `restore.sh` waited for the locks is refused, with nothing touched. (Without `--yes` the file is also looked at once
before you are asked to type `RESTORE`, so a wrong file is refused at once; the locks are taken only after you have answered,
so an open question never holds up a backup or an update.) One gap is left: the time between that check and the load, while
the services are stopped and the database is made again (seconds, or longer if a service is slow to stop). A file swapped in that moment is loaded, as the app's own
database role, so it can do no more than the app could do to its own database anyway.

**If a load fails**, the live database is already gone: it stays **empty**, and the web app, the worker and the tunnel stay
stopped (nothing half-restored ever runs). Read why at the end of `/var/log/training-backup.log` (as root; don't paste it
without reading it first). Then run `ops/restore.sh` again with the same dump once the cause is gone, or with the next newest
listed dump (`ls -l /srv/training/data/backups`). If no listed dump will load, see "After a disaster" (`--unlisted`). Don't run
`ops/bootstrap.sh` or start the services before a restore has worked: on an empty database they would set up a new, empty app.

Rotation runs after a good dump only, so a failing night never shrinks the stock. That is by design, and it has one
consequence: when the dataset is full, the dump fails, so nothing is rotated and nothing is freed, and backups stop for
good until you delete files by hand (`backup-result` says `dump_failed` every night). It goes by the date **in the file name** (of the
dumps the manifest lists), and
touches only names of exactly that shape (anything else in the folder is left alone):

- the newest 14 nightly dumps,
- and the newest nightly dump of each of the 12 newest months that have one (the current month is one of them; a gap
  in the backups doesn't cost the history before it),
- and, apart from those, the newest 5 pre-update dumps,
- and the newest 3 pre-import dumps (the ones taken before a real import of both exports), and the oldest
  pre-import dump, which the rotation never deletes: the way back to before an import that took more than one run
  (see "The real import of both exports"; delete it by hand when you no longer need it).

The dump the monthly restore test takes (`--fresh`) is a nightly dump like any other: it counts among the 14. Only
dumps the manifest lists, and whose content is unchanged, are ever deleted. So the dumps that were in the folder before
the release that brought the manifest are never rotated away: delete them by hand when you are sure you don't need them.

If the folder can't be listed right after a good dump (the app user closed it for a moment, or the dataset had a hiccup),
nothing is rotated and no entry leaves the manifest: a listing that failed is never taken for an empty folder. The line then
says `not rotated: the backup folder could not be listed`, `kept` in `backup-result` is the number of dumps the manifest lists,
and the next good night catches up. A restore test that can't list the folder is a `restore_failed`, never a `no_backup`.

**Secrets are not in a dump.** They are in `/etc/training` (the Garmin key, the tunnel token, the Access settings), on the
container's own disk: type them again after a disaster. The folder is on the NAS dataset, so the dumps survive the loss of the
container, and the dataset's snapshots cover them.

`trailden-restore-test.timer` runs `ops/restore-test.sh --fresh` on the first of every month at about 05:00. It takes a new
dump (so the one it tests is seconds old), checks that the disk of PostgreSQL's data folder has at least **twice the live
database's size** free (else the result is `no_space` and nothing is restored: a full disk would stop the live database too),
restores the dump **as the app user** into the scratch database `trailden_restore_test` (always dropped
again, even after a failure; one left by a test that was killed hard is dropped first, before the space check), and compares the number of rows of every table with the live database, and the list of
applied migrations. The tables that change every minute are left out: `procrastinate_*` (the job queue) and
`core_workerheartbeat`. Any other table that gets a row between the dump and the count shows as a `count_mismatch` that is
not one: the live database is counted minutes after the dump. Fine today (only those two tables change on their own);
it will start to happen once a nightly job writes while the test runs (about 05:00 on the 1st), and then that table has
to be added to that list (`busy` in `ops/restore-test.sh`). The counts are asked for as the app user too. The result is `ok`, `count_mismatch` (with the table names
and numbers, never row contents; of the weights from Withings, the nights of the mat and the machine, and what you typed in on "Health" only that the
two differ: no name, no number, and `private_table` in the result file), `restore_failed`, `no_backup` (no dump in the manifest, whatever else is in the folder) or
`no_space`. Table names are the app's, so only a name made of `a-z`, `0-9` and `_` is ever shown: a table with any other name
counts as one that differs, is named `odd_name`, and nothing of its name or count is printed.
After that (also after a test that failed) it reads **every** dump the manifest lists, the newest first, and prints one
more line: `listed dumps (N read, all match): ok`, or how many no longer match their record (a dump the app user, or the
disk, spoiled after it was made: it still counts in `kept`, and `restore.sh` would refuse it on the day you need it). It
prints numbers only, never names, and stops reading after 15 minutes in all (the rest is counted as not read). The status
page does not show this line: read it in `journalctl -u trailden-restore-test` or at the end of the backup log. Without `--fresh` it tests the newest nightly dump, so a row added since shows as a mismatch:
run `ops/backup.sh` first if you want to try it by hand.

## Describing an export

Before the importers for the Strava archive and the Garmin export are written, the real layout of both has to be known.
`ops/inventory.sh` unpacks one ZIP and makes a report that says what is in it **without any name, date, place, id or
value from your files**, so you can paste it into the chat. The files never leave the NAS.

1. Drop the ZIPs into the **training-inbox** share (the inbox, `/srv/training/inbox`). Don't rename them for this.
2. In the container, as root (`ssh truenas`, then `sudo incus exec training -- bash`), from `/opt/training/app`:
   ```
   ops/inventory.sh             # the list
   ops/inventory.sh 1           # the report for #1
   ```
   The list has two parts. The first (`#1   812 MB  .zip`) holds no names and is safe to paste. After the line
   "FILE NAMES BELOW: FOR YOUR EYES ONLY" come the file names, because you need them to pick one: **do not paste
   those**. You can also give the file name instead of the number (a plain file directly in the inbox, not a link).
3. Wait: a big export takes minutes (about 0.1 s for each one-hour activity file, and the disk). It prints the report
   and then where it saved it. **Paste the report** (everything from `TRAILDEN INVENTORY` on). It is also saved as
   `/srv/training/data/unpacked/<UTC time>.inventory.txt` and `.json`.
4. If it says a limit was reached (`total_too_large`, `member_too_large`, `ratio_too_high`, `too_many_members`) it names
   the flag that raises it, for example `ops/inventory.sh 1 --max-total-gb 200`. Any other refusal is a rule (an odd
   name, a link, an encrypted member): paste the lines, nothing was written. If it stops at exit 1 with no lines from the
   program (the memory limit of 3 GB), run it again with `--memory-gb 6`. Exit 1 after `"error": "interrupted"` is the
   4-hour limit; exit 255 is a kill. (`systemd-run --wait` passes on the program's own exit code, but a unit stopped by its
   memory or time limit gives 1, and one killed by a signal 255: never 137, as this page said before.) If it stops after
   the unpacking, the script says where the files are (`rm -r` that folder when you are done).
   Column names and JSON keys are shown only when they are generic English words from a fixed list (`Elapsed Time`,
   `avgHr`); a column in another language, or any name with a digit, shows as `<cell 4-8 chars>` or `<key>`. Column names
   are not personal: tell Claude the ones you want to know about and the list can be extended.
5. When done, delete the unpacked copy: `rm -r /srv/training/data/unpacked/<UTC time>` (and the two report files).

What the script does: reads the inbox as the app user, takes a lock (one at a time), removes any `.partial-*` folder a
killed run left, and starts `trailden-engine inventory` as uid 568 with `systemd-run` in a sandbox (man 5 systemd.exec),
under the unit name `trailden-inventory` with the fixed description "Trailden inventory of an export":

- files: `ProtectSystem=strict` with only `/srv/training/data/unpacked` writable, the inbox `ReadOnlyPaths`, and out of
  sight (`InaccessiblePaths`, each with `-` so a path that is not there is skipped) the database socket
  `/run/postgresql`, the app's home `/var/lib/training` (the Garmin token cache) and the backups
  `/srv/training/data/backups`; working folder `/`; `PrivateTmp`, `PrivateDevices`, `ProtectHome`;
- network: `PrivateNetwork=yes` and `RestrictAddressFamilies=~AF_UNIX AF_INET AF_INET6 AF_NETLINK AF_PACKET` (no local, network,
  netlink or raw socket, so no peer login to the database either). Not `RestrictAddressFamilies=none`: the NAS's
  systemd 255 refuses `none` for a unit started on the fly ("Failed to set unit properties: Invalid argument", 8 Dec);
- the web unit's other hardening lines: `NoNewPrivileges`, `SystemCallFilter=@system-service`,
  `SystemCallArchitectures=native`, `MemoryDenyWriteExecute`, `ProtectKernelTunables`, `ProtectKernelModules`,
  `ProtectControlGroups`, `RestrictNamespaces`, `RestrictSUIDSGID`, `RestrictRealtime`, `LockPersonality`, `UMask=0027`;
- resources: `MemoryMax=3G` (`--memory-gb N`) with `MemorySwapMax=0` (a memory bomb is stopped, not swapped),
  `LimitCORE=0` (a crash dump would hold file contents), `TasksMax=64` and a 4-hour limit.

The program gets the ZIP's path on its standard input (`--archive-from-stdin`), never on its command line: systemd writes a
transient unit's command line to the journal (as its description, when none is given) and `systemctl status` shows it, and
Strava names its ZIP after the athlete's id (review 1-4, A10/N5). The ZIP itself is not handed over open: root's shell can't
read the inbox (its ACL names only `apps` and your own user), so the program opens it as uid 568, as before.

When systemd stops the unit (the script's Ctrl-C or SIGTERM, or the 4-hour limit) the program turns the SIGTERM into a
normal exit, so a half-made `.partial-*` folder is removed (a second stop while it is being removed is ignored); only a kill
by force (or the memory limit) leaves one, and the next run removes it. It never prints the ZIP's name after the list. The
rules of the unpacking and of the report are in `engine/README.md`, "Archives and the inventory". Even so, read the report
before you paste it: it shows CSV column names and JSON keys that are generic English words from a fixed list (see "What
still passes" there).

If your ssh session drops while it runs (a hang-up), the script does what Ctrl-C does: it stops the unit. Then it says so,
and where the unpacked folder is, if the terminal still takes it, and ends with exit 129. The unpacked folder stays, as after
Ctrl-C (an inventory keeps its files on purpose). Nobody may read that message, so the next `ops/inventory.sh` or
`ops/import.sh` names every unpacked folder it finds at its start (`unpacked folders left from an earlier run ...: N`, and
the `rm -r` line that deletes them) and deletes none: delete them when you are done with the report. The line also names
the folder of an inventory that ended well, which you are to delete yourself.

What only the NAS can prove: that every sandbox property is accepted inside the Incus container and that Python, numpy and
the FIT SDK still run under them (the web and worker units already use most of the hardening lines on the NAS;
`InaccessiblePaths`, `RestrictAddressFamilies`, `MemorySwapMax` and `LimitCORE` are new here, and the tests only check
that the script asks for them: if systemd refuses one, the script says `inventory (#N): FAILED` and the exit code, and that
property is the first suspect); that `MemoryMax`, `MemorySwapMax` and `TasksMax` are enforced inside the Incus container
(cgroup v2 limits can need the container's delegation; if not, the script still runs, without the limit, and says nothing);
that uid 568 can read the inbox files through the NAS ACL and write the `unpacked` folder; how long a real export takes;
and what the two real exports hold. On the dev machine the program ran on made-up exports with two of the kernel checks
behind these lines in force (`MemoryDenyWriteExecute`'s `PR_SET_MDWE`, and a seccomp filter that refuses every socket):
it described both exports. One check per group, as root in the container, after the update and **before the first real
export** (each says what it should print):

1. The hidden paths and the working folder. Should print three lines ending in `closed`, then `/`:
   ```
   systemd-run -q -P --wait --collect --uid=568 --gid=568 --working-directory=/ -p ProtectSystem=strict -p InaccessiblePaths=-/run/postgresql -p InaccessiblePaths=-/var/lib/training -p InaccessiblePaths=-/srv/training/data/backups sh -c 'for p in /run/postgresql /var/lib/training /srv/training/data/backups; do ls "$p" >/dev/null 2>&1 && echo "$p open" || echo "$p closed"; done; pwd'
   ```
2. No sockets. Should print `OSError: [Errno 97] Address family not supported by protocol`:
   ```
   systemd-run -q -P --wait --collect --uid=568 --gid=568 -p PrivateNetwork=yes -p 'RestrictAddressFamilies=~AF_UNIX AF_INET AF_INET6 AF_NETLINK AF_PACKET' /opt/training/venv/bin/python -c 'import socket; socket.socket(socket.AF_UNIX)' 2>&1 | tail -1
   ```
3. The hardening lines, with Python, numpy, the FIT SDK and the engine loaded. Should print `loaded`, then
   `PermissionError: [Errno 13] Permission denied` (or `[Errno 1] Operation not permitted`): memory that is writable and
   executable is refused. Only `loaded`: that line is not in force. Nothing at all: a system call the filter does not
   allow killed it (remove `SystemCallFilter` first):
   ```
   systemd-run -q -P --wait --collect --uid=568 --gid=568 -p NoNewPrivileges=yes -p SystemCallFilter=@system-service -p SystemCallArchitectures=native -p MemoryDenyWriteExecute=yes -p ProtectKernelTunables=yes -p ProtectKernelModules=yes -p ProtectControlGroups=yes -p RestrictNamespaces=yes -p RestrictSUIDSGID=yes -p RestrictRealtime=yes -p LockPersonality=yes /opt/training/venv/bin/python -u -c 'import mmap, numpy, garmin_fit_sdk, trailden_engine.cli; print("loaded"); mmap.mmap(-1, 4096, prot=7)' 2>&1 | grep -E '^(loaded|[A-Za-z]*Error)'
   ```
4. No swap and no core dump. Should print `0`, then `0` (a `No such file` instead of the second `0`: the container has
   no swap accounting, and the limit does nothing):
   ```
   systemd-run -q -P --wait --collect -p MemoryMax=3G -p MemorySwapMax=0 -p LimitCORE=0 sh -c 'ulimit -c; cat /sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)/memory.swap.max'
   ```
5. The exit codes the script expects. Should print `exit 1` (the memory limit), `exit 1` (the time limit), then
   `exit 255` (a kill):
   ```
   systemd-run -q -P --wait --collect -p MemoryMax=50M -p MemorySwapMax=0 /opt/training/venv/bin/python -c 'b = b"x" * (200 << 20)'; echo "exit $?"
   systemd-run -q -P --wait --collect -p RuntimeMaxSec=2 sleep 30; echo "exit $?"
   systemd-run -q -P --wait --collect /opt/training/venv/bin/python -c 'import os, signal; os.kill(os.getpid(), signal.SIGKILL)'; echo "exit $?"
   ```
   (Not `sh -c 'kill -9 $$'`: systemd turns `$$` on its command line into a plain `$`. Checked on the NAS on 8 Dec:
   all three print as said.)
6. No ZIP name in the journal, after a real run. Should print only lines that end in
   `Started trailden-inventory.service - Trailden inventory of an export.` for the runs since the update (older runs
   still show their command line):
   ```
   journalctl -u trailden-inventory -n 50 --no-pager | grep -E 'Started|/srv/training/inbox'
   ```

## Describing the ResMed card

The same command says how the SD card of the AirSense is laid out, so that its importer can be built on the real thing. The
report holds no serial number, date, time, measured value or name. It does say how many nights are on the card, which
kinds of event occur (not how many), and whether an oximeter was attached.

On the PC (Windows):

1. Take the card out of the machine while it is not running (in the daytime). **Slide the card's lock tab to LOCK first**, then
   put it into the PC: Windows can't write to it now. (A microSD card: the tab is on its adapter.)
2. If Windows offers to **format** the card or to **scan and fix** it: no, close the window.
3. Make a new folder on the desktop, called `card`. Open the card, press Ctrl+A, Ctrl+C, and paste into that folder.
4. Right-click the folder `card`: **Compress to ZIP file** (Windows 10: Send to, Compressed (zipped) folder).
5. Eject the card, **slide the lock tab back** (the machine can't record on a locked card) and put it back into the
   machine, the same day.
6. Copy `card.zip` into the **training-inbox** share. Then delete the folder and the ZIP from the desktop and empty the
   recycle bin.

In the container, as root, from `/opt/training/app`:

```
ops/inventory.sh             # the list: find the number of card.zip
ops/inventory.sh 1           # with that number
```

**Paste the report**, from `TRAILDEN INVENTORY` to the end, and not the list. Then delete the unpacked files (the script prints the
`rm -r` line) and keep `card.zip` in the inbox: the import takes it.

If a step fails, paste the lines it printed; they hold no values either. The limits are the exports' (step 4 above) and far
above what a card holds.

## The nights of the ResMed card

This reads the nights into the app: when the mask was on, each event with its time, and the machine's own numbers for hours,
events per hour and leak. Nothing else on the card is kept: no flow, no pressure, no setting, no serial number. The page
"Sleep" shows them: a line under each night of the list, a chart, and a night's own view (press a night), with the sleep mat's
night on the same time line when you have one.

In the container, as root, from `/opt/training/app`, with `card.zip` in the inbox (steps 1 to 6 above):

```
ops/import.sh                               # the list: find the number of card.zip
ops/import.sh card 3 --dry-run              # with that number: writes nothing
ops/import.sh card 3 --import-for-real      # only after the dry run was looked at
```

**The first time, stop after the dry run and paste the report** (from `TRAILDEN CARD IMPORT` on). How the machine writes its
files is known from other people's programs, not from ResMed, so the dry run checks it on your card. It has three parts:

- **the card**: night folders, nights read, and what was left out, by a fixed code.
- **the nights in the app**: how many are new, would be replaced, or stay.
- **what we take for granted about the card**: on how many nights our hours equal the machine's, our events per hour equal
  its number, and so on. Nearly every night should stand under "to a minute" or "to 0.1". For the hours, "to 5 minutes" is fine
  too: we count whole minutes of each recording. Many under "further" mean we read something wrong: don't import then.

It holds counts of nights and files and fixed words. It never says how long you slept, how often you took the mask off, how many
events you had, an average, a date or a serial number. The sizes in the unpacking's lines are rounded up for the same reason.

**One thing the dry run can't see:** whether the machine's clock is right. After the import, open a
few nights on "Sleep". With a sleep mat you see it at once: the mask's bars lie inside the time in bed, or an hour beside it.
Without one, look whether the mask went on when you usually go to bed. If the clock is an hour off, the hours of use and the
events are right all the same, only the times of the night are an hour off.

**The real import** makes a backup of the database first, then stores all nights together or, on any failure, none. The
unpacked files are removed at the end.

**How often.** Your card held about a year of nights when it was described. That is what one card showed, not a promise by
ResMed. A copy every month or two is plenty. Copy the whole card each time, as above, and import it:

- a night the app has already is not stored twice;
- a night is replaced only when the new copy knows more of it (a night that was cut off, for example);
- an older copy takes nothing away, and nights that are no longer on the card stay in the app.

**Which day.** A night belongs to the day you woke up. The machine counts from noon to noon, so a nap in the afternoon
goes with the night after it.

**The clock.** The machine's clock is read in your home time zone. If you use it abroad on another clock, the times of
those nights are off by the difference; the hours of use are not.

**To go back:** the end of the script names the dump it made. `ops/restore.sh` with that name puts back the whole database as it
was, so everything since then is lost. For these nights alone that is rarely worth it: ask first.

If it says "an import of a card is still running": a run whose terminal was closed goes on by itself. Wait for it. The
status is `systemctl is-active trailden-import-card`.

## Importing an export

**The Strava and the Garmin archive: each as a dry run, and both together for real.** Ákos' decisions (8 and 9
Dec): one export alone is never imported for real; both go in at once, with the merge of the same workout from both
sources. Garmin's dry run (importer part 3) and its compare with Strava's export are below, "Garmin's export, and
the compare"; the dry run of both together, with the merge, after it, "Both exports together"; **the real import**
after that, "The real import of both exports". For one export
`ops/import.sh` runs the importer as a **dry run**: it reads the whole archive, says what the real import
would do, and **writes nothing** (no row in the database, no file in the data folder, no report file). It prints
counts and fixed codes only, so you can paste it. Its first run (9 Dec) answered the inventory's open questions (764
rows with a file, 126 without; the date shape; every type known; the TCX cause, since fixed). Since importer part 2 it
also says what the rows without a file would come in with (they come in as simple workouts, entered by hand).

1. The Strava ZIP is in the inbox already (you described it with `ops/inventory.sh`).
2. In the container, as root, from `/opt/training/app`:
   ```
   ops/import.sh                        # the list (as for the inventory)
   ops/import.sh strava 1 --dry-run     # the dry run of #1
   ```
   As for the inventory, the list's first part is safe to paste, the file names after "FILE NAMES BELOW" are not;
   the file name works instead of the number.
3. It unpacks (step 1, the inventory's time), then reads every activity file once with the engine (step 2, about the
   inventory's time again). **Paste the report** (everything from `TRAILDEN STRAVA IMPORT` on). The unpacked files
   are removed at the end; with `--keep` they stay and the script says where.

**What the dry run prints** (each line a fixed text and a number; never a name, date, id, place, file name, gear or
type word):

- `activities.csv`: columns in the header, how many of the 18 columns the importer reads are at the place your
  export has them (a moved one is named by our own key, e.g. `moved: filename`; part 2 added `moving_time`, column
  17, where the inventory showed it, and `elevation_gain`, column 21, recalled but never shown: a `moved:
  elevation_gain` line would mean the real import refuses until the code is put right), rows (without the
  header), rows of another width.
- rows: with a file and without one (the ones entered by hand), valid activity ids, ids two rows share, and how many
  rows the real import would store: **with a file** (their files and names) and **without a file** (simple workouts,
  part 2).
- the files the rows name: found, missing from the archive, a name of an unexpected shape; the activity files no row
  names, by type (`fit`, `fit.gz`, `gpx`, `gpx.gz`, `tcx`, `tcx.gz`, `other`); the routes (files, `routes.csv` rows:
  planned routes, not workouts, not imported).
- per file type, the engine's outcome by code (`ok`, `no_samples`, `xml_malformed`, ...), each file once, and for
  the TCX files how many were read past white space before the declaration (Strava's quirk: the TCX reader reads
  past it since part 2, so your 16 should now be `ok` and counted on this line); and for a file still refused as
  `xml_malformed`, **why**: `whitespace_before_declaration` (only spaces or line ends before `<?xml`: now only a GPX
  file would say it), `bom_before_declaration` (a byte order mark where the parser refuses one),
  `leading_junk_and_other_damage` or `other_damage`, and whether it reads with that prefix taken away.
- `Activity Date` by shape: `english` (`Jul 15, 2031, 6:00:00 AM`), `english_narrow_space` (the same with a narrow
  no-break space before `AM`), `iso`, `missing`, `unknown_shape`, `invalid`.
- `Activity Type`: `mapped` (a type from Strava's public list), `unknown`, `missing`. Counts only: not even which
  sports.
- the repeated columns, first copy against second (`Elapsed Time`, `Distance`, `Max Heart Rate`, `Relative
  Effort`, `Commute`): agree, disagree, missing, unreadable; for the distance whether the first copy is in km or
  miles; how each Commute column is written.
- the names of the rows with a file, after the edit form's rule: present, kept, cleaned, refused (too long, a
  character the form refuses) or empty.
- **the rows without a file (entered by hand): simple workouts** (part 2): how many; how many would come in, and
  why the others wouldn't (`id_not_valid`, `id_repeated`, `date_not_read`, `type_not_mapped`, `no_time`: neither a
  moving nor an elapsed time over 0); per column used, how it read: `Elapsed Time (16)`, `Elapsed Time (6, where 16
  is missing)`, `Moving Time (17)`, `Distance (18, metres)` (never the first Distance, whose unit varies),
  `Elevation Gain (21)`, each `read`, `missing`, `unreadable`, `unreadable_comma`, `negative` or `too_large` (a value
  that doesn't read is left empty, never guessed), and `Perceived Exertion` `present`, `empty` or `invalid`; and of
  those that would come in: with a rating (their load from it) and without (from the time alone), without a moving
  time (the elapsed time counts), with a distance from column 18 and without one, indoors (a virtual type), and how
  many per sport family (the engine's family words, never Strava's type words).
- the rows with a perceived exertion, and how many of them have no file (only those keep it: a workout with a file
  keeps its name only).
- the same content twice in the archive (groups, extra copies).
- each file's content against what is stored already: the same sha256, the same FIT file_id (serial number and time
  created), none (the fuzzy tier comes with the merge); and how many of the rows' Strava records are stored. With
  no athlete yet (nobody has logged in): one line that says so.

**One export alone is never imported for real.** `ops/import.sh strava 1` without a mode is refused (exit 2) and
says so; so is `--import-for-real` without `both`, and the old switch `--real-import-before-the-merge` (importer
part 4b removed the single-export real mode: a workout imported from one export alone would wait for its other copy).
The web commands `trailden-web import_strava` and `import_garmin` are dry runs only too (the old switch:
`refused: both_exports_go_in_together`). The real import is `ops/import.sh both ... --import-for-real`, below.

What the script does: the inbox list and the number as `inventory.sh` (the same code, the same refusals); it takes the
**inventory's lock** and refuses while an inventory or an import unit still runs (both unpack into the same folder and
remove the `.partial-*` folders they find there). Then two steps (with `--compare`, step 1 twice, one archive after
the other, each into a folder of its own):

1. `trailden-engine unpack` (the inventory's unpacking, its rules and limits, nothing else) as uid 568 with
   `systemd-run`, under the unit name `trailden-import` with the fixed description "Trailden import: unpacking an
   export", in **the inventory's sandbox, property for property** (`ops/tests/test_import_script.py` holds the two
   lists equal; every property is proven on the NAS). No sockets, so no database. The ZIP's path goes on standard
   input, never on a command line. The limit flags (`--max-total-gb` ...) and `--memory-gb` are the inventory's.
   **Right after each unpacking, the kind is checked** (the inbox numbers are by file name and shift when a ZIP is
   added): `strava N` needs Strava's layout (`activities.csv`), `garmin N` Garmin's (an uploaded-files folder and
   `summarizedActivities`), `--compare M` Strava's. A wrong one is refused with exit 4 and one fixed sentence:
   "archive #N: this looks like a Strava export", "... a Garmin export", "... neither a Garmin nor a Strava export"
   (nothing else: the check looks for fixed names, as the app user, and prints none it finds). What was unpacked is
   removed, and nothing more is unpacked or read. The web command checks the same again before it reads. (A ZIP of the
   ResMed card: "this looks like the card of a ResMed machine".)
2. `trailden-web import_strava <the unpacked folder> --dry-run --number N` (or `import_garmin`, with `--compare <the
   second folder> --compare-number M`) through `ops/manage.sh`: as the app user, with the app's settings and the
   database. Its command line holds only the folders' time stamps. It reads the unpacked files and the database and
   writes nothing.

Then it removes the unpacked folders as the app user (or says where they are), and says once that they were removed.
Its line for step 2 names every archive the step read: `import, step 2 (#1): ok`, with `--compare` `(#1 and #2)`,
and for `both` Strava's first, `(#2 and #1)`. A Ctrl-C during step 1 stops the unit (a half-made folder is removed,
and with `--compare` a first folder already unpacked too); between the two unpackings (the first one's kind checked,
the second folder's name picked) it removes the folder already unpacked too, or says where it is with `--keep`
(`import: stopped.`, exit 130); during step 2 the command goes on to its end (as every `manage.sh` command, which is
harmless for a dry run), so the script leaves the folders and says where they are. `--athlete-id N` is passed on to
the command, for an app with more than one athlete (it refuses to guess); there is one, you.

What only the NAS can show: the dry run's numbers on your archive (since part 2: whether Elevation Gain is at its
recalled place, how the rows without a file read, and that the 16 TCX files now read); how long
step 2 takes on 764 files (the engine reads each once; about the inventory's time);
that `manage.sh`'s unit can read `/srv/training/data/unpacked` (it is the app user's own folder, as for the inventory's
report). The unpacking runs in a sandbox already proven by the inventory.

### Garmin's export, and the compare with Strava's (importer part 3)

```
ops/import.sh garmin 1 --dry-run                 # Garmin's ZIP, #1 in the list today
ops/import.sh garmin 1 --dry-run --compare 2     # the same, and compared with Strava's ZIP, #2 today
```

The numbers are the list's (the file names work too), and they shift when a ZIP is added: an archive of the wrong kind
is refused right after it is unpacked (above). `--compare` is the dry run's only, and only Garmin's. The same flags as
Strava's (`--keep` keeps both folders, `--athlete-id`, the limits, `--memory-gb`). Step 1 unpacks Garmin's ZIP (13,286
files, 9 ZIPs inside it, which become folders) and then Strava's; step 2 looks at every FIT file cheaply (its first 4
KiB: what kind of file it is), reads the activity files in full once (528), reads Garmin's list, and with `--compare`
Strava's files once. **Paste the report** (everything from `TRAILDEN GARMIN IMPORT` on): counts and fixed codes only,
never a name, date, id, place, e-mail, file name, type word or value.

**What it prints** (sections, each line a fixed text and a number):

- the export: uploaded-files folders, FIT files in them, the other files there (`txt`, `other`), list files.
- FIT files by `file_id` type (each file; profile names such as `activity`, `monitoring_b`, or `type 44` for a number
  Garmin's profile does not name), and how the type was read (the quick look's outcome by code; the files it couldn't
  tell, decoded in full, by the decoder's code).
- the activity files, read in full: files, contents (the same content twice is one), groups and extra copies, the
  engine's outcome by code (`ok`, `no_samples`, ...), how often the quick look agrees with the full decoder, how many
  have a file_id (serial number and time created) and the offset the watch recorded.
- Garmin's list: list files and how they are laid out (a refused file by its code), entries, `activityId` by shape
  (a number, digits as text, missing, other), ids two entries share, `activityType` by shape (a word, an object),
  how many different keys are not read; then per key read, `present`, `missing`, `null`, `wrong_type`.
- `activityType` mapped to the families (`mapped`, `unknown`, `missing`, per family: never Garmin's words).
- **files and entries linked**: contents whose name holds an activity id; contents with one, several or no entry at
  their time (within 5 s); in which unit the time link matched (`ms`, `s`); where a content's start came from
  (`session`, `time_created`); **linked one to one**, and by what (`name_and_time`, `name_only`, `time_only`);
  `ambiguous` and `conflict` (no link: never a guess); contents with no entry; entries `linked`, `unclear`,
  `near_an_unlinked_file` (its start inside a file's time that has no link: never made a simple workout too),
  `no_file`.
- **per linked pair, by unit** (one NAS run should settle Garmin's units): `startTimeGmt`, `beginTimestamp` (`agree_ms`,
  `agree_s`), `duration`, `elapsedDuration`, `movingDuration` (the same), `distance` (`agree_cm`, `agree_m`,
  `agree_km`, `both_zero`), each also `too_short`, `disagree`, `missing`, `file_has_none`; then **the unit the counts
  back** per value (a 1 on that unit's line, or on `none`). The real import reads that unit, or refuses. For the
  pairs linked by name, how far apart the starts are (within 5 s, 1 min, 1 h, 1 day, further), and for the files
  with no entry at their time how far the nearest entry's start is: what the link by time's 5 s must cover.
- the family per linked pair (`agree`, `disagree`, `unknown_type`); the local offset (`startTimeLocal -
  startTimeGmt`) against the file's own, and for files and entries without one whether the list gives one.
- **simple workouts from the list** (entries with no file, and entries linked to a `no_samples` file): how many would
  come in, why the others wouldn't (`unit_not_confirmed`, `date_not_read`, `type_not_mapped`, `no_time`), per value
  used how it read, and of those that come in: without a moving time, with and without a distance, indoors, per
  family (none has a rating: Garmin's list has none, so their load is the time alone).
- names after the edit form's rule; **what the real import would do** (files to store, linked or not, refused ones
  stored as failed; the `no_samples` files not stored, with and without a linked entry; simple workouts); against
  what is stored already.
- **with `--compare`**: Strava's archive (rows, files, contents, rows without a file that would come in); each Garmin
  activity content against Strava's files: `same_sha256`, `same_fit_file_id`, else the fuzzy tier the merge will need
  (starts within 2 min, 80 % of the time shared, the same family, distances within 5 %): one Strava candidate,
  several, none, or not read; the `no_samples` files by file_id and by their list entry's time; Strava's rows without
  a file that overlap a Garmin workout with a file, only one from Garmin's list, or none; Strava's files that match no
  Garmin file, by type.

**Garmin's export alone is a dry run only**, as Strava's. In the real import of both (below) each activity file is
stored once (with its Garmin activity id when it is linked, with none when it is not), Garmin's name is kept for a
linked entry, the `no_samples` files are **not** stored, and each entry with no file or with a `no_samples` file
becomes a simple workout; the import is refused, before anything is written, while a unit it would read is not
backed by the counts (`units_not_confirmed`).

What only the NAS can show: the real numbers (how many link and how; Garmin's units; whether the quick look agrees with
the full decoder on all 528; the family and offset counts; the 4 `no_samples` files and whether Strava has them; the
tiers against Strava's 764 files); how long step 2 takes (13,086 quick looks and 528 full reads, plus Strava's files
once with `--compare`); that two unpacked exports fit the unpacked folder at once (about 140 MB and 180 MB here).

**The second link pass** (importer part 4a): your run of 9 Dec found 3 files with no list entry within 5 s but one
within a minute. After the 5 s pass, a file with no entry and an entry left without a file are now linked when their
starts are at most 60 s apart and each is the other's only candidate within the minute (never a file whose link was
ambiguous or a conflict, never an entry the first pass found `unclear`). Such a link is a link like any other: the
entry's id and name go with the file in the real import, and the entry is no longer `near_an_unlinked_file`. The
dry run counts it apart: `linked by: time_within_1_min`, and three `second pass:` lines (linked within 1 min, two
candidates within 1 min, still unlinked). Its start is left out of the unit checks of the starts (it is more than 5 s
off by how it was linked, so it can't back a unit): the lines `startTimeGmt:` and `beginTimestamp:
not_checked_linked_by_the_second_pass` count them, and the verdict never depends on them.

### Both exports together: the merge's dry run (importer part 4a)

```
ops/import.sh both --strava 2 --garmin 1 --dry-run     # Strava's ZIP, #2 today; Garmin's, #1 today
```

The two names are flags (either order; the number or the file name, as for the other modes), so the two exports
can't be mixed up; both are needed, and the same archive twice is refused. **A mode is needed**: `ops/import.sh both`
without `--dry-run` or `--import-for-real` is refused (exit 2) and names both (the real import: the next section).
The same options as the others (`--keep`, `--athlete-id`, the limits, `--memory-gb`); not
`--compare` (both are read anyway). Step 1 unpacks Strava's ZIP, checks it looks like Strava's, then unpacks
Garmin's and checks it looks like Garmin's (a wrong one: exit 4, the same three sentences, and nothing more is
unpacked or read). Step 2 is `trailden-web import_both --strava <folder> --garmin <folder> --dry-run
--strava-number N --garmin-number M`: it reads each export once, as the other two do, and **writes nothing**. Then
the folders are removed (`The unpacked files were removed.`, once; step 2's line names both archives, Strava's
first: `import, step 2 (#2 and #1): ok`). **Paste the report** (everything from `TRAILDEN BOTH IMPORTS` on): counts and fixed words
only.

**What it prints**: first each export's own dry run, as `ops/import.sh strava` and `ops/import.sh garmin --compare`
print them (Strava's gained one line: the files whose bytes are another format than their name says, which the
merge goes by); then **the merge section**: what the real import of both would make of them **as one**, as if both
went into an empty database. Its numbers come from the merge's own rule, the one the import uses, over the facts the
import would store (a test checks them against a real import of made-up exports, in either order). How to read it:

- **the line under its title**: whether the real import would be refused, and by which export's fixed code:
  `the real import: would not be refused`, or for example `the real import: would be refused: Strava's
  layout_changed, Garmin's units_not_confirmed` (the codes the real imports refuse with: `layout_changed` for
  Strava's, `list_file_refused`, `units_not_confirmed` for Garmin's; no value).
- **the rule over both exports**: workouts in all; by why their records are together (`alone`, `same_bytes`: the
  same file in both exports, `same_file_id`: the same recording in other bytes, `same_source_twice`: the same
  workout twice in one export (part 4b, below), `entered_pair`: a hand-entered row and a Garmin list entry of one
  session); which copy shows (the primary) by export and format; the files the engine can't read (in no workout);
  and what is **counted, not joined**: `file_id_starts_differ` (a placeholder serial number: files with one
  file_id whose starts are more than 2 min apart), `same_source_chain` (three records of one export in a row whose
  ends start more than 2 min apart: none of them joined), `entered_several_candidates`,
  `fuzzy_files_of_two_sources` and `fuzzy_file_and_entered_of_two_sources` (near in time, the same kind, but no
  shared id, in two exports), `overlap_of_two_sources`, and the overlaps inside one export (below).
  (`file_id_same_source` is gone: two files of one export with one file_id and the same start are joined now.)
- **the workouts by what they hold**: in both exports, only Garmin's, only Strava's, each with a file or without
  (a hand-entered row or a list entry). Your 9 Dec numbers estimated about 892 workouts: this says it exactly.
- **Garmin's files by how they linked to Garmin's list**: within 5 s (or by the file's name), only within 1 min (the
  second pass), not linked (ambiguous or a conflict), no entry; each split into "in a workout with a Strava file"
  and "Garmin's only". The 3 files 30-ish s off their entries: whether they are the 3 recordings Strava lacks.
- **the same recording in other bytes** (`same_file_id`, your 143), Garmin's file against Strava's: how far apart
  the starts are (0 s, up to 1, 10, 60, 120 s), the elapsed times (0 s, up to 1, 10, 60 s, more), the distances
  (both missing, one missing, up to 0.1 %, 1 %, 5 %, more), and which file has more samples (Garmin's, Strava's,
  equal). Garmin's copy is the one shown either way; this says how different Strava's is.
- **the same workout twice in one export** (`same_source_twice`, part 4b: **joined**): two files of one export, or
  two hand-entered rows (list entries) of one, of the same family, whose times meet and whose starts are at most 2
  minutes apart. How many workouts; by the export that holds it twice and the kind (`twice in Strava's, files`, ...;
  "both exports" when each export holds it twice); how many extra copies stay stored and attached; and what picked
  the copy that shows: a FIT over a GPX or TCX, the other export's better-ranked file (Garmin's export before
  Strava's), more samples, or the fixed tie break (the earlier start, then the shorter time, the shorter distance,
  the file's hash). The last line counts the chains (not joined). Your one Strava pair is on `twice in Strava's,
  files`.
- **the overlaps inside one export that stay counted, not joined**: the first line is their sum (**0 on your
  exports is the answer "no overlap inside one export left counted"**); then per export, two files, a file and a
  hand-entered row (or list entry), or two entries, whose times meet; each split into "starts within 2 min, same
  family" and "other overlap" (two different things at once, or a pause: a walk inside a ride). Two files, or two
  entries, on a "starts within 2 min, same family" line are a **chain** (else they would be joined); **a file and
  an entry of one export are never joined**, whatever their starts (they stay two workouts: your exports have none
  within 2 min). Two workouts that are **each in both exports** overlap inside Strava's and inside Garmin's at
  once: such a pair is counted once, on the "both exports (each workout in both)" lines. All these lines add up
  to the three `overlap_in_one_source_*` counts above.

What only the NAS can show: all of the merge section's numbers on your exports (how many workouts in all: 891 is
expected, one fewer than on 9 Dec, with `workouts, same_source_twice: 1` and `overlaps inside one export left
counted: 0`; how the 143 pairs differ); how long step 2 takes (both readings, about the two single dry runs' time
together); that it fits the memory of `manage.sh`'s unit (each reading keeps small facts per file, about a few MB
for both at once; the peak is one file's reading).

### The real import of both exports (importer part 4b)

```
ops/import.sh both --strava 2 --garmin 1 --dry-run           # first: read its merge section
ops/import.sh both --strava 2 --garmin 1 --import-for-real   # then: the real import (the deliberate switch)
```

Both exports go in together (Ákos, 9 Dec). The numbers are the inbox list's (`ops/import.sh`), as for the dry run.
Other options: `--keep`, `--athlete-id N`, the unpacking's limits, and `--wait-minutes N` (how long it waits for
the worker at most; 60 without it). **Three steps:**

1. **Unpacking**, as the dry run's: Strava's ZIP, its kind checked, then Garmin's (a wrong one: exit 4, nothing
   more happens).
2. **A backup of the database**: `ops/backup.sh --before-import`, a dump like the nightly one (made by `pg_dump`,
   read back whole, entered in the manifest), named `trailden-<UTC time>-pre-import.dump`, kind `pre-import`
   (the rotation keeps the newest 3 of them and the oldest one, apart from the nightly and the pre-update dumps).
   The step names it: `The dump of the database as it was before this run: trailden-...-pre-import.dump`.
   **Write that name down on your first try: it is your way back** (see "To go back" below). **No whole dump, no
   import**: if the backup fails, the script says `import, step 2 (the backup): FAILED: no backup, no import`,
   removes the unpacked files and stops; nothing was imported.
3. **The import**: `trailden-web import_both --strava <folder> --garmin <folder> --import-for-real` through
   `ops/manage.sh`, under the fixed unit name `trailden-import-both` (so a second one can't start while one runs:
   `import.sh` refuses with exit 75 while that unit is active, and systemd refuses the name). It
   - **checks both exports before its first write**: the kinds again, then everything the real paths refuse
     (Strava's layout changed: `layout_changed`; a list file of Garmin's that didn't read: `list_file_refused`;
     units the counts don't back: `units_not_confirmed`; no athlete: `no_athlete`). If either export would be
     refused it says `import_both: refused before anything was written: Strava's ..., Garmin's ...` and **nothing
     is written**, of neither export. (The dry run's line `the real import: would not be refused` is the same
     check.)
   - imports **Strava's export, then Garmin's**, each as described above (files stored once, names kept, simple
     workouts made), and prints each one's counts under `Strava's export (archive #N)` and `Garmin's export
     (archive #M)`. The order only decides which import stores a file both hold; the merge ends the same either
     way.
   - **waits for the worker**: until no job of the athlete is waiting or running. A line every half minute:
     `waiting for the worker: N jobs waiting or running, M files not read yet (S s)`. It ends with `done after S
     s`, or `stopped after S s (the limit)` (`--wait-minutes`), or `stopped ...: nothing has moved for 10
     minutes ... Is trailden-worker running?` (then look at `ops/manage.sh status-report`).
   - prints **after the worker**: the files the engine refused (stored as failed for a reason of the file's own:
     in no workout, a later engine may read them) and, on their own line, **the files that failed in a job**
     (`internal_error`: the job stopped on them, for example on a full disk; a plain recompute reads them
     again); the jobs of the athlete that failed **since this import began** (and, on its own line, those that
     had failed before it); and **the merge against the stored workouts**: `two_existing_workouts`,
     `stored_together_against_the_rule`, `primary_not_the_rules`, `workouts_with_files_and_no_primary`,
     `read_files_in_no_workout` (all 0 is right), the files still waiting to be read, the jobs still waiting or
     running, and of those: how many have not started yet, how many run, and how many run **with no living
     worker** (their worker was killed: such a job goes back into the queue by itself about a minute after the worker
     runs again).
   - prints **the stored totals**: `workouts stored: N`, then the lines under `the merge: the rule over the
     stored workouts`, in the dry run's own words (see "The totals" below). Both titles end in `, so far` while
     the check is provisional.
   - prints **a repair line** when something needs the repair (see "When to repair" below).
   - says in its last line whether that check is **final** (`This check is final: no job of this athlete is
     waiting or running.`) or **PROVISIONAL** (jobs still wait: the numbers can change).

Then the script names the way back (see "To go back" below) and removes the unpacked files. **Paste the report**
(everything from `TRAILDEN BOTH IMPORTS` on): counts and fixed words only.

**If the check was provisional** (the wait ran out, or the worker was down): nothing is wrong yet. When the worker
is done (the status page shows no files waiting), print the check again: `ops/manage.sh merge_audit` (it reads
only; with more than one athlete: `--athlete-id N`). It prints the same end, totals and repair line included. Its
last line says final or provisional the same way; its failed-jobs line counts every failed job the queue still
holds.

**The totals.** Compare the lines under `the merge: the rule over the stored workouts` with your dry run's lines
under `the merge: the rule over both exports, as if both went into an empty database`, line by line: the
workouts, the five kinds (`alone`, `same_bytes`, `same_file_id`, `same_source_twice`, `entered_pair`), the
primaries and the rest. Once the import is done and repaired (if it needed it), they are the same numbers, and
`workouts stored` is the number of workouts.

**When to repair.** The end prints `To repair: ops/manage.sh recompute (plain, no --all), wait for the worker,
then ops/manage.sh merge_audit` when something needs it and no job can change it any more. In words, run that
once the import has ended if:

- `files waiting to be read` stays above 0 while nothing moves (a job stopped on that file);
- a count of the merge's check is above 0 (a job of the merge stopped);
- `files that failed in a job` is above 0 (a job failed on that file).

While a job still runs the end says instead `If this stays so once nothing moves any more (...), repair it: ...`:
nothing is wrong yet; print the check again later with `ops/manage.sh merge_audit`. A plain recompute does no
harm when nothing is wrong (a second one does nothing), so when in doubt, run it. **It is repaired** when files
waiting is 0, the five counts are 0, files that failed in a job is 0 and the totals equal the dry run's: the
repair line is gone then. Two things can stay, and don't matter then: the failed-jobs lines keep their numbers
(failed jobs stay in the queue), and a job whose worker was killed is listed as running (`with no living
worker`) for a minute or two, until the worker takes it up again: until then the check says `PROVISIONAL`. `two_existing_workouts` above 0 is cured by the same plain recompute
(a job that should have made the two workouts one stopped). Only if it stays above 0 after that do both workouts
carry an edit of yours: a row with your edit is never deleted, so they are left for you (and the repair line then
stays). If the repair line is still there after one repair for any other reason, don't run it again and again:
paste the report.

**Run again, it writes nothing a second time.** Every file is found by its content and every list entry by its
id: the second run says `Nothing new: every file and every entry of both exports was stored already. This run
wrote nothing.` (it still takes a backup first, and still prints the check). So a run that was cut off, or that
failed halfway (the script says `running it again goes on from there`), is finished by running the same line
again, then the repair if the end asks for it. Your own edits (a name, a sport, a rating) are never touched by an
import.

**During and right after the import:**

- Don't press Update on the status page until the import has ended (an update restarts the worker and swaps the
  app under the import).
- Don't edit workouts (a name, a sport, a rating) until the check says final, or, if a stopped job keeps it
  provisional, until the repair is done. Going back (below) loses every edit made after the import.
- Keep the ssh session up until the end. If it drops, or you press Ctrl-C: in steps 1 and 2 the script stops and
  removes what it unpacked. In step 3 the import goes on without the terminal (it is a unit of its own), but its
  report is lost: when it has ended (`systemctl is-active trailden-import-both` says `inactive`), print it again
  with `ops/manage.sh merge_audit`. The folders it read stay; the next run of `ops/import.sh` or `ops/inventory.sh` names them
  (`unpacked folders left from an earlier run ...: N`, and the `rm -r` line that deletes them): delete them once no
  import runs.
- Type the `ops/manage.sh` arguments exactly as they are written here.

**Some Strava workouts may come in as sport "other".** A Strava GPX or TCX file names its sport in a word of its
own. When the engine doesn't know that word (a trail run, Nordic skiing, a workout in the gym, ...), the workout
comes in as "other", whatever Strava's list says. Nothing is lost: a sport edit on the workout fixes each one,
and a later engine that knows more words can fix those at its recompute.

**To go back to before the import** (you don't like what came in):

```
ops/restore.sh trailden-<UTC time>-pre-import.dump   # the dump of your FIRST try (see below); you type RESTORE
ops/manage.sh sweep_files                            # an hour later, or with --minutes 0 (see below)
```

Every real run takes a dump of its own, so after a run that failed or was stopped, the next run's dump may hold
part of the import. **The way back is the dump of your first try**: the name step 2 printed then. The rotation
keeps the newest 3 pre-import dumps and the oldest one, so that one stays, however often you run it again (refused
runs too). The end of each run names it: one line, `The database as it was before this import is the dump ...`,
when this run's dump is the oldest kept; else this run's own dump and `The oldest dump kept from before an import:
...`, which is the way back when an earlier run began this import. The nightly dump from the night before the
import is clean too (14 nightly dumps are kept). The oldest pre-import dump is never rotated away: once you won't
go back any more, delete it by hand, as the app user, who owns the folder
(`runuser -u training -- rm /srv/training/data/backups/trailden-<UTC time>-pre-import.dump`); the next backup drops
its line from the manifest, and from then the oldest pre-import dump left is the one kept. **Before a later import**
(another pair of exports, months on), delete the old one first in this way: else the "oldest dump kept" the end
names is the first import's, and if the later import needs more than one run, its own first dump can be rotated
away.

`restore.sh` stops the web app and the worker, replaces the database with the dump (it is in the manifest, so no
`--unlisted`), migrates and starts them again. The database is then as it was before the import; **the imported
files are still on the disk** (`/srv/training/data`, the workout files and their streams), named by no row:
`sweep_files` deletes exactly those (files no row refers to; by default only ones older than an hour). Use
`--minutes 0` once the import has ended (`systemctl is-active trailden-import-both` says `inactive`). A file that is
being stored at that moment is safe: the sweep looks at each file again once its writer is done. A stored workout file
that is gone from the disk comes back when the same export is imported again. Anything you did in the app after the
import is gone with it. Jobs the import queued are in the dump's database no more.

**Time and memory.** `ops/manage.sh` starts the command with `systemd-run` and sets **no time limit and no memory
limit** on its unit (none of `RuntimeMaxSec`, `MemoryMax`), so the import and its wait run as long as they need;
nothing had to change there. The import itself reads each export once, as the dry run (a few MB of facts, one
file's reading at a time), and stores about 1,300 files and 650 entries; the worker then reads the files (286
made-up files took about 40 s on the dev box, so a few minutes for 1,300 there; the NAS will say). The wait's own
limit is `--wait-minutes` (60).

What only the NAS can show: that the backup step works from `import.sh` (it is the nightly `backup.sh`, proven
there, with another name); how long step 3 and the worker take on your exports; that the fixed unit name is
accepted by its systemd and refused while in use; the real numbers of the report (`same_source_twice`: 1 workout,
the check all 0, no failed job).

**After a rolled-back update to a release before this one**: the older scripts don't know the kind `pre-import`.
They skip its line in the manifest (and drop it the next time they rewrite the manifest), so that dump is no
longer rotated or restorable by name there (the file stays; `ops/restore.sh --unlisted` takes it), and the status
page of the older release shows the last backup as unknown until the next nightly one. A release that knows the
kind but not the oldest-one rule (v0.3.5) keeps only the newest 3 pre-import dumps: after a rollback to it, its
next backup can delete the oldest one, so keep its name and the nightly dump from before the import in mind.

## The Garmin sync

The worker fetches new workouts from Garmin by itself, once an hour. **It is off until you turn it on**, and it needs the
Garmin key (`ops/set-secret.sh garmin`, once). Three steps:

1. **Look first** (it asks Garmin only for the list: no workout is downloaded, and nothing of your data is changed):

       ops/manage.sh garmin_sync --look

   It prints counts only, so it is safe to paste. What you should see: `here already` is about a week of workouts (it
   looks back seven days from the newest one it knows from Garmin, however much you imported), and `would be downloaded`
   is about the number of workouts since your export (with no export: of the last 30 days). **Paste it to Claude before
   step 2 if** `here already` is 0 although you imported your export, if `without a usable id`, `without a start time`
   or `of other days` is not 0, if `units differ` is more than `units agree`, or if it says `FAILED`. If Garmin says "too many requests", the app
   leaves it alone from then on, and the command says until when.
2. **Turn it on**: the page Settings, "Sync with Garmin". The first sync starts within a minute. A long gap comes in parts
   of 20 workouts, every five minutes.
3. **Look at the result** on the same page: when the last sync was, what came, and what didn't.

**When something is wrong**, the page says what and what to do. The three that need you:

- **"Garmin refused the key"** (a key lives from 30 days to a year): make a new key where you made the first one, then
  `ops/set-secret.sh garmin`. It says `worker started again with the new key`, and the sync goes on within five minutes.
  Nothing else to run.
- **"There is no Garmin key on the NAS"**: the same command.
- **It has failed for more than a day, or its hour came more than a day ago and it didn't run**: the page Status then
  shows the problem `garmin_sync_failing`. Paste the report (`ops/manage.sh status-report`).

What the report says of it: `garmin_sync` is `off`, `never` (on, no run yet) or how long ago it ran and how that ended (`12
min ago (ok)`), and `garmin_last_run` is that run's counts: `listed` (in Garmin's list), `came`, `had` (the same file was here
already), `unread` (stored, but the app can't read the file), `simple` (entered by hand, no file), `failed`,
`outside` (of other days than it asked for: left out), and `given_up` (workouts tried five times over four days; the page
Settings names them, the report never does).

**How it treats Garmin.** One request at a time with a pause between them, one request for the list an hour when nothing is
new. After "too many requests" or a refusal it leaves Garmin alone for 1, 2, 4 and so on up to 24 hours, or as long as
Garmin says; "Sync now", off and on, a restart or an update don't shorten that. A workout that came with your export is not
fetched again. Turned off, nothing is asked, and what came stays.

**What it doesn't do.** A title you change at Garmin after the workout came doesn't arrive: change it in the app. A workout
you entered by hand at Garmin next to the same one with a file from Strava stays two workouts, as with the exports.

**If the worker is stopped in the middle of a sync.** An update, a restart or a new key lets the sync end before its next
request, and it goes on a few minutes later: nothing is lost, and the page shows no fault. After a power cut the one workout
that was just being fetched comes an hour later, everything else at the next look. Only when a sync is cut off twice in a row
does the page say that it failed, and then it waits longer each time. A file that ends the worker each time it is read is
given up after five tries, like any other that doesn't come.

## Checking the swims

One command counts what your swims' files hold:

    ops/manage.sh swim_check

It was made when your swim records looked wrong (12 Dec). What it showed: almost every pool swim keeps its
distance only in its `length` messages, and the app took the distance from the records alone, so those swims
had no distance and no best efforts. **Since v0.3.8 (engine 0.1.2) a pool swim is worked out from its
lengths.** Its moving time is then its swim time, the rests at the wall left out, as on Garmin's page and
Strava: its pace, the time totals, a streak's 10-minute day and the longest time read that, and they go down
for swims with rests. Its load (and so your fitness) does not move for that.

### After the update to v0.3.8: two commands

The update reads every workout's file again (the engine is a new one). Wait until that is through: the status
page shows no files waiting, and the notice at the top of the pages is gone. Then run both, and **paste all
that both print** into the chat (counts and fixed words only):

    ops/manage.sh merge_audit
    ops/manage.sh swim_check

**`merge_audit`: the same workouts as after your import of 11 Dec.** Put it next to that import's end (or
the `merge_audit` you ran then):

- `workouts stored` and every line under `the merge: the rule over the stored workouts` down to `files not
  read by the engine`: **the same numbers** (the workouts, the five kinds, the primaries). The fix joins and
  splits nothing.
- The five counts under `the merge against the stored workouts`, `files waiting to be read` and `files that
  failed in a job`: **all 0**, and the last line should say the check is final. If a count is above 0, see
  "When to repair" above (one plain `ops/manage.sh recompute`).
- `files the engine refused`: **the same number as on 11 Dec.** Every file was read again, by a reader that
  now also reads the lengths: a higher number means the new reader refuses a file the old one read. Say so.
- The `counted, not joined` lines: the same, **except that three of them may trade a few counts for pool
  swims**: `fuzzy_files_of_two_sources`, `fuzzy_file_and_entered_of_two_sources` and `overlap_of_two_sources`.
  They count pairs of workouts from your two exports that are near each other in time and were never joined:
  as "fuzzy" when their distances agree (or neither has one), as an "overlap" when they don't. A pool swim had
  no distance before and has one now, so such a pair can move from one line to the other. **The three lines
  together add up to the same number as on 11 Dec.** Nothing is wrong when they trade; say so if the sum
  differs.

**`swim_check`**: the times from the lengths should read "same" against the stored ones, no pool swim should
make a distance "with no stored effort", and the lengths of every file should be laid on the clock (see below:
if "can't" is above 0, those swims have swim times and no race clock). The lines of odd shapes (lengths not
used, a timer time of 0, faster than a swimmer, a timer time above the elapsed time, cut short by the
recording) are most likely 0, as in the one real lap swim we have; a number above 0 is not an error, but it
says how many of your swims those rules touch.

### The swim records to check (v0.3.9)

Since v0.3.8 your pool swims read right, but an all-time swim record may still be held by a wrong recording:
your old pool files of 2016 to 2018 have no `length` messages, so their distance is the watch's own, and some
name a 50 m pool. **The records page now has a list, "Check these records"**: the all-time swim record holders
that look wrong, each with why, the records it holds (with your next best) and a link to its workout:

- **"Pool distance from the watch, not its lengths"**: a record made from the distance (a time, a pace, the
  longest distance; not the longest time) of a pool swim whose distance did not come from its lengths.
- **"Far ahead of your next best"**: at least 10 % faster than your best other swim for the same record (a time
  or a pace; never "longest": one long swim is no error). Like with like: a pool swim worked out from its
  lengths has its time without the rests at the wall, an old swim with the watch's distance has them in, so
  between the two it is the lengths swim's race clock (rests in) that counts.

Each record of a listed workout says which of the two it is for, and its place (record, 2nd or 3rd), so you see
which records look wrong. The first reason also lists an old swim that is 2nd or 3rd (the places the records
page shows): leave it out, and the swim above it is then compared with a next best you can trust.

Open the workout, then press **Leave out** (it then counts in no record, "longest" included; your totals,
streaks, load, fitness, the calendar and its own page keep it; the next holder is checked the same way once the
records are worked out again, which takes a moment) or **It's fine** (it leaves the list and stays a record).
What you left out is listed below with **Put back**. On every workout page a switch **"Leave out of records"**
does the same for any workout (a wrong record the list misses), and "It's fine" shows there with **Take back**.
Your choices stay on the workout through every recompute, and the merge never deletes a workout that carries
one. Nothing to run after the update: the list reads what is stored.

### A workout that is no training

A motorboat trip or a drive with the watch running looks like a hard day. Open the workout and switch on **"Not
training"**: it then counts for no load, fitness, record, streak or total. It stays in your list, the calendar and on the
heatmap, with a small badge, and nothing of it is deleted. Switch it off and every number is as it was. The mark stays
through every update and import. Use "Leave out of records" instead for a wrong recording of real training: that only takes
it out of the records.

### What `swim_check` reads and prints

It **changes nothing**: it reads the database (in a read-only transaction) and each swim's stored file, one at
a time (at most 500, newest first, a progress line every 50), and queues no job. It prints **counts and fixed
words only** (never a time, a pace, a distance, a date finer than the year, a name or an id), so paste all of
it into the chat. For your swims, by kind (pool: lap swimming; with GPS; other: no file, or neither), by year
and by the file's source and format, it counts:

- the files whose records carry a distance, and the files with `length` messages (a pool watch's lengths,
  active and rests);
- of the active lengths, how many carry a start time, an elapsed time and a timer time, and for how many files
  the lengths can be laid on the clock (a length runs from its start for its elapsed time; its own timestamp
  is written seconds late and is not read). **A file whose lengths can't be laid has swim times and no race
  clock**: if that count is above 0, paste the report;
- the odd shapes the app's rules for lengths depend on (counts only): the files with `length` messages whose
  lengths are **not used** (more than one session; a swim that is not indoor; a pool length outside 10 to 150
  m: such a file keeps the distance its records carry), and of the active lengths, those with a **timer time
  of 0** (no time by distance from that file), those **faster than a swimmer** (over 2.5 m/s: a turn counted
  twice; a run of lengths with one gives no time), those whose **timer time is above their elapsed time** (up
  to a millisecond each is rounding; a run that is above by more has no race clock) and those **cut short by
  the recording** (the records hold fewer seconds of them than they took: they keep their own speed, and the
  seconds outside carry nothing), each with the number of files that hold one;
- the pool length a file names (25 m, 50 m, 25 yd, other);
- the stored best efforts for 100, 400 and 1500 m, and how many of them have a race clock stored next to them.

It then compares, still in counts and fixed words: the pool swims whose lengths make a distance with no stored
effort for it; of the pool swims with a stored time and a time from the lengths, how many have that time
faster, the same (within 1 s) or slower: swim time (rests out) against the stored effort, the race clock
(rests in) against the stored race clock; which kind of swim holds each stored record (pool, with GPS, other,
none); and whether the best time from all the pool swims' lengths would beat it (yes, no, or why it can't
say): swim time against the record, the race clock against the best stored race clock of the pool swims. A
swim you left out of the records (above) is in neither of those best times, and one line counts them. A file it
can't read is counted by its code. With more than one athlete, add `--athlete-id N`.

## Checking the progress answers

The page **Progress** says for each sport whether you are getting better, against your own past only. After the update that
brings it, every file is read once more, in the background: about 7 minutes for 900 workouts on the NAS (our guess from
the dev box). It reads for a minute at a time, so a sync or an upload is not held up. The page says how many files are
left, and shows its answers when that is done. A file that can't be read is left for later and tried again
every hour; after three times the app goes on without it.

Then run this once and paste all of it into the chat:

    ops/manage.sh progress_check

It **changes nothing** and takes a few seconds. It prints counts, shares and fixed words only: no value, no day, no place, no
name. For each sport it says how many workouts can be compared and why the others can't, how often the app's ranges held your
next workouts (about 80 % is right), and what could point at a wrong cause (another watch, another pool length). The last
lines say it plainly: "the ranges fit your data", or that they are not shown to fit. A sport where they don't fit
shows its line on the page, without words.

If it says "Files still to be read for this", the reading hasn't ended: wait and run it again. If the number
stays the same for more than a few hours, the disk may be full or not give its files: see `ops/manage.sh status-report`.

If it says "Files that could not be read once more, several times", the app went on without them. Once the cause is gone,
`ops/manage.sh recompute --all` reads every file again.

When the answers haven't come for more than a day, the page and Status say so (`progress_failing` in the report). Run
`ops/manage.sh progress_check` and paste both.

**If you go back to any older release while the files are still being read**, its worker may report one failed job
("Task cannot be imported"): the reading, which it doesn't know. It is harmless, and gone after the next update.

**If you go back to a release before v0.5.0** after this one: run `ops/manage.sh recompute --all` there once. Such a
release can't read the pool swims this one has stored in the meantime until it has written them anew. v0.5.0 reads them.

### More hikes count (v0.6.2)

Up to v0.6.1 a hike counted only when it was uphill for minutes on end without a stop: 1 of your 144. From v0.6.2 on it needs
two stretches of five minutes that go uphill as a whole, short stops and flat bits included. By your own check (27 to 30 Dec)
that is 47. So after this update every file is read once more in the background, as with the page itself (above). Then run
`ops/manage.sh progress_check` again. The command `climb_check` was only for finding this rule and is gone.

**Back to an older release**: it reads every file once more by its own rule. Nothing is lost.

## Counting your repeated routes

One command counts how often you do the same route again. The counts decide whether the app gets a page for it: **about
five routes you have done five times or more are enough, one or two are not.**

**First, two things in the app.** Without them the counts are too low, or boats are in them:

1. On the page Workouts choose the sport "Other". Open each ride and hike in that list, press "Edit", and choose its sport
   ("Ride", "Walk or hike").
2. Open each boat trip there and switch on "Not training".

Then run this once and paste all of it into the chat:

    ops/manage.sh route_check

It **changes nothing** and takes well under a minute for some 900 workouts (our guess from the dev box; a few minutes with
thousands). It prints counts only: no place, no
name, no day, no length. It says what is still under "Other"; do step 1 for the rest and run it again if that isn't 0.

**What is counted:** outdoor runs, rides, hikes and walks with a line on the map. A trail run counts as a run, a walk as a hike.
Not open water, not e-bike rides, nothing marked "Not training", and no line shorter than 1 km or that stays within about 400 m.

**How to read it.** Each sport has a table: how many routes you did at least 2, 3, 5 and 10 times, and how many workouts are on the
routes done 3 times or more. A route done 10 times is in all four columns. The same way round counts; the other way
round is another route. There are three rules, because nobody knows yet how exact your watch is where you train:

| Rule | The same route when |
|---|---|
| tight | 95 % of each line is within 40 m of the other |
| middle | 85 % within 50 m: a short detour is fine. **This is the one to go by** |
| loose | 85 % within 80 m: a road beside yours counts as yours |

If the three say much the same, the count is solid. **Tight a good deal lower, middle and loose alike: that is normal.** Tight is so
strict that one favourite falls into two; go by middle. If only "loose" finds routes, they are neighbours, not
repeats. "Loops joined" also counts a loop you began at another place on it; the plain line doesn't. If that line is
much higher, you often start the same loop elsewhere, and a page has to handle that.

"Lines the app still owes" should be 0, 0 and 0. "On their way": wait and run it again. Anything else: `ops/manage.sh recompute`,
wait until the status page shows nothing waiting, then run it again.

## After a disaster

The container is gone or its disk is broken, but the NAS dataset `/srv/training/data` (with `backups/`) is there.

1. Make a new container (`NAS Container — Setup Steps.md` in the vault), with the two datasets mounted as before.
2. Blocks A to C of `Session 1.2 — NAS Steps.md`: the container's read-only GitHub key (new key: add it to GitHub), the code,
   and `ops/bootstrap.sh`. This sets up an empty app. (Check out the release you want first: `git checkout vN.N.N`.)
3. Look at what dumps there are: `ls -l /srv/training/data/backups`. Take the newest `trailden-<time>.dump`. The manifest was
   on the container's own disk and is gone with it, so **every dump is "unlisted" now**: `restore.sh` refuses them. Only you
   can say they are yours (the NAS dataset's snapshots show who changed what): then use `--unlisted`.
4. `ops/restore.sh --unlisted trailden-<time>.dump`. It says nobody can vouch for the file, asks you to type `RESTORE` (a
   person has to: `--unlisted` can't be combined with `--yes`), stops the web app, the worker and the tunnel,
   replaces the database with the dump, runs `migrate` (the dump may be older than the code), starts everything again and
   checks the web app answers.
5. **The encryption key:** step 2 made a new one. Put your copy back now ("Lost or changed key", above), or what you typed in on the page
   "Health" can't be read. Then type the secrets again: `ops/set-secret.sh garmin`, `ops/set-secret.sh tunnel`, then `ops/bootstrap.sh`. If you use Withings:
   `ops/set-secret.sh withings`, `ops/manage.sh withings_check`, then Settings, "Connect again".
6. The Access settings again: `ops/set-config.sh access`. If you made a new tunnel, the route in the Cloudflare dashboard
   has to point at it (see "Web address").
7. `ops/manage.sh status-report` and `ops/restore-test.sh --fresh`.

`ops/restore.sh` checks the file is a PostgreSQL dump before it touches anything (and, without `--unlisted`, that it is a dump
`backup.sh` made: in the manifest, with its recorded sha256), and if loading fails it leaves the database empty and the services
stopped, never half-restored: run it again once the cause is gone. The dump is loaded **as the app user**, logged in as the
app's own database role with `--no-owner --no-acl`: a dump can carry any SQL, and nothing of it ever runs as PostgreSQL's
superuser. After the first backup on the new container, the new dumps are listed again; the old ones stay unlisted (delete them
when you are sure you don't need them: nothing else ever does).

The same goes for the dumps that were in the folder **before this release**: they are not in the manifest. Nothing deletes them
and nothing restores them without `--unlisted`; the status report keeps counting only listed ones.

## If a release tag was moved

`update.sh` fetches with `git fetch --tags --prune --prune-tags` and never `--force`. If a tag that the NAS already has was
**moved on GitHub** (deleted and made again somewhere else, or pushed with `-f`), git refuses to replace the local one
("would clobber existing tag"). The check then says `fetch_failed` with the step `tag_moved`, the status page says that a release tag
was moved, and an update is `refused` at the step `tag_moved`. Nothing is changed and nothing is forced: a moved release tag is
either a mistake or an attack, and you decide which.

1. Look at what moved: `git -C /opt/training/app fetch --tags --dry-run origin 2>&1 | grep clobber` (the tag is named in that line).
2. If it was a mistake and you want the tag where it is on GitHub now: `git -C /opt/training/app tag -d vN.N.N`, then
   `ops/update.sh --check`. Do this only for a release that is **not the one running** (`git -C /opt/training/app describe --tags`).
3. Better: keep tags put. Make a new release `vN.N.N+1` instead of moving one.

## If an update fails

The status page says `rolled_back` (the old release is running again; look at `/var/log/training-update.log` for why) or
`rollback_failed` (the app may be stopped). While it says `rollback_failed`, the page's "Update to vN.N.N" is refused and
changes nothing (the database may be half-migrated or empty, and an update on top would hide that); "Check for updates"
still works. Repair by hand, then clear the record with `ops/update.sh vN.N.N` (point 7 below). For `rollback_failed`:

1. `ops/manage.sh status-report` and `systemctl status trailden-web` tell what runs. The log
   `/var/log/training-update.log` has the detail (as root; don't paste it without reading it first).
2. If the `step` was `restore`: the database is empty or old. Restore the pre-update dump by hand:
   `ops/restore.sh --db-only /srv/training/data/backups/trailden-<time>-pre-update.dump` (the newest `-pre-update` one),
   then `ops/bootstrap.sh` from the release you are on (`git -C /opt/training/app describe --tags`).
3. If the `step` was `rollback`: the database is fine, the old release's setup failed. Run `ops/bootstrap.sh` and read what it says.
4. `migrate` runs as a unit of its own, `trailden-migrate.service` (`ops/manage.sh` hands it to `systemd-run`), so a time limit
   or Ctrl-C ends the scripts that wait for it, never the migration itself. `update.sh` takes care of that: after a bootstrap that
   was cut off (its 15 minutes, or a kill) it stops that unit, waits until it is down, and then **always restores the pre-update
   dump**, because nobody knows how far the migration got. If it could not make sure the unit is down, the log says
   `could not make sure that trailden-migrate.service has ended` and the rollback goes on: the restore ends every session of the
   database before it replaces it. After a `bootstrap.sh` **run by hand** that you ended with Ctrl-C, look yourself:
   `systemctl is-active trailden-migrate` says `active` while a migration still runs. Let it finish, or end it with
   `systemctl stop trailden-migrate`, before you run anything else. Don't lean on `migrations_unapplied` in the status report
   here: it counts the migrations the running code knows and the database lacks, so old code on a newer database reads 0.
5. A rollback puts the old **code** back, but a unit file the newer release added (a new timer, say) stays installed and
   enabled until you remove it by hand (`systemctl disable --now <unit>`, delete the file in `/etc/systemd/system`, `daemon-reload`).
   The old release doesn't know it and never removes it.
6. If nothing helps, check out the last good release (`git -C /opt/training/app checkout vN.N.N`) and run `ops/bootstrap.sh`;
   the dumps in `backups/` are the way back for the data.
7. Last, when the app is right again (`ops/manage.sh status-report`, and the page): clear the record by hand with
   `ops/update.sh vN.N.N`, the release you are now on (`git -C /opt/training/app describe --tags`). It answers
   `update (vN.N.N is already running): ok` and writes `current`, and the problem leaves the status report. Until you do,
   the page's "Update to vN.N.N" stays refused; a button can't clear the record.

**Back from v0.3.8 to an older release** (a `rolled_back` update to v0.3.8, or going back by hand with a pre-update
dump): v0.3.8 keeps a pool swim's lengths in its streams file, and an older release can't read such a file. Its swims
then show no chart, and an edit of one is refused with `streams_unreadable`. Once the older release runs, repair it
with `ops/manage.sh recompute --all`: it reads every file again and writes the streams its own way. **Run it right
away, before you change any threshold.** A threshold change works every load out again from the streams, and a
workout whose streams the older release can't read then loses its load, so your fitness misses those swims until a
recompute has read them again. Nothing is lost for good (the raw files are kept).

**After the update that brings the page "Thresholds"** there is nothing to run, and no number changes by itself. Open
"Thresholds" and set your values there: type them in, or accept a suggestion after looking at its reasons. Each change
works your load, fitness and form out again (about 15 seconds for 1,700 workouts on the dev box); the pages say
"Updating" and refresh by themselves. After a power cut or a killed worker in the middle of that there is nothing to
do: about a minute after the worker runs again it goes on where it was. A job that lost its worker three times is
counted as failed on the status page; `ops/manage.sh recompute` (or the next update) then does its work. An older release reads the values you set there as they are.

**Back from v0.3.9 to an older release** (a `rolled_back` update to v0.3.9, or going back by hand): v0.3.9
stores your word on a workout's records ("Leave out", "It's fine") in a new column, and going back drops it.

- A `rolled_back` update, or going back by hand with the pre-update dump: the database is as it was before the
  update, so there are no choices to lose. Anything you chose after the update is gone with the rest of what
  changed since the dump.
- Going back by hand without that dump: first, still on v0.3.9, run
  `ops/manage.sh migrate training 0013 --noinput`. That migrates 0014 down: **it drops the column and every
  choice you made** (the edit rows keep your names, sports and ratings). Then check out the older release and
  run `ops/bootstrap.sh`. Your left-out workouts are still out of the stored records until the records are
  worked out again: the next new workout does that, or `ops/manage.sh recompute --all` at once (it reads every
  file again: it takes a while). Don't skip the migration: the older release would still run (the column's
  default lets it write its edits), but it knows nothing of your choices, so its records count every workout
  again and its merge treats a workout that carries only a choice as unedited.

**The update to v0.5.0 reads your FIT files once more** (your resting heart rate, as your watch saved it): the `recompute`
step saves the job, and the worker does it after the update. For about 900 workouts that takes a minute or two (longer on a slow disk). Every page shows the right numbers
meanwhile; only the suggestion for your resting heart rate waits, and the Thresholds page says so. Nothing changes until you
accept it there.

**The update that brings the page "Progress" reads every file once more too**, in the same way (see "Checking the progress
answers"). One thing it can't know: **the e-bike rides of the Strava list you imported before count as normal rides** until
that list is imported once more, because the app didn't keep that word. Rides are never said to be better or worse on
climbs, so no word is wrong meanwhile, but your line uphill can look better than it was. So after the update run the
import of both exports once more (`ops/import.sh both ... --import-for-real`, above): it stores nothing twice.

**Back from v0.5.0 to an older release**: the value is kept in two new columns of the stored files.

- A `rolled_back` update, or going back by hand with the pre-update dump: the database is as it was before the update.
- Going back by hand without that dump: the older release runs on the database as it is. To take the columns away too, run
  `ops/manage.sh migrate training 0016 --noinput` first, still on v0.5.0. Nothing of yours is lost: the values are read
  from the kept files again at the next update. **A resting heart rate you accepted stays**, as every value you set: remove
  it on the Thresholds page if you don't want it.

**Back from the release with "Not training" to an older one**: your marks are kept in one new column.

- A `rolled_back` update, or going back by hand with the pre-update dump: the database is as it was before the update.
- Going back by hand without that dump: the older release runs on the database as it is, but it counts every workout
  again, once the numbers are worked out (`ops/manage.sh recompute --all` does it at once). Your marks wait in the column
  for the newer release, but the older one's merge may delete a workout whose only edit is the mark. To take the
  column and the marks away, run `ops/manage.sh migrate training 0017 --noinput` first, still on the newer release.

**Back from the release with cards on Home to an older one**: the cards you chose and your "Not now" are kept in two new
tables, nothing else.

- A `rolled_back` update, or going back by hand with the pre-update dump: the database is as it was before the update.
- Going back by hand without that dump: the older release runs on the database as it is, without the cards. They are there
  again on the newer release. To take the two tables away too, run `ops/manage.sh migrate training 0019 --noinput` first, still
  on the newer release: only your choice of cards is lost.

### If an update was cut off

A restart of the container, `systemctl stop trailden-update`, the unit's two-hour limit or a kill for memory ends
`update.sh` where it is. Nothing rolls that back, and `update-result` goes on saying `running`. The next `update.sh` that
runs (the daily check, a button, or you) sees that nobody holds the update lock any more, prints
`the last update, vA to vB, was cut off before it ended` and records it as `rollback_failed` with the step `none`: the
status report then lists the problem `update_rollback_failed`. (Until that run the page says "running"; after two
hours it shows the buttons again.) The buttons can't make it worse: from then on "Update to ..." is refused and changes
nothing (an update on top of whatever the cut-off one left behind, an empty database if it was cut off inside a
rollback, would dump it, migrate it and call it `updated`), and a check leaves the record as it is. Repair by hand. As root:

1. `systemctl is-active trailden-migrate`: if it says `active`, a migration is still running. Let it finish, or
   `systemctl stop trailden-migrate`. (After a restart of the container it never is.)
2. See how far the update got: `tail -n 20 /var/log/training-update.log` (don't paste it without reading it first), and
   `git -C /opt/training/app describe --tags` for the release the code is on now.
3. The last lines say `update vA -> vB` or `fetch`, and no `bootstrap of vB`: nothing was changed but a dump. Start the
   update again.
4. The last line is `bootstrap of vB`: the new release was being set up. Finish it with `ops/bootstrap.sh` (it does
   only what is missing). Or go back: `git -C /opt/training/app checkout vA`, then
   `ops/restore.sh --db-only /srv/training/data/backups/trailden-<time>-pre-update.dump` (the newest `-pre-update` one:
   the dump this update took), then `ops/bootstrap.sh`.
5. The last lines say `rolling back`, `restoring ...` or `bootstrap of the old release`: it was cut off inside the
   rollback, and the database may be empty or half-way. Do the three "go back" commands of point 4 (the log line
   `restoring ...` names the dump). Don't run `ops/bootstrap.sh` before the restore: it would make a new, empty database
   if there is none.
6. `ops/manage.sh status-report`, and look at the page.
7. Last, when the app is right again: `ops/update.sh vN.N.N` with the release you are now on. It answers
   `update (vN.N.N is already running): ok`, and that replaces the record, so the problem leaves the status report.
   A button can't do that: only a run by hand (see "What the status page reads").
