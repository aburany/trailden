#!/usr/bin/env bash
# Sets up the training app in its NAS container, or repairs it. Run as root, from the checkout:
#   /opt/training/app/ops/bootstrap.sh              check, then set up what is missing
#   /opt/training/app/ops/bootstrap.sh --preflight  only the checks; changes nothing
#   /opt/training/app/ops/bootstrap.sh --non-interactive  no question is asked (the Garmin key prompt is skipped); ops/update.sh uses this
#
# Safe to run again: every step looks first and only changes what is missing. It never prints a
# secret or anything from your data, so every line is safe to paste. Tool output goes to the log.
#
# Exit codes: 0 every step worked; 1 a core step failed (it stopped there); 3 only the optional steps (the recompute,
# the tunnel package and the tunnel) failed: the app, the worker and the database are fine, and update.sh does not roll back for
# that. Only one bootstrap runs at a time (a lock of its own).
set -euo pipefail
umask 022
here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")  # before the cd: the path may be relative
cd /
# shellcheck source=ops/lib.sh
source "$here/lib.sh"

readonly UV_VERSION=0.13.8
# sha256 of uv-x86_64-unknown-linux-gnu.tar.gz, from GitHub's own release record (api.github.com).
readonly UV_SHA256=5acfd9177cfecf0bf87578f059728215ccc884388988f55f7a65041b57387d91
readonly UV_URL="https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-x86_64-unknown-linux-gnu.tar.gz"
# Tests point this at a temporary file; on the NAS it is always /var/log/training-bootstrap.log.
readonly LOG=${TRAINING_LOG:-/var/log/training-bootstrap.log}
# The commit the services were last (re)started on. Tests point this at a temporary file.
readonly DEPLOYED=${TRAINING_DEPLOYED_FILE:-$OPT_DIR/deployed-rev}
readonly UNITS=(trailden-web.service trailden-worker.service)
# How long the tunnel gets to settle after a (re)start before it is checked. Tests make it 0.
readonly TUNNEL_SETTLE=${TRAINING_TUNNEL_SETTLE:-5}
# How long saving the recompute's jobs may take (step recompute; it takes a second or two). Tests make it short.
readonly RECOMPUTE_TIMEOUT=${TRAINING_RECOMPUTE_TIMEOUT:-120}
readonly PACKAGES=(python3 postgresql-16 curl ca-certificates git openssh-client)
# The steps that may fail without failing the setup: the web address is not what the app needs to run, and numbers
# that wait for a recompute are no reason to roll an update back.
readonly OPTIONAL_STEPS=(recompute tunnel_package tunnel)
# Files an older release left in the app's own folder (it was root's state folder then). Nothing reads them any more
# and nothing may trust them: the app user could have written them. They are only removed, by name, never read.
readonly OLD_STATE_FILES=(release update-available update-check update-result backup-result restore-test-result)
# The update path and the three timers (update check, nightly backup, monthly restore test), and their services. The
# services are oneshots: this step installs them and NEVER restarts one, because it runs inside
# trailden-update.service when ops/update.sh calls it.
readonly MAINTENANCE_SERVICES=(trailden-update.service trailden-update-check.service trailden-backup.service trailden-restore-test.service)
readonly MAINTENANCE_UNITS=(trailden-update.path trailden-update-check.timer trailden-backup.timer trailden-restore-test.timer)
# Set by --non-interactive: nothing may ask a question.
NON_INTERACTIVE=0

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >>"$LOG" 2>/dev/null || true; }

# --- checks: change nothing -------------------------------------------------------------------------

# The probes make a thing in a dataset to see whether the app user can, and remove it again. Each probe has a name of its
# own (a leftover from an earlier run, killed half-way, must not matter), and a trap removes whatever is still there.
PROBES=()
cleanup_probes() {
    local probe
    for probe in "${PROBES[@]}"; do as_app rm -rf --one-file-system -- "$probe" </dev/null >/dev/null 2>&1 || true; done
    PROBES=()
}
# probe_writable DIR: 0 if the app user can make a folder in DIR (and it is gone again).
probe_writable() {
    local probe
    probe=$(as_app mktemp -d "$1/.probe.XXXXXX" </dev/null 2>/dev/null) || return 1
    PROBES+=("$probe")
    as_app rmdir -- "$probe" </dev/null 2>/dev/null
}
# probe_read_only DIR: 0 if the app user can NOT make a file in DIR. If it can, the file is removed again and this returns 1.
probe_read_only() {
    local probe
    probe=$(as_app mktemp "$1/.probe.XXXXXX" </dev/null 2>/dev/null) || return 0
    PROBES+=("$probe")
    as_app rm -f -- "$probe" </dev/null 2>/dev/null || true
    return 1
}

