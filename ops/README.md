# ops: running the app on the NAS

The app runs in its own container, `training`, on the NAS (Ubuntu 24.04). Claude has no login there:
Ákos runs these scripts as root inside it (`ssh truenas`, then `sudo incus exec training -- bash`) and
pastes what they print. Every line they print is safe to paste: no secrets, nothing from the data.

| Script | What it does |
|---|---|
| `bootstrap.sh` | Checks the container, then installs what is missing, starts the web app and the worker, and checks they answer. Safe to run again. `--preflight` only checks. |
| `set-secret.sh garmin` | Asks for the Garmin key (hidden) and stores it. Run again to replace it. |
| `set-secret.sh tunnel` | Asks for the Cloudflare tunnel token (hidden) and stores it in a file of its own. Run again to replace it, then run `bootstrap.sh` again. |
| `set-config.sh access` | Asks for your Cloudflare team name, the Access application's AUD tag and your email (not secret, so they show as you type; nothing is printed back), checks them with the app's own rules, saves them in `app.env` and restarts the web app. |
| `garmin-check.sh` | Does the key work, and does Garmin send the full FIT file? Counts and yes/no only. |
| `manage.sh <command>` | Runs a `trailden-web` command as the app user with the app's settings, for example `ops/manage.sh status-report` (the report to paste into the chat) or `ops/manage.sh migrate --noinput`. No terminal, so not for commands that ask questions. |
| `systemd/` | The service files: `trailden-web.service`, `trailden-worker.service` and `trailden-tunnel.service`. `bootstrap.sh` installs them. |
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
| packages, uv, user, python, database | as before: apt packages, the pinned uv, the `training` user, `uv sync` into `/opt/training/venv`, the PostgreSQL role and database. Once `cloudflared.list` exists, `packages` first brings Cloudflare's signing key up to date from `ops/keys/`, because the `apt-get update` in that step reads Cloudflare's list too |
| updates | points git at the read-only deploy key |
| secret key | if `TRAILDEN_SECRET_KEY` isn't in `secrets.env`, makes one (64 URL-safe characters from Python's `secrets`) and stores it. Never printed, never on a command line. A key that is there but shorter than 32 characters is not replaced: the step fails and says so |
| app config | creates `app.env` with `TRAILDEN_ALLOWED_HOSTS` if the file is missing. An existing file is never rewritten (only its mode is put right) |
| release | writes the checkout's exact git tag (or `unknown`) to `/var/lib/training/release` |
| migrate | `ops/manage.sh migrate --noinput` (the app's tables and Procrastinate's) |
| services | copies the two unit files into `/etc/systemd/system` if they differ, reloads systemd, enables both, and restarts them when a unit file changed, when the git commit is not the one recorded in `/opt/training/deployed-rev`, or when one isn't running |
| health | polls `http://127.0.0.1:8000/healthz` for up to 30 seconds and expects exactly `ok`; then checks both units are running. On failure it prints each unit's `ActiveState`, `SubState`, `Result` and `ExecMainStatus` (codes only, no journal text), which tells a sandbox failure from the app refusing to start |
| tunnel package | refuses if the container isn't Ubuntu noble. Copies `ops/keys/cloudflare-main.gpg` to `/usr/share/keyrings/` (only if its sha256 is the pinned one, and only if it differs), writes `cloudflared.list`, and installs `cloudflared` with apt if the program is missing or older than 2025.4.0. The program must be `/usr/bin/cloudflared` (a link to it is fine): the unit file runs that path. Prints `tunnel package (cloudflared N.N.N)` |
| tunnel | no token file yet: prints `tunnel: waiting for the token (ops/set-secret.sh tunnel)` and goes on (not a failure; nothing is installed). With a token: installs the unit, reloads systemd, enables it, and (re)starts it when the unit file changed, the token changed (its sha256 against the one in the marker) or it isn't running. Then it waits a few seconds and checks the unit is active and still the same process. The marker is written only after that works, so a bad token is tried again on the next run. A token file with odd characters is refused and never shown |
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
- name lookups under `RestrictAddressFamilies` (the app makes none yet).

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
