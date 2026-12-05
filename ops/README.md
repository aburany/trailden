# ops: running the app on the NAS

The app runs in its own container, `training`, on the NAS (Ubuntu 24.04). Claude has no login there:
Ákos runs these scripts as root inside it (`ssh truenas`, then `sudo incus exec training -- bash`) and
pastes what they print. Every line they print is safe to paste: no secrets, nothing from the data.

| Script | What it does |
|---|---|
| `bootstrap.sh` | Checks the container, then installs what is missing, starts the web app and the worker, and checks they answer. Safe to run again. `--preflight` only checks (and leaves nothing behind). `--non-interactive` asks no question (the Garmin key prompt is skipped): `update.sh` uses it. One at a time (a lock). Exit code `0`: every step worked; `1`: a core step failed; `3`: only the optional steps (`tunnel package`, `tunnel`) failed, and the app runs. |
| `update.sh` | Looks for a newer release and updates to it, with a backup first and a rollback if it fails. The status page's buttons start it. `update.sh --check` only looks, `update.sh vN.N.N` updates by hand. See "Updates". |
| `backup.sh` | Dumps the database to the NAS dataset and enters the dump in the manifest. The nightly timer runs it. See "Backups". |
| `restore-test.sh` | Proves the newest backup restores: into a scratch database, then compares the row counts. The monthly timer runs it. |
| `restore.sh <dump>` | Replaces the live database with a dump that `backup.sh` made. For a disaster: see "After a disaster" (`--unlisted`). |
| `set-secret.sh garmin` | Asks for the Garmin key (hidden) and stores it. Run again to replace it. |
| `set-secret.sh tunnel` | Asks for the Cloudflare tunnel token (hidden) and stores it in a file of its own. Run again to replace it, then run `bootstrap.sh` again. |
| `set-config.sh access` | Asks for your Cloudflare team name, the Access application's AUD tag and your email (not secret, so they show as you type; nothing is printed back), checks them with the app's own rules, saves them in `app.env` and restarts the web app. |
| `garmin-check.sh` | Does the key work, and does Garmin send the full FIT file? Counts and yes/no only. |
| `inventory.sh` | Unpacks one of your export ZIPs (Strava, Garmin) from the inbox and says what is in it, with no personal value: names are masked, values never shown. Without an argument it lists the inbox. See "Describing an export". |
| `manage.sh <command>` | Runs a `trailden-web` command as the app user with the app's settings, for example `ops/manage.sh status-report` (the report to paste into the chat) or `ops/manage.sh migrate --noinput`. No terminal, so not for commands that ask questions. |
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
| `/etc/training/secrets.env` | secrets, as `NAME='value'` lines (the Garmin key, the app's secret key) | root, 600 |
| `/etc/training/app.env` | settings that are not secret, as `NAME='value'` lines (the allowed host names; the three Cloudflare Access values, written by `set-config.sh access`) | root, 600 |
| `/etc/training/tunnel-token` | the Cloudflare tunnel token and nothing else: no `NAME=`, no quotes, no line end. Not in `secrets.env`, so the web app never sees it | root, 600 |
| `/etc/training/tunnel-token.sha256` | the sha256 of the token file the tunnel was last started with, so a changed token restarts it. Never printed | root, 600 |
| `/etc/systemd/system/trailden-web.service`, `trailden-worker.service`, `trailden-tunnel.service` | copies of `ops/systemd/` | root, 644 |
| `/usr/share/keyrings/cloudflare-main.gpg`, `/etc/apt/sources.list.d/cloudflared.list` | Cloudflare's signing key (copied from `ops/keys/`) and its package line | root, 644 |
| `/usr/bin/cloudflared` | the program, from Cloudflare's package | root |
| `/opt/training/deployed-rev` | the git commit the services were last (re)started on | root |
| `/var/lib/trailden-state` | the one folder root writes for the status page. Only root can write there, so the app user (which could be compromised) reads what is in it and can never change or replace any of it. Made by `bootstrap.sh` (step `state`) and by every script that writes there, which refuses it if it is a link or anything but root's own | root, 755 |
| `/var/lib/trailden-state/release` | one line, the release tag (`v1.2.3`, or `unknown`); the status page shows it | root, 644 |
| `/var/lib/trailden-state/update-available`, `update-check`, `update-result`, `backup-result`, `restore-test-result` | what the scripts tell the status page, as `key=value` lines of fixed words (see "What the status page reads") | root, 644 |
| `/var/lib/trailden-state/backups` | the **manifest**: one line for each dump `backup.sh` made (name, size, sha256, kind, time). Only a dump listed here, whose sha256 still matches, is restored, tested or rotated away. It lives on the container's own disk, so it is lost with the container (see "After a disaster") | root, 644 |
| `/var/lib/training` | the app user's home: state such as the Garmin token cache | training, 700 |
| `/var/lib/training/update-request` | the one line the status page's buttons leave for root: `check` or `update vN.N.N`. The only file in the app's home that root looks at: it reads it without blocking (a plain file, at most 64 bytes) and deletes it as soon as it is read. Files an older release kept in the app's home (`release`, `update-result` and the others above) are removed by `bootstrap.sh` and never read | training, 640 |
| `/srv/training/data/backups` | the database dumps, `trailden-<UTC time>.dump`. Written by the app user: it is the one user known to reach the dataset. Nothing in it is believed unless the manifest lists it | training, 750 (files 640) |
| `/var/log/training-update.log`, `/var/log/training-backup.log` | the tools' own output for `update.sh`, and for `backup.sh`, `restore.sh` and `restore-test.sh` (never printed) | root, 600 |
| `/run/trailden/trailden-update.lock`, `trailden-db.lock`, `trailden-bootstrap.lock`, `trailden-inventory.lock` | one update or check at a time (a restore takes this one too); one backup, restore or restore test at a time; one bootstrap at a time; one inventory at a time. The folder `/run/trailden` is made by the scripts for root alone: a lock file in a folder the app user can write (`/run/lock`) could be a link it planted. A script that can't use the folder says so (exit 1); "busy" is exit 75 | root, 700 |
| `/srv/training/inbox` | NAS dataset: your exports. The app can read but never write | NAS ACL |
| `/srv/training/data` | NAS dataset: the app's files and the nightly database dump | training, 750 |
| `/srv/training/data/unpacked/<UTC time>/`, `<UTC time>.inventory.txt`, `.inventory.json` | what `inventory.sh` unpacked, and its report, next to it. Yours to delete | training, 750 |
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
| packages, uv, user, python, database | as before: apt packages, the pinned uv, the `training` user, `uv sync` into `/opt/training/venv`, the PostgreSQL role and database. `packages` asks apt only when a package is really missing (`dpkg-query`), so an update doesn't fail because a mirror is down for a day; when it does, it first brings Cloudflare's signing key up to date from `ops/keys/` (the `apt-get update` there reads Cloudflare's list too) and installs only what is missing |
| state | makes `/var/lib/trailden-state` (root, 755; refused if it is a link or not root's own) and removes the files older releases left in the app's home (`release`, `update-available`, `update-check`, `update-result`, `backup-result`, `restore-test-result`), by name, with `rm -f`: never read, never followed |
| updates | points git at the read-only deploy key, with `BatchMode=yes` (git never waits for a question; set on every run, so an existing install gets it) |
| secret key | if `TRAILDEN_SECRET_KEY` isn't in `secrets.env`, makes one (64 URL-safe characters from Python's `secrets`) and stores it. Never printed, never on a command line. A key that is there but shorter than 32 characters is not replaced: the step fails and says so |
| app config | creates `app.env` with `TRAILDEN_ALLOWED_HOSTS` if the file is missing. An existing file is never rewritten (only its mode is put right) |
| release | writes the checkout's exact git tag (or `unknown`) to `/var/lib/trailden-state/release` |
| migrate | `ops/manage.sh migrate --noinput` (the app's tables and Procrastinate's) |
| services | copies the two unit files into `/etc/systemd/system` if they differ, reloads systemd, enables both, and restarts them when a unit file changed, when the git commit is not the one recorded in `/opt/training/deployed-rev`, or when one isn't running |
| timers | makes `/srv/training/data/backups` as the app user, installs the update path, the three timers and their four oneshot services, reloads systemd when a file changed, enables the four `.path` and `.timer` units and (re)starts those that changed or aren't running. It never restarts a `.service`: this step runs inside `trailden-update.service` during an update |
| health | polls `http://127.0.0.1:8000/healthz` for up to 30 seconds and expects exactly `ok`; then checks both units are running. On failure it prints each unit's `ActiveState`, `SubState`, `Result` and `ExecMainStatus` (codes only, no journal text), which tells a sandbox failure from the app refusing to start |
| tunnel package (optional) | refuses if the container isn't Ubuntu noble. Copies `ops/keys/cloudflare-main.gpg` to `/usr/share/keyrings/` (only if its sha256 is the pinned one, and only if it differs), writes `cloudflared.list`, and installs `cloudflared` with apt if the program is missing or older than 2025.4.0. The program must be `/usr/bin/cloudflared` (a link to it is fine): the unit file runs that path. Prints `tunnel package (cloudflared N.N.N)` |
| tunnel (optional) | no token file yet: prints `tunnel: waiting for the token (ops/set-secret.sh tunnel)` and goes on (not a failure; nothing is installed). With a token: installs the unit, reloads systemd, enables it, and (re)starts it when the unit file changed, the token changed (its sha256 against the one in the marker) or it isn't running. Then it waits a few seconds and checks the unit is active and still the same process. The marker is written only after that works, so a bad token is tried again on the next run. A token file with odd characters is refused and never shown |
| secrets | the Garmin key prompt, always last |

If an optional step (`tunnel package`, `tunnel`) fails, the run goes on with the rest, says so, and ends with exit code **3**
instead of 0 (a failure of a core step still stops there with 1). With `update.sh` that is an update that worked
(`updated_with_warning`, see "Updates"), never a rollback. `bootstrap.sh` takes the lock `trailden-bootstrap.lock` after its
checks, so a run by hand and the one an update starts can't overlap: the second waits up to 15 minutes, then says
`bootstrap: another bootstrap is running, nothing done` (exit 75).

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
`curl` and `apt-get`, check the unit files (parsed; `systemd-analyze verify` finds no unknown directive), and
check the pinned key (checksum, and the primary key's fingerprint with `gpg` in a throwaway home). Nothing runs
or fakes `cloudflared` and nothing contacts Cloudflare. Only the NAS can show:

- that Cloudflare's repository accepts the shipped key and the line `... noble main`. (The dev machine's own
  `cloudflared.list` uses the suite `any` instead of `noble`: if apt says the `noble` suite isn't there, that is the
  other line to try. The key file the dev machine installed in April 2026 has the same sha256 as `ops/keys/`.)
- `dpkg -L cloudflared`: the dev machine's copy of the package lists only `/usr/bin/cloudflared`, a man page and a
  changelog, and no unit files. (That machine has units named `cloudflared.service` and `cloudflared-update.*` that
  are not in the package: they were made some other way, probably by `cloudflared service install`, which this setup
  never runs.) Check the same on the NAS, and that no unit or timer named `cloudflared*` appears:
  `systemctl list-unit-files 'cloudflared*'`.
- the words `cloudflared --version` prints. The check takes the first `N.N.N` in them (the dev machine's package is
  version 2026.10.4, so the shape is `year.month.number`). If the step says it can't read a version, paste the line it
  printed.
- `DynamicUser=yes` and `LoadCredential=` inside the Incus container (a dynamic user needs a range of free user ids
  there). `${CREDENTIALS_DIRECTORY}` in `ExecStart=` was tried here with a stand-in program in a user systemd 255
  (the program saw the token file with exactly the token's bytes); the NAS's systemd is checked by the unit starting.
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
- the paths `bootstrap.sh` took here without a real program: it has never seen a successful install of cloudflared,
  a "too old" version, or a version line it can't read. Those three branches of `tunnel package` are only tried on the NAS.
- the wording of the Cloudflare dashboard pages below (read on 4 December 2026; they change).

For updates and backups (step 3) the tests run the real scripts against a made-up git repository (every release tag holds
stand-in setup scripts), a private PostgreSQL 16 with the app's own tables (made by its real `migrate`, owned by a plain
role, filled with made-up rows), and stand-ins for `systemctl`, `systemd-run`, `curl`, `runuser` and `setpriv`. The unit
files are parsed and `systemd-analyze verify` finds no unknown directive. Only the NAS can show:

- that **root in the container can't be relied on** to write the dataset, so the scripts never ask it to: the dumps and the
  backup folder are made by the app user (`setpriv`), and `pg_dump` runs as `postgres` and writes into a pipe. The test
  stand-in for `setpriv` just runs the command, so "the file is owned by the app user, mode 640, on the dataset" is only
  seen on the NAS: `ls -l /srv/training/data/backups` after the first `ops/backup.sh`. If the dataset has NFSv4 ACLs,
  look at what `chmod 640` really did there;
- `systemd` itself: that `trailden-update.path` starts the service once per request, and again for a second request
  after the first has finished, without ever hitting its start limit (`TriggerLimitBurst=5` in 60 seconds). Press
  "Check for updates" twice, a minute apart, and look at `systemctl status trailden-update.path`;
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
- that `trailden-backup.service` and `trailden-restore-test.service` work without `NoNewPrivileges` (left out on
  purpose: `runuser` and `setpriv` switch users) and that adding it would not break them;
- that `git fetch --tags --prune --prune-tags origin` with the read-only deploy key reaches GitHub from the container
  (`ops/update.sh --check`), and that `git checkout` of a tag then succeeds in `/opt/training/app` (owned by root);
- the first real `ops/restore.sh` and `ops/restore-test.sh` on the NAS's PostgreSQL (the tests ran PostgreSQL 16.x from
  Ubuntu; the container has the same package), and how long the nightly dump and the monthly test take on the real data;
- a rollback with a real failing release. Try it once on purpose before relying on it: tag a test release whose
  `bootstrap.sh` fails, and press the button.

## How a secret travels

You type it into `set-secret.sh` (`read -s`, nothing on screen). It is checked (one line of printable
ASCII, no quotes, backslash, `$` or backtick) and written with the shell's own `printf`, so it never
shows up in a process list. A program that needs it is started by systemd (`systemd-run` with
`EnvironmentFile=`): systemd reads the file as root and hands the value to the program, which runs as
the app user. The value is never on a command line, in this shell or in a log.

The tunnel token travels differently, so that it is never in the environment or on a command line: it sits in
its own root-only file, and `trailden-tunnel.service` has `LoadCredential=token:/etc/training/tunnel-token`.
systemd gives that one service a private copy of the file, and the program is started with
`--token-file ${CREDENTIALS_DIRECTORY}/token`. Cloudflare's own example puts the token on the command line, where
`systemctl status` shows it: this does not. The file holds the token without a line end because Cloudflare's page
doesn't say whether a line end is trimmed.

## Downloads during setup

- Ubuntu packages through apt (signed by Ubuntu).
- uv from `github.com/astral-sh/uv` releases, pinned version and sha256 in `bootstrap.sh`.
- Python packages from PyPI, every one pinned with its hash in `uv.lock`.
- The code from GitHub over SSH, with GitHub's host key pinned in `/etc/training/known_hosts`.
- `cloudflared` through apt from `https://pkg.cloudflare.com/cloudflared`, checked with the key in `ops/keys/`.
  The version is not pinned: the first install takes the newest one, bootstrap never upgrades it afterwards.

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
   after that Trailden's home page says who you are. On the NAS, `ops/manage.sh status-report` should now say
   `login_configured: yes` and `tunnel: running`.

Later:

- **A new token:** `ops/set-secret.sh tunnel`, then `ops/bootstrap.sh` (it restarts the tunnel because the file changed).
- **Switch the tunnel off:** `systemctl disable --now trailden-tunnel`. Deleting the token file alone does not stop it.
- **A newer cloudflared:** `apt-get update && apt-get install --only-upgrade cloudflared`, then
  `systemctl restart trailden-tunnel`. Bootstrap installs the program when it is missing or older than 2025.4.0 and
  leaves it alone otherwise.
- **Don't paste `systemctl status trailden-tunnel` or journal lines** without reading them first: the program's own
  messages are not filtered. What is safe: the lines `bootstrap.sh` prints, and `ops/manage.sh status-report`.
- **The status page and report** have a `tunnel` line: `running`, `not running` (the unit is there and isn't running:
  a problem), `not set up` (no unit yet) or `unknown` (systemd could not be asked). It says whether the service is up, not
  whether Cloudflare accepted it.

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
| `/var/lib/trailden-state/backup-result` | `time`, `outcome` = `ok`, `dump_failed` or `write_failed`, `kind` = `nightly` or `pre-update`, `size_mb`, `kept` (dumps in the manifest), `unlisted_files` (dump-shaped files in the folder that the manifest does not list) | `backup.sh` |
| `/var/lib/trailden-state/restore-test-result` | `time`, `outcome` = `ok`, `count_mismatch`, `restore_failed`, `no_backup` or `no_space`, `tables`, `mismatched`, `mismatched_tables` (names, comma separated), `migrations` = `same`, `differ` or `unknown`, `unlisted_files` | `restore-test.sh` |
| `/var/lib/trailden-state/backups` | the manifest (not read for its words: the status page counts the dumps it lists that are in the folder) | `backup.sh` |

`update-result`'s `outcome` is one of `running`, `updated`, `updated_with_warning`, `current`, `refused`, `rolled_back`,
`rollback_failed`, `bad_request` and `busy`; its `step` is the part of the update that stopped (`fetch`, `tag_moved`, `tag`,
`dirty`, `backup`, `checkout`, `bootstrap`, `restore`, `rollback`; also `request` and `lock`, and `none`; for
`updated_with_warning` the optional step that failed, `tunnel_package` or `tunnel`); `restored` says whether the
database was put back from the dump. The status report (`ops/manage.sh status-report`) has the lines
`update_available`, `last_update`, `last_check_age`, `last_backup`, `backups_kept` and `last_restore_test`. These are
problems: a backup that never ran, failed, can't be read or is more than 36 hours old; no dump in the folder; a restore
test that failed or is more than 45 days old; an update whose rollback failed. A restore test that has never run is not (the
first one runs on the first of the month).

## Updates

The status page has an "Updates" box with two buttons. The web app can't run code as root, so a button only leaves a note:

1. "Check for updates" writes `check`, and "Update to vN.N.N" (shown only when the last check found a newer release) writes
   `update vN.N.N`, as one line in `/var/lib/training/update-request`. The line is written to a temporary name and renamed
   into place. The page only offers the release it read itself from `update-available`, and refuses any other version
   in the form.
2. `trailden-update.path` sees the file and starts `trailden-update.service`, which runs `ops/update.sh --from-request` as root.
3. `update.sh` takes the note first of all: it reads it (at most 64 bytes, ASCII, and only if it is a plain file: it is opened
   without blocking and without following a link, so a pipe or a link planted there can't hang root or lead it anywhere,
   and the read has a time limit) and deletes it, before the lock and before anything else that can fail, so the path
   unit can't start it again and again. Only two
   exact shapes are accepted. An update request is only believed when it names **the newest release root's own fetch
   finds** and that release is **newer than the one running**: a forged note can't send the app back to an old release.
   By hand (`ops/update.sh vN.N.N`) any release that exists is allowed.
4. If another update or check holds the lock, the request is answered with `busy` and dropped: press the button again. If
   the lock can't be used at all (`/run/trailden` isn't root's own folder), that is a refusal at step `lock`, not `busy`.
   The page itself also refuses a button press (409) while a request is waiting or an update is running.
5. If the path unit is down, nothing picks the request up, and it stays in the folder: the page says "A request is
   waiting" and shows no buttons. Run `ops/update.sh --from-request` as root to take it by hand (or delete
   `/var/lib/training/update-request`), and look at `systemctl status trailden-update.path`.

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
   Exit code 0 is `updated`. Exit code **3** means only the optional steps (the tunnel's package or the tunnel) failed: the
   app, the worker and the database are fine, so that is **not** a failed update and never a rollback. The outcome is
   `updated_with_warning` and the step names what failed (`tunnel_package` or `tunnel`); the status page says so in words. Look
   at the end of `/var/log/training-bootstrap.log` and run `ops/bootstrap.sh` again by hand. Any other failure is rolled back.

Every step that can hang has a bound (fetch 2 minutes, a bootstrap 15, a dump or a restore 30; the processes it started
are killed with it), so a hang is a failure that gets rolled back, not a kill of the whole update. The unit's own
`TimeoutStartSec` (2 hours) is only the last stop.

If step 4 or 5 fails, the update is rolled back: the old commit is checked out again; the pre-update dump is restored
(`ops/restore.sh --yes --db-only`, which first checks it against the manifest and its sha256) **only if the list of applied
migrations changed** (or can't be read to tell); then **the old checkout's** `bootstrap.sh --non-interactive` runs
(its exit code 3 counts as fine here too), which puts the old packages, the old migrate and the old services
back; then the web app and the worker are **restarted and asked** (`/healthz`), because the old bootstrap restarts them
only when something changed, and a new release that failed early left them running with the new code in the virtualenv. The
outcome is `rolled_back`; the step says where it failed. Why not always restore: a failed update may have
changed nothing in the database, and a restore throws away the minutes of data since the dump. Why the restore is
database-only: the virtualenv holds the *new* release's code until the old bootstrap syncs it, and `migrate` run from
there would apply the new migrations to the restored database again. If the restore or the old release's bootstrap
fails too, the outcome is `rollback_failed` and the services may be stopped: see "If an update fails".

`update.sh` is never changed under its own feet: every line is in a function and the last line runs `main` and exits,
because `git checkout` replaces the file while it runs. The detail of every step goes to `/var/log/training-update.log`.
What `update.sh` prints, and writes to `update-result`, is fixed words and release tags only. A log that can't be written to
(a full disk) is replaced by nothing, for `update.sh`, `backup.sh`, `restore.sh` and `restore-test.sh` alike: it never stops an
update, and above all never a rollback.

**The first update to the release that has the `/var/lib/trailden-state` folder.** The `update.sh` that runs it is still the
old one, held in memory: it writes its result to the old place (`/var/lib/training/update-result`), which the new web app no
longer reads, so the status page says `none yet` until the next update or check (and a new `update-check` after the next daily
check). The old `update.sh` also treats exit code 3 as a failure; the new `bootstrap.sh` exits with 3 only when the tunnel steps
failed, so if they do on that one update it is rolled back as before. The old dumps in the backup folder are not in the manifest
(see "Backups"); the pre-update dump of that update is made by the old `backup.sh` and isn't either, and the old `restore.sh`
restores it by itself. The new `bootstrap.sh` removes the old files in `/var/lib/training` (step `state`).

The first release that has these scripts has to be installed by hand (the old checkout has no `update.sh` yet):
`git -C /opt/training/app fetch --tags && git -C /opt/training/app checkout vN.N.N && /opt/training/app/ops/bootstrap.sh`.
After that, updates come through the page, or `ops/update.sh vN.N.N`.

To release: tag a commit `vN.N.N` and push the tag. The NAS notices it at the next check.

## Backups

`trailden-backup.timer` runs `ops/backup.sh` every night at 03:30 (up to 15 minutes later; a night missed because the box
was off runs at the next start). The dump is `pg_dump --format=custom` of the `training` database, made logged in as the app's own database role (not as
PostgreSQL's superuser: what is in the database is the app's), written into a temporary name by the app user, **read back
completely** (`pg_restore -f /dev/null` as the app user reads every block; the table of contents alone would not notice a file
cut short), its size and sha256 noted, made mode 640, renamed to
`/srv/training/data/backups/trailden-<UTC yyyymmddTHHMMSSZ>.dump` and **entered in the manifest**, `/var/lib/trailden-state/backups`
(root's own: the app user can't write it). The update's dump has `-pre-update` before `.dump`. If the manifest can't be written
the new dump is removed again and the run is a `write_failed`.

**The backup folder belongs to the app user, so a file in it proves nothing.** Only dumps the manifest lists, whose size and sha256
still match (read as the app user, only as a plain file: a link or a pipe in its place is refused, never waited for), are
restored, tested or rotated away. Any other dump-shaped file is **never deleted and never restored**, and is counted as
`unlisted_files` in `backup-result` and `restore-test-result`. A listed dump that has changed is not rotated away either, and
leaves the manifest. What this stops is a crafted or swapped dump being put to use by root; it does not stop the app user
deleting dumps (it owns the folder: the NAS dataset's snapshots are the protection there). One thing it cannot close: a file
could be swapped for another in the instant between the check and the restore; the restore then runs as the app's own database
role, so what it can do is what the app could do to its own database anyway.

Rotation runs after a good dump only, so a failing night never shrinks the stock. It goes by the date **in the file name** (of the
dumps the manifest lists), and
touches only names of exactly that shape (anything else in the folder is left alone):

- the newest 14 nightly dumps,
- and the newest nightly dump of each of the 12 newest months that have one (a gap in the backups doesn't cost the
  history before it),
- and, apart from those, the newest 5 pre-update dumps.

**Secrets are not in a dump.** They are in `/etc/training` (the Garmin key, the tunnel token, the Access settings), on the
container's own disk: type them again after a disaster. The folder is on the NAS dataset, so the dumps survive the loss of the
container, and the dataset's snapshots cover them.

`trailden-restore-test.timer` runs `ops/restore-test.sh --fresh` on the first of every month at about 05:00. It takes a new
dump (so the one it tests is seconds old), checks that the disk of PostgreSQL's data folder has at least **twice the live
database's size** free (else the result is `no_space` and nothing is restored: a full disk would stop the live database too),
restores the dump **as the app user** into the scratch database `trailden_restore_test` (always dropped
again, even after a failure), and compares the number of rows of every table with the live database, and the list of
applied migrations. The tables that change every minute are left out: `procrastinate_*` (the job queue) and
`core_workerheartbeat`. The counts are asked for as the app user too. The result is `ok`, `count_mismatch` (with the table names
and numbers, never row contents), `restore_failed`, `no_backup` (no dump in the manifest, whatever else is in the folder) or
`no_space`. Without `--fresh` it tests the newest nightly dump, so a row added since shows as a mismatch:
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
   name, a link, an encrypted member): paste the lines, nothing was written. If it stops with no message at all (exit
   137: the memory limit of 3 GB), run it again with `--memory-gb 6`. If it stops after the unpacking, the script says where
   the files are (`rm -r` that folder when you are done).
   Column names and JSON keys are shown only when they are generic English words from a fixed list (`Elapsed Time`,
   `avgHr`); a column in another language, or any name with a digit, shows as `<cell 4-8 chars>` or `<key>`. Column names
   are not personal: tell Claude the ones you want to know about and the list can be extended.
5. When done, delete the unpacked copy: `rm -r /srv/training/data/unpacked/<UTC time>` (and the two report files).

What the script does: reads the inbox as the app user, takes a lock (one at a time), removes any `.partial-*` folder a
killed run left, and starts `trailden-engine inventory` as uid 568 with `systemd-run` in a sandbox: `ProtectSystem=strict`
with only `/srv/training/data/unpacked` writable, the inbox `ReadOnlyPaths`, `PrivateNetwork=yes`, `NoNewPrivileges=yes`,
`PrivateTmp`, `PrivateDevices`, `ProtectHome`, `LockPersonality`, `MemoryMax=3G` (`--memory-gb N`), `TasksMax=64` and a 4-hour
limit, under the unit name `trailden-inventory`. When systemd stops the unit (the script's Ctrl-C or SIGTERM, or the 4-hour
limit) the program turns the SIGTERM into a normal exit, so a half-made `.partial-*` folder is removed; only a kill by force
(or the memory limit) leaves one, and the next run removes it. It never prints the ZIP's name after the list. The rules of the unpacking and of the report are in
`engine/README.md`, "Archives and the inventory". Even so, read the report before you paste it: it shows CSV column names
and JSON keys that are generic English words from a fixed list (see the "not caught" notes there).

What only the NAS can prove: that every sandbox property is accepted inside the Incus container (the web and worker units
already use most of them; `ReadOnlyPaths` and `PrivateNetwork` are new here, and the tests only check that the script asks for
them: if systemd refuses one, the script says `inventory (#N): FAILED` and the exit code, and that property is the first
suspect); that `MemoryMax` and `TasksMax` are enforced inside the Incus container (cgroup v2 limits can need the container's
delegation; if not, the script still runs, without the limit, and says nothing: check with `systemctl show trailden-inventory`
during a run); that uid 568 can read the
inbox files through the NAS ACL and write the `unpacked` folder; that `systemd-run --wait` returns the program's exit code
(the script relies on it to tell success from a refusal); how long a real export takes; and what the two real exports hold.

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
5. Type the secrets again: `ops/set-secret.sh garmin`, `ops/set-secret.sh tunnel`, then `ops/bootstrap.sh`.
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
`rollback_failed` (the app may be stopped). For `rollback_failed`:

1. `ops/manage.sh status-report` and `systemctl status trailden-web` tell what runs. The log
   `/var/log/training-update.log` has the detail (as root; don't paste it without reading it first).
2. If the `step` was `restore`: the database is empty or old. Restore the pre-update dump by hand:
   `ops/restore.sh --db-only /srv/training/data/backups/trailden-<time>-pre-update.dump` (the newest `-pre-update` one),
   then `ops/bootstrap.sh` from the release you are on (`git -C /opt/training/app describe --tags`).
3. If the `step` was `rollback`: the database is fine, the old release's setup failed. Run `ops/bootstrap.sh` and read what it says.
4. A bootstrap that was killed by its time limit (15 minutes) can leave a transient `manage.sh` unit running (`systemctl list-units
   'run-*.service'`): `migrate` was started through `systemd-run`, which the time limit does not reach. It ends by itself when the
   command ends; `systemctl stop <unit>` ends it at once. The risk is a migration that is still running while the old release's
   bootstrap starts: look at `ops/manage.sh status-report` (`migrations_unapplied`) before you trust the rollback.
5. A rollback puts the old **code** back, but a unit file the newer release added (a new timer, say) stays installed and
   enabled until you remove it by hand (`systemctl disable --now <unit>`, delete the file in `/etc/systemd/system`, `daemon-reload`).
   The old release doesn't know it and never removes it.
6. If nothing helps, check out the last good release (`git -C /opt/training/app checkout vN.N.N`) and run `ops/bootstrap.sh`;
   the dumps in `backups/` are the way back for the data.