preflight() {
    local bad=0 who owner group mode free_gb
    # EXIT only: bash runs the EXIT trap when a signal ends the script, and a trap for INT or TERM would make the script
    # carry on after one (update.sh ends a hung bootstrap with TERM).
    trap cleanup_probes EXIT

    if [[ $(. /etc/os-release && echo "$ID $VERSION_ID") == "ubuntu 24.04" ]]; then ok "system"
    else failed "system" "not Ubuntu 24.04"; bad=1; fi

    if [[ $(uname -m) == x86_64 ]]; then ok "processor"
    else failed "processor" "not x86_64 (the pinned uv download is for x86_64)"; bad=1; fi

    if [[ -d /run/systemd/system ]]; then ok "systemd"
    else failed "systemd" "not running"; bad=1; fi

    if [[ $(readlink -f "$here/..") == "$CODE_DIR" ]]; then ok "code in $CODE_DIR"
    else failed "code location" "this checkout isn't $CODE_DIR"; bad=1; fi

    if [[ -f $CONF_DIR/deploy_key && -f $CONF_DIR/known_hosts ]]; then ok "GitHub key"
    else failed "GitHub key" "$CONF_DIR/deploy_key or known_hosts missing"; bad=1; fi

    who=$(getent passwd "$APP_UID" | cut -d: -f1 || true)
    if [[ -z $who || $who == "$APP_USER" ]]; then ok "user id $APP_UID"
    else failed "user id $APP_UID" "taken by another user"; bad=1; fi
    who=$(getent group "$APP_UID" | cut -d: -f1 || true)
    if [[ -z $who || $who == "$APP_USER" ]]; then ok "group id $APP_UID"
    else failed "group id $APP_UID" "taken by another group"; bad=1; fi
    if ! getent passwd "$APP_USER" >/dev/null || [[ $(id -u "$APP_USER") == "$APP_UID" ]]; then ok "user name $APP_USER"
    else failed "user name $APP_USER" "exists with another id"; bad=1; fi

    for dir in inbox data; do
        if mountpoint -q "$SRV/$dir"; then ok "$SRV/$dir mounted"
        else failed "$SRV/$dir" "not a mounted NAS dataset"; bad=1; fi
    done

    read -r owner group mode < <(stat -c '%u %g %a' "$SRV/data" 2>/dev/null || echo "- - -")
    if [[ $owner == "$APP_UID" && $group == "$APP_UID" && $mode == 750 ]]; then ok "data owner, group, mode"
    else failed "data owner, group, mode" "$owner $group $mode, expected $APP_UID $APP_UID 750"; bad=1; fi
    if probe_writable "$SRV/data"; then ok "data writable by app"
    else failed "data writable by app" "no"; bad=1; fi

    if as_app ls "$SRV/inbox" >/dev/null 2>&1; then ok "inbox readable by app"
    else failed "inbox readable by app" "no"; bad=1; fi
    if probe_read_only "$SRV/inbox"; then ok "inbox read-only for app"
    else failed "inbox read-only for app" "the app can write there"; bad=1; fi

    free_gb=$(df --output=avail -BG / | tail -1 | tr -dc 0-9)
    if ((free_gb >= 5)); then ok "free disk space"
    else failed "free disk space" "${free_gb} GB, need 5"; bad=1; fi

    return "$bad"
}

# --- setup steps: each one prints one line ------------------------------------------------------------

step_packages() {
    local package
    local -a missing=()
    # apt is only asked when a package is missing: an update must not fail because a mirror is down for a day.
    for package in "${PACKAGES[@]}"; do
        # shellcheck disable=SC2016  # ${Status} is dpkg-query's own field name, not a shell variable
        [[ $(dpkg-query -W -f='${Status}' "$package" 2>/dev/null) == "install ok installed" ]] || missing+=("$package")
    done
    if ((${#missing[@]} == 0)); then ok "packages"; return 0; fi
    log "apt: ${missing[*]}"
    # Once the tunnel step has run, the apt-get update below reads Cloudflare's list too, and it only accepts
    # that list with the right key. So the key (from ops/keys, checked against its pinned sha256) is brought
    # up to date first: a new key in a new release must not be locked out by the old one.
    if [[ -f $KEYRING ]] && ! install_signing_key "$here/keys/cloudflare-main.gpg" "$KEYRING"; then
        failed "packages" "can't refresh Cloudflare's signing key from ops/keys"; return 1
    fi
    # C.UTF-8 makes PostgreSQL's first cluster UTF-8 (a bare container has no locale set).
    if ! { apt-get update -q && LANG=C.UTF-8 DEBIAN_FRONTEND=noninteractive \
        apt-get install -y -q --no-install-recommends "${missing[@]}"; } </dev/null >>"$LOG" 2>&1; then
        failed "packages" "apt-get failed, see $LOG"; return 1
    fi
    ok "packages"
}

step_uv() {
    local tmp
    if [[ $(/usr/local/bin/uv --version 2>/dev/null) == "uv $UV_VERSION"* ]]; then ok "uv $UV_VERSION"; return 0; fi
    tmp=$(mktemp -d) || return 1
    # The host is fixed here, and the file is checked against the pinned checksum before anything runs.
    if ! curl --proto '=https' --proto-redir '=https' --tlsv1.2 -fsSL -o "$tmp/uv.tar.gz" "$UV_URL" </dev/null >>"$LOG" 2>&1; then
        rm -rf "$tmp"; failed "uv" "download failed, see $LOG"; return 1
    fi
    if ! echo "$UV_SHA256  $tmp/uv.tar.gz" | sha256sum --check --status; then
        rm -rf "$tmp"; failed "uv" "checksum doesn't match, nothing installed"; return 1
    fi
    if ! { tar -xzf "$tmp/uv.tar.gz" -C "$tmp" --no-same-owner &&
        install -m 755 "$tmp/uv-x86_64-unknown-linux-gnu/uv" "$tmp/uv-x86_64-unknown-linux-gnu/uvx" /usr/local/bin/; } >>"$LOG" 2>&1; then
        rm -rf "$tmp"; failed "uv" "install failed, see $LOG"; return 1
    fi
    rm -rf "$tmp"
    ok "uv $UV_VERSION"
}

step_user() {
    if ! getent group "$APP_USER" >/dev/null; then
        groupadd --system --gid "$APP_UID" "$APP_USER" >>"$LOG" 2>&1 || { failed "app user" "groupadd failed"; return 1; }
    fi
    if ! getent passwd "$APP_USER" >/dev/null; then
        useradd --system --uid "$APP_UID" --gid "$APP_UID" --home-dir "$APP_HOME" --no-create-home \
            --shell /usr/sbin/nologin "$APP_USER" >>"$LOG" 2>&1 || { failed "app user" "useradd failed"; return 1; }
    fi
    install -d -o "$APP_UID" -g "$APP_UID" -m 700 "$APP_HOME" || { failed "app user" "home folder"; return 1; }
    ok "app user $APP_USER ($APP_UID)"
}

# The folder root writes the status page's files into (root:root, 755: the app user reads it and can never write there),
# and the removal of what older releases left in the app's own folder.
step_state() {
    local name
    if ! ensure_result_dir; then
        failed "state folder" "$RESULT_DIR is missing, is a link, or isn't a folder only root can write"; return 1
    fi
    # "rm -f" without -r: it never follows a link and never enters a folder; a name that is a folder is simply left.
    for name in "${OLD_STATE_FILES[@]}"; do
        [[ $STATE_DIR != "$RESULT_DIR" ]] || break
        rm -f -- "$STATE_DIR/$name" 2>/dev/null || log "could not remove an old state file"
    done
    ok "state folder"
}

step_python() {
    log "uv sync"
    # Our own three packages are always reinstalled: uv keeps an installed local package whose version
    # hasn't changed, so without this a new release with the same version numbers would keep the old code.
    if ! (cd "$CODE_DIR" && UV_PROJECT_ENVIRONMENT="$VENV" UV_CACHE_DIR=/var/cache/training/uv \
        UV_PYTHON_DOWNLOADS=never UV_NO_PROGRESS=1 \
        /usr/local/bin/uv sync --locked --no-dev --no-editable --compile-bytecode \
        --reinstall-package trailden-engine --reinstall-package trailden-connectors \
        --reinstall-package trailden-web) </dev/null >>"$LOG" 2>&1; then
        failed "python packages" "uv sync failed, see $LOG"; return 1
    fi
    if ! as_app env HOME="$APP_HOME" "$VENV/bin/python" -c "import trailden_engine, trailden_connectors, trailden_web" </dev/null >>"$LOG" 2>&1; then
        failed "python packages" "the app user can't load them"; return 1
    fi
    ok "python packages"
}

step_database() {
    systemctl enable --now postgresql </dev/null >>"$LOG" 2>&1 || { failed "database" "postgresql didn't start"; return 1; }
    for _ in $(seq 30); do
        pg_isready -q && break
        sleep 1
    done
    pg_isready -q || { failed "database" "postgresql isn't answering"; return 1; }
    if [[ $(runuser -u postgres -- psql -XqtAc "SELECT 1 FROM pg_roles WHERE rolname = '$APP_USER'" </dev/null 2>>"$LOG") != 1 ]]; then
        runuser -u postgres -- psql -Xqc "CREATE ROLE $APP_USER LOGIN" </dev/null >>"$LOG" 2>&1 || { failed "database" "can't create the role"; return 1; }
    fi
    # PostgreSQL's own log must not hold the app's values (where Ákos trains, say). A write that fails (a unique or a
    # check violation) is logged with its statement, values inline (Django binds them on the client), and a DETAIL line
    # ("Failing row contains (...)", "Key (...)=(...) already exists"). For the app's role: no statement and no detail
    # in what is logged; the error line itself stays. Set on the role, not the database: restore.sh makes the database
    # again, and the role is also the one that loads a dump and fills the restore test's copy. Set on every run (a role
    # an older release made has neither); it applies to sessions that start afterwards. Only a superuser can change
    # either setting, so the app can't put them back.
    if ! runuser -u postgres -- psql -Xq -v ON_ERROR_STOP=1 \
        -c "ALTER ROLE $APP_USER SET log_min_error_statement = panic" \
        -c "ALTER ROLE $APP_USER SET log_error_verbosity = terse" </dev/null >>"$LOG" 2>&1; then
        failed "database" "can't set what PostgreSQL logs for the app's role"; return 1
    fi
    if [[ $(runuser -u postgres -- psql -XqtAc "SELECT 1 FROM pg_database WHERE datname = '$APP_USER'" </dev/null 2>>"$LOG") != 1 ]]; then
        runuser -u postgres -- createdb -E UTF8 --locale=C.UTF-8 -T template0 -O "$APP_USER" "$APP_USER" </dev/null >>"$LOG" 2>&1 ||
            { failed "database" "can't create the database"; return 1; }
    fi
    if [[ $(as_app env HOME="$APP_HOME" psql -XqtAc "SELECT 1" -d "$APP_USER" </dev/null 2>>"$LOG") != 1 ]]; then
        failed "database" "the app user can't connect"; return 1
    fi
    ok "database"
}

step_updates() {
    git -C "$CODE_DIR" config core.sshCommand \
        "ssh -i $CONF_DIR/deploy_key -o IdentitiesOnly=yes -o BatchMode=yes -o UserKnownHostsFile=$CONF_DIR/known_hosts -o StrictHostKeyChecking=yes" ||
        { failed "updates" "git config failed"; return 1; }
    ok "updates use the read-only key"
}

# The next steps are the web app. A step that can only run on the NAS (it needs root, systemd and the
# database) says so in ops/README.md.

step_secret_key() {
    local status=0
    ensure_secret_key || status=$?
    case $status in
        0) ok "secret key" ;;
        10) log "secret key made"; ok "secret key (new)" ;;
        1) failed "secret key" "TRAILDEN_SECRET_KEY in $SECRETS is shorter than 32 characters. Remove that line and run again."; return 1 ;;
        *) failed "secret key" "could not make or store one"; return 1 ;;
    esac
}

# What Withings sends, and what he types in on the page "Health", is stored encrypted with this one (web/README.md). Before "migrate", which encrypts what an older
# release stored. A services step that follows must start the app again, so that it knows a key made now, also when this
# run stops before it gets there: hence the forgotten "deployed" mark.
step_encryption_key() {
    local status=0
    ensure_secret_key TRAILDEN_ENCRYPTION_KEY || status=$?
    case $status in
        0) ok "encryption key" ;;
        10) rm -f "$DEPLOYED" || true; log "encryption key made"; ok "encryption key (new)" ;;
        1) failed "encryption key" "TRAILDEN_ENCRYPTION_KEY in $SECRETS is shorter than 32 characters. Put your copy of it back (ops/README.md, \"Lost or changed key\"), or remove that line if you have none, and run again."; return 1 ;;
        *) failed "encryption key" "could not make or store one"; return 1 ;;
    esac
}

step_app_config() {
    local status=0
    ensure_app_env || status=$?
    case $status in
        0) ok "app config" ;;
        10) log "app.env created"; ok "app config (new)" ;;
        *) failed "app config" "can't write $APP_ENV"; return 1 ;;
    esac
}

step_release() {
    local tag
    tag=$(release_tag "$CODE_DIR")
    write_result_file "$RELEASE_FILE" "$tag" || { failed "release" "can't write $RELEASE_FILE"; return 1; }
    ok "release $tag"
}

step_migrate() {
    log "migrate"
    if ! "$here/manage.sh" migrate --noinput </dev/null >>"$LOG" 2>&1; then
        failed "migrate" "didn't finish, see the end of $LOG"; return 1
    fi
    ok "migrate"
}

# recompute (optional): workouts whose numbers an older engine worked out are worked out again. A release with a new
# ENGINE_VERSION needs that; any other release finds nothing to do. The command only saves one job per athlete for
# the worker (--defer) and comes back at once: the worker does the work in the background, and the app answers
# meanwhile. It runs after "health", so the database is migrated and the worker runs. Optional: if the job can't be
# saved, the app still runs on the numbers it has, and the update is not rolled back; the step's line says what to
# run by hand. It has its own time limit (RECOMPUTE_TIMEOUT), far inside the bootstrap's: a hang (say, the database
# waits on a lock) must end as this failed optional step, not run into the bootstrap's limit, which update.sh treats
# as a cut-off setup and rolls back. The limit ends the systemd-run client; the command's own unit may still finish
# and save its jobs a moment later, which does no harm (a recompute does nothing twice).
step_recompute() {
    log "recompute --defer"
    if ! timeout --kill-after=10 "$RECOMPUTE_TIMEOUT" "$here/manage.sh" recompute --defer </dev/null >>"$LOG" 2>&1; then
        failed "recompute" "couldn't queue it, see the end of $LOG. Later, by hand: ops/manage.sh recompute --defer"
        return 1
    fi
    ok "recompute (queued for the worker)"
}

# The services restart when a unit file or the code (the git commit) changed, or when one isn't running.
# Changing app.env or secrets.env by hand does not restart them: run
#   systemctl restart trailden-web trailden-worker
step_services() {
    local unit rev recorded="" restart=0
    rev=$(git -C "$CODE_DIR" rev-parse HEAD 2>/dev/null || echo unknown)
    [[ -f $DEPLOYED ]] && recorded=$(<"$DEPLOYED")
    for unit in "${UNITS[@]}"; do
        install_if_changed "$here/systemd/$unit" "$UNIT_DIR/$unit" 644 || { failed "services" "can't install $unit"; return 1; }
        if ((CHANGED)); then restart=1; log "installed $unit"; fi
    done
    if ((restart)); then
        systemctl daemon-reload </dev/null >>"$LOG" 2>&1 || { failed "services" "daemon-reload failed, see $LOG"; return 1; }
    fi
    systemctl enable "${UNITS[@]}" </dev/null >>"$LOG" 2>&1 || { failed "services" "can't enable them, see $LOG"; return 1; }
    [[ $recorded == "$rev" ]] || restart=1
    for unit in "${UNITS[@]}"; do
        systemctl is-active --quiet "$unit" || restart=1
    done
    if ((restart)); then
        log "restarting ${UNITS[*]}"
        systemctl restart "${UNITS[@]}" </dev/null >>"$LOG" 2>&1 || { failed "services" "restart failed, see $LOG"; unit_codes "${UNITS[@]}"; return 1; }
        printf '%s\n' "$rev" >"$DEPLOYED" || { failed "services" "can't write $DEPLOYED"; return 1; }
        ok "services (restarted)"
    else
        ok "services"
    fi
}

# The update path and the timers. Only the .path and .timer units are ever (re)started, and only when their file
# changed or they aren't running: the oneshot services are started by them, never by this step.
step_timers() {
    local unit changed=0
    local -a changed_units=()
    # The dumps go to the NAS dataset. Made as the app user: the one user known to reach it (see "preflight").
    as_app install -d -m 750 -- "$BACKUP_DIR" </dev/null >>"$LOG" 2>&1 ||
        { failed "timers" "can't make $BACKUP_DIR as the app user"; return 1; }
    for unit in "${MAINTENANCE_SERVICES[@]}" "${MAINTENANCE_UNITS[@]}"; do
        install_if_changed "$here/systemd/$unit" "$UNIT_DIR/$unit" 644 || { failed "timers" "can't install $unit"; return 1; }
        if ((CHANGED)); then
            changed=1
            log "installed $unit"
            case $unit in *.path | *.timer) changed_units+=("$unit") ;; esac
        fi
    done
    if ((changed)); then
        systemctl daemon-reload </dev/null >>"$LOG" 2>&1 || { failed "timers" "daemon-reload failed, see $LOG"; return 1; }
    fi
    systemctl enable "${MAINTENANCE_UNITS[@]}" </dev/null >>"$LOG" 2>&1 || { failed "timers" "can't enable them, see $LOG"; return 1; }
    for unit in "${MAINTENANCE_UNITS[@]}"; do
        if [[ " ${changed_units[*]} " == *" $unit "* ]] || ! systemctl is-active --quiet "$unit"; then
            log "starting $unit"
            systemctl restart "$unit" </dev/null >>"$LOG" 2>&1 || { failed "timers" "can't start $unit, see $LOG"; unit_codes "$unit"; return 1; }
        fi
    done
    ok "timers"
}

step_health() {
    local unit
    if ! wait_for_web_health "$HEALTH_WAIT"; then
        failed "health" "no \"ok\" from 127.0.0.1:$WEB_PORT/healthz in $HEALTH_WAIT s. Codes:"
        unit_codes "${UNITS[@]}"
        return 1
    fi
    for unit in "${UNITS[@]}"; do
        if ! systemctl is-active --quiet "$unit"; then
            failed "health" "$unit is not running. Codes:"
            unit_codes "${UNITS[@]}"
            return 1
        fi
    done
    ok "health"
}

# The Cloudflare tunnel: first the program (this step), then the service that runs it (the next). Neither is in
# UNITS: without a token there is no tunnel yet, and the web app and the worker must not wait for it.

# Installs cloudflared from Cloudflare's own apt repository, which is checked with the key shipped in
# ops/keys (pinned by sha256 in lib.sh). apt is asked only when the program is missing, or when it says a version
# older than CLOUDFLARED_MIN_VERSION ("apt-get install" of a package that is there upgrades it to the newest).
# A program that is there and whose version line can't be read is left as it is, with a warning in the log and in
# the step's line: if Cloudflare ever changes what --version prints, that must not upgrade cloudflared on every
# bootstrap, and so on every update. Nothing else in this script ever upgrades it.
step_tunnel_package() {
    local codename found="" have="" words status=0 ask_apt=0 key="$here/keys/cloudflare-main.gpg"
    codename=$(os_codename "$OS_RELEASE")
    if [[ $codename != noble ]]; then
        failed "tunnel package" "this isn't Ubuntu 24.04 (noble): Cloudflare's package line here is the one for noble"
        return 1
    fi
    install_signing_key "$key" "$KEYRING" || status=$?
    case $status in
        0) ((CHANGED)) && log "installed Cloudflare's signing key" ;;
        2) failed "tunnel package" "ops/keys/cloudflare-main.gpg is not the pinned key (sha256), nothing installed"; return 1 ;;
        *) failed "tunnel package" "can't install the signing key"; return 1 ;;
    esac
    write_text_if_changed "$APT_LIST" 644 "$(apt_source_line)" || { failed "tunnel package" "can't write $APT_LIST"; return 1; }
    ((CHANGED)) && log "wrote $APT_LIST"

    found=$(cloudflared_path)
    if [[ $found != "$CLOUDFLARED_BIN" ]]; then
        ask_apt=1  # missing (or somewhere else on the path)
    else
        have=$(cloudflared_version "$CLOUDFLARED_BIN" || true)
        if [[ -n $have ]] && ! version_at_least "$have" "$CLOUDFLARED_MIN_VERSION"; then ask_apt=1; fi  # too old
    fi
    if ((ask_apt)); then
        log "apt: cloudflared"
        if ! { apt-get update -q && LANG=C.UTF-8 DEBIAN_FRONTEND=noninteractive \
            apt-get install -y -q --no-install-recommends cloudflared; } </dev/null >>"$LOG" 2>&1; then
            failed "tunnel package" "apt-get failed, see $LOG"; return 1
        fi
        found=$(cloudflared_path)
        have=""
        [[ $found == "$CLOUDFLARED_BIN" ]] && have=$(cloudflared_version "$CLOUDFLARED_BIN" || true)
    fi
    if [[ $found != "$CLOUDFLARED_BIN" ]]; then
        failed "tunnel package" "cloudflared is ${found:-nowhere on the path}, the unit file runs $CLOUDFLARED_BIN"; return 1
    fi
    if [[ -z $have ]]; then
        # The program is there, and nobody can say which version it is: it is not judged and not touched. (If
        # it really is too old for --token-file, the next step says so: the tunnel does not stay up.)
        # The program's own first line, cut down to letters, digits and a few signs, so it can be pasted.
        words=$("$CLOUDFLARED_BIN" --version </dev/null 2>&1 | head -n 1 | tr -cd 'A-Za-z0-9 ._:()+-' | cut -c1-80 || true)
        log "warning: tunnel package: can't find N.N.N in what 'cloudflared --version' says (\"$words\"); cloudflared is left as it is"
        ok "tunnel package (cloudflared is there, and left as it is: no N.N.N in what 'cloudflared --version' says: \"$words\")"
        return 0
    fi
    if ! version_at_least "$have" "$CLOUDFLARED_MIN_VERSION"; then
        failed "tunnel package" "cloudflared $have is older than $CLOUDFLARED_MIN_VERSION, which --token-file needs"; return 1
    fi
    ok "tunnel package (cloudflared $have)"
}

# The tunnel's own user and group (TUNNEL_USER): made when missing, like the hand-made one on the NAS (a system
# user, no home, no login shell). One that is there is used as it is, whatever its home and shell. Prints the step's
# line itself when it fails.
ensure_tunnel_user() {
    if ! getent group "$TUNNEL_USER" >/dev/null; then
        groupadd --system "$TUNNEL_USER" </dev/null >>"$LOG" 2>&1 ||
            { failed "tunnel" "can't make the group $TUNNEL_USER (groupadd), see $LOG"; return 1; }
        log "made the group $TUNNEL_USER"
    fi
    if ! getent passwd "$TUNNEL_USER" >/dev/null; then
        useradd --system --gid "$TUNNEL_USER" --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin \
            "$TUNNEL_USER" </dev/null >>"$LOG" 2>&1 ||
            { failed "tunnel" "can't make the user $TUNNEL_USER (useradd), see $LOG"; return 1; }
        log "made the user $TUNNEL_USER"
    fi
}

# ensure_tunnel_dir GID: the copy's folder is there, root's own, group GID (the tunnel's), mode 750. Like the status
# page's folder it is looked at first: a link, something that isn't a folder, or a folder that isn't root's own or that
# anybody else could write (it may hold what they put there) is refused as it is, never followed or put right. Only a
# folder that is root's own gets its group and mode put right. Prints the step's line itself when it fails.
ensure_tunnel_dir() {
    local gid=$1 group mode
    local refused="$TUNNEL_DIR is a link, isn't a folder, or isn't root's own (only root may write it). It is left as it is: look at it, then remove it and run ops/bootstrap.sh again."
    if [[ -L $TUNNEL_DIR ]]; then failed "tunnel" "$refused"; return 1; fi
    if [[ ! -e $TUNNEL_DIR ]]; then
        make_if_missing "$TUNNEL_DIR" 750 || { failed "tunnel" "can't make $TUNNEL_DIR"; return 1; }
        log "made $TUNNEL_DIR"
    fi
    if ! own_folder "$TUNNEL_DIR"; then failed "tunnel" "$refused"; return 1; fi
    read -r group mode < <(stat -c '%g %a' -- "$TUNNEL_DIR" 2>/dev/null) || { failed "tunnel" "can't read $TUNNEL_DIR"; return 1; }
    if [[ $group != "$gid" ]]; then
        chown -- "root:$TUNNEL_USER" "$TUNNEL_DIR" || { failed "tunnel" "can't give $TUNNEL_DIR the group $TUNNEL_USER"; return 1; }
        log "gave $TUNNEL_DIR the group $TUNNEL_USER"
    fi
    if [[ $mode != 750 ]]; then
        chmod 750 "$TUNNEL_DIR" || { failed "tunnel" "can't set the mode of $TUNNEL_DIR"; return 1; }
        log "set the mode of $TUNNEL_DIR to 750"
    fi
}

# write_tunnel_copy GID: the copy holds exactly the bytes of the token file, is root's own, group GID, mode 640, and
# is a plain file. If it isn't all that (missing, changed, a link, another owner, group or mode), it is written
# again: to a temporary name in the same folder, given its owner, group and mode, then renamed into place, so the
# tunnel never reads half a copy. The bytes go from file to file (cat), never through a command line or a variable.
# Sets CHANGED (1: written). Returns 1 if it can't be written.
write_tunnel_copy() {
    local gid=$1 temporary
    CHANGED=0
    if [[ -f $TUNNEL_COPY && ! -L $TUNNEL_COPY ]] && cmp -s -- "$TUNNEL_TOKEN_FILE" "$TUNNEL_COPY" &&
        [[ $(stat -c '%u %g %a' -- "$TUNNEL_COPY" 2>/dev/null) == "$EUID $gid 640" ]]; then
        return 0
    fi
    temporary=$(mktemp "$TUNNEL_DIR/.token.XXXXXX") || return 1
    # The group first, then the mode: the copy is never readable by the group root's files have.
    if cat -- "$TUNNEL_TOKEN_FILE" >"$temporary" && chown -- "root:$TUNNEL_USER" "$temporary" &&
        chmod 640 "$temporary" && mv -f -T -- "$temporary" "$TUNNEL_COPY"; then
        CHANGED=1
        return 0
    fi
    rm -f -- "$temporary"
    return 1
}

# The tunnel service. Started when the token is there; a changed token, copy or unit file means a restart. "Running"
# here means the process is up and steady for a few seconds: whether Cloudflare accepted the token is for the
# Cloudflare dashboard (Networking > Tunnels) and the page itself to say.
step_tunnel() {
    local hash recorded="" restart=0 before after settled=1 gid=""
    if [[ ! -f $TUNNEL_TOKEN_FILE ]]; then
        printf 'tunnel: waiting for the token (ops/set-secret.sh tunnel)\n'
        return 0
    fi
    [[ $(stat -c %a "$TUNNEL_TOKEN_FILE") == 600 ]] || chmod 600 "$TUNNEL_TOKEN_FILE" || { failed "tunnel" "can't set the mode of $TUNNEL_TOKEN_FILE"; return 1; }
    if ! valid_secret "$(<"$TUNNEL_TOKEN_FILE")"; then
        failed "tunnel" "$TUNNEL_TOKEN_FILE has unexpected characters or length. Run ops/set-secret.sh tunnel again."; return 1
    fi
    # The service reads its own copy of the token, as its own user (see the unit file for why).
    ensure_tunnel_user || return 1
    gid=$(getent group "$TUNNEL_USER" | cut -d: -f3) || gid=""
    [[ $gid =~ ^[0-9]+$ ]] || { failed "tunnel" "can't find the group $TUNNEL_USER"; return 1; }
    ensure_tunnel_dir "$gid" || return 1
    write_tunnel_copy "$gid" || { failed "tunnel" "can't write the token's copy $TUNNEL_COPY"; return 1; }
    if ((CHANGED)); then
        restart=1
        log "wrote the token's copy $TUNNEL_COPY"
    fi
    install_if_changed "$here/systemd/$TUNNEL_UNIT" "$UNIT_DIR/$TUNNEL_UNIT" 644 || { failed "tunnel" "can't install $TUNNEL_UNIT"; return 1; }
    if ((CHANGED)); then
        restart=1
        log "installed $TUNNEL_UNIT"
        systemctl daemon-reload </dev/null >>"$LOG" 2>&1 || { failed "tunnel" "daemon-reload failed, see $LOG"; return 1; }
    fi
    systemctl enable "$TUNNEL_UNIT" </dev/null >>"$LOG" 2>&1 || { failed "tunnel" "can't enable it, see $LOG"; return 1; }
    hash=$(file_sha256 "$TUNNEL_TOKEN_FILE") || { failed "tunnel" "can't read $TUNNEL_TOKEN_FILE"; return 1; }
    [[ -f $TUNNEL_MARKER ]] && recorded=$(<"$TUNNEL_MARKER")
    [[ $recorded == "$hash" ]] || restart=1
    systemctl is-active --quiet "$TUNNEL_UNIT" || restart=1
    if ((!restart)); then ok "tunnel (running)"; return 0; fi

    log "restarting $TUNNEL_UNIT"
    systemctl restart "$TUNNEL_UNIT" </dev/null >>"$LOG" 2>&1 || { failed "tunnel" "restart failed, see $LOG"; unit_codes "$TUNNEL_UNIT"; return 1; }
    before=$(unit_main_pid "$TUNNEL_UNIT")
    sleep "$TUNNEL_SETTLE"
    after=$(unit_main_pid "$TUNNEL_UNIT")
    # A unit that keeps failing is "active" for a moment before each restart: it counts only if it is
    # active now AND the same process is still there (and there is one).
    systemctl is-active --quiet "$TUNNEL_UNIT" || settled=0
    [[ $before == "$after" && $after =~ ^[1-9][0-9]*$ ]] || settled=0
    if ((!settled)); then
        failed "tunnel" "doesn't stay up. Most likely the token is wrong or cut short: run ops/set-secret.sh tunnel again. Codes:"
        unit_codes "$TUNNEL_UNIT"
        return 1
    fi
    write_text_if_changed "$TUNNEL_MARKER" 600 "$hash" || { failed "tunnel" "can't write $TUNNEL_MARKER"; return 1; }
    ok "tunnel (running, started)"
}

step_secrets() {
    local status=0
    install -d -m 700 "$CONF_DIR" || { failed "secrets" "can't create $CONF_DIR"; return 1; }
    if has_secret GARMIN_API_KEY; then ok "Garmin key"; return 0; fi
    if ((NON_INTERACTIVE)); then
        echo "Garmin key: not set. Later: ops/set-secret.sh garmin"
        return 0
    fi
    # The lock is given back first: the setup is done, and this prompt may stay open for as long as the terminal
    # does. Nothing from here on touches apt, uv, the units or the database. (A lock that update.sh handed down
    # is not given back; but then nothing is asked either.)
    release_lock bootstrap
    echo "Last step: the Garmin key. Paste it now; nothing is shown while you type."
    "$here/set-secret.sh" garmin || status=$?
    [[ $status == 0 || $status == 3 ]] # 3 = skipped on purpose
}

# run_setup_steps: the steps in order. A core step that fails stops the run (returns 1). An optional step (OPTIONAL_STEPS)
# that fails is reported and the run goes on; if only optional steps failed it returns 3, and their names go into the
# file named in TRAINING_BOOTSTRAP_WARNING_FILE if update.sh asked for one.
run_setup_steps() {
    local step
    local -a warned=()
    for step in packages uv user state python database updates secret_key encryption_key app_config release migrate services timers health recompute tunnel_package tunnel secrets; do
        if "step_$step"; then continue; fi
        case " ${OPTIONAL_STEPS[*]} " in
            *" $step "*)
                warned+=("$step")
                echo "bootstrap: optional step '$step' failed. The app doesn't need it: going on."
                ;;
            *)
                echo "bootstrap: stopped at '$step'. Paste these lines to Claude (and, if asked, the end of $LOG)."
                return 1
                ;;
        esac
    done
    if ((${#warned[@]})); then
        if [[ -n ${TRAINING_BOOTSTRAP_WARNING_FILE:-} ]]; then
            printf '%s\n' "${warned[@]}" >"$TRAINING_BOOTSTRAP_WARNING_FILE" 2>/dev/null || true
        fi
        WARNED_STEPS=${warned[*]}
        return 3
    fi
    return 0
}

WARNED_STEPS=""

main() {
    local arg status=0
    local -a rest=()
    for arg in "$@"; do
        case $arg in
            --non-interactive) NON_INTERACTIVE=1 ;;
            --preflight) rest+=("$arg") ;;
            *) echo "Usage: ops/bootstrap.sh [--preflight] [--non-interactive]"; exit 2 ;;
        esac
    done
    set -- "${rest[@]}"  # what is left is --preflight, or nothing
    require_root
    echo "Checks (these change nothing):"
    if ! preflight; then
        echo "bootstrap: stopped before changing anything. Paste these lines to Claude."
        exit 1
    fi
    [[ ${1:-} == --preflight ]] && exit 0

    # One bootstrap at a time: a hand run and the one an update starts would trip over each other (apt, uv, the units).
    # An update holds this lock from before it changes anything until it is done, and hands it to the bootstraps
    # it starts: they get it at once.
    take_lock bootstrap "$LOCK_WAIT" || { lock_failure $? "bootstrap: another bootstrap, or an update,"; exit $?; }

    { touch "$LOG" && chmod 600 "$LOG"; } 2>/dev/null || true
    log "bootstrap start, version $(git -C "$CODE_DIR" describe --tags --always 2>/dev/null || echo unknown)"
    echo "Setup:"
    run_setup_steps || status=$?
    if ((status == 1 || status > 3)); then exit 1; fi
    log "bootstrap done"
    if ((status == 3)); then
        echo "bootstrap: done, but the optional step(s) $WARNED_STEPS failed (see above). The app and the worker run. Exit code 3."
    else
        echo "bootstrap: done, version $(git -C "$CODE_DIR" describe --tags --always 2>/dev/null || echo unknown)"
    fi
    echo "Next: $CODE_DIR/ops/manage.sh status-report (the report to paste), then $CODE_DIR/ops/garmin-check.sh"
    echo "      $CODE_DIR/ops/backup.sh (the first backup) and $CODE_DIR/ops/restore-test.sh, if the status report asks for them"
    exit "$status"
}

# Run it, unless a test has sourced this file to try single steps.
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
