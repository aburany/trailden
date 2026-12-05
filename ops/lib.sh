# shellcheck shell=bash
# shellcheck disable=SC2034  # the paths are used by the scripts that source this file
# Shared by the ops scripts. Paths and ids of the NAS container, and small helpers.
# Nothing here prints a secret or a value from your data: every line the scripts print is safe to paste.

readonly APP_UID=568            # "apps" on TrueNAS: the one id that is the same on the NAS and in the container
readonly APP_USER=training
readonly APP_HOME=/var/lib/training
readonly OPT_DIR=/opt/training
# This git checkout, owned by root: the app can't change its own code. Tests point TRAINING_CODE_DIR at a
# throwaway clone (update.sh checks tags out in it); on the NAS it is always /opt/training/app.
readonly CODE_DIR=${TRAINING_CODE_DIR:-$OPT_DIR/app}
readonly VENV=${TRAINING_VENV:-$OPT_DIR/venv}  # tests point this at the dev checkout's virtualenv
readonly SRV=/srv/training      # the two NAS datasets: inbox (read-only for the app) and data
# Where your export ZIPs are dropped, and where inventory.sh unpacks them. Tests point these at temporary folders.
readonly INBOX_DIR=${TRAINING_INBOX_DIR:-$SRV/inbox}
readonly UNPACKED_DIR=${TRAINING_UNPACKED_DIR:-$SRV/data/unpacked}
# Tests point this at a temporary folder; on the NAS it is always /etc/training.
readonly CONF_DIR=${TRAINING_CONF_DIR:-/etc/training}
readonly SECRETS=$CONF_DIR/secrets.env
readonly APP_ENV=$CONF_DIR/app.env        # settings that are not secret: host names, the Cloudflare Access values
# One line, the release tag; the status page shows it. Tests point this at a temporary file.
readonly RELEASE_FILE=${TRAINING_RELEASE_FILE:-$APP_HOME/release}
readonly UNIT_DIR=${TRAINING_UNIT_DIR:-/etc/systemd/system}
# Small files the scripts write for the status page (root writes them, the app user only reads them), and the one
# the app user writes to ask for a check or an update. All in the app's home. Tests point TRAINING_STATE_DIR
# at a temporary folder.
readonly STATE_DIR=${TRAINING_STATE_DIR:-$APP_HOME}
readonly UPDATE_REQUEST_FILE=$STATE_DIR/update-request    # written by the web app: "check" or "update vN.N.N"
readonly UPDATE_AVAILABLE_FILE=$STATE_DIR/update-available  # one line: the newest release tag the last check found
readonly UPDATE_CHECK_FILE=$STATE_DIR/update-check        # when the last check ran, and how it went
readonly UPDATE_RESULT_FILE=$STATE_DIR/update-result      # the last update: from, to, outcome, step
readonly BACKUP_RESULT_FILE=$STATE_DIR/backup-result
readonly RESTORE_TEST_FILE=$STATE_DIR/restore-test-result
# The dumps live on the NAS dataset, so they survive the loss of the container.
readonly BACKUP_DIR=${TRAINING_BACKUP_DIR:-$SRV/data/backups}
# flock files: one per kind of job. Tests point TRAINING_LOCK_DIR at a temporary folder.
readonly LOCK_DIR=${TRAINING_LOCK_DIR:-/run/lock}
# How long a backup, restore or update waits for another one that is running before it gives up. Tests make it short.
readonly LOCK_WAIT=${TRAINING_LOCK_WAIT:-900}
# Tool output of backup.sh, restore.sh and restore-test.sh (root only, like the bootstrap log).
readonly BACKUP_LOG=${TRAINING_BACKUP_LOG:-/var/log/training-backup.log}
readonly WEB_PORT=8000                    # gunicorn listens on 127.0.0.1 only; the tunnel hands requests to it
readonly DEFAULT_ALLOWED_HOSTS='trailden.wolfsden.zone,127.0.0.1,localhost'
# How long the web app gets to answer /healthz after a (re)start. Tests make it short.
readonly HEALTH_WAIT=${TRAINING_HEALTH_WAIT:-30}

# --- the Cloudflare tunnel ------------------------------------------------------------------------------
readonly TUNNEL_UNIT=trailden-tunnel.service
# The tunnel token has a file of its own, so the web app (which reads secrets.env) never sees it.
readonly TUNNEL_TOKEN_FILE=$CONF_DIR/tunnel-token
# The sha256 of the token file the tunnel was last started with (never printed; root only).
readonly TUNNEL_MARKER=$CONF_DIR/tunnel-token.sha256
# The path the package puts the program at, and the path the unit file runs. Bootstrap refuses any other (a
# link that leads here is fine). Tests point this at a path that does not exist, so the real program is never run.
readonly CLOUDFLARED_BIN=${TRAINING_CLOUDFLARED_BIN:-/usr/bin/cloudflared}
# --token-file needs 2025.4.0 or later (Cloudflare's tunnel run-parameters page).
readonly CLOUDFLARED_MIN_VERSION=2025.4.0
# sha256 of ops/keys/cloudflare-main.gpg, the key of https://pkg.cloudflare.com/cloudflared. Cloudflare
# publishes no fingerprint, so the file is pinned here and shipped in the repo: the NAS never downloads it.
readonly CLOUDFLARE_KEY_SHA256=1bd95f4082b320d541bee351560fc2765aa9f9cd8efa4c9e32135e63f252721d
readonly CLOUDFLARE_APT_URL=https://pkg.cloudflare.com/cloudflared
# Tests point these three at temporary files; on the NAS they are always the paths below.
readonly KEYRING=${TRAINING_KEYRING:-/usr/share/keyrings/cloudflare-main.gpg}
readonly APT_LIST=${TRAINING_APT_LIST:-/etc/apt/sources.list.d/cloudflared.list}
readonly OS_RELEASE=${TRAINING_OS_RELEASE:-/etc/os-release}

ok() { printf '%-30s ok\n' "$1:"; }
failed() { printf '%-30s FAILED: %s\n' "$1:" "$2"; }

require_root() {
    if [[ $EUID -ne 0 ]]; then
        echo "Run this as root inside the container (ssh truenas, then: sudo incus exec training -- bash)."
        exit 2
    fi
}

# Run a command as the app user, with no extra groups. The environment is not cleaned here: never
# use this for a command that needs secrets (ops/garmin-check.sh shows the way for those).
as_app() { setpriv --reuid="$APP_UID" --regid="$APP_UID" --clear-groups -- "$@"; }

# A secret must be one line of printable ASCII without spaces, and without the characters that
# systemd or a shell could read as something else. Then it can be stored in single quotes as is.
valid_secret() {
    local LC_ALL=C value=$1
    ((${#value} >= 8 && ${#value} <= 4096)) || return 1
    [[ $value =~ ^[!-~]+$ ]] || return 1
    [[ $value != *[\'\"\\\$\`]* ]] || return 1
}

has_secret() { [[ -f $SECRETS ]] && grep -q "^$1=" "$SECRETS"; }

# Store NAME='value' in the secrets file (root only), replacing an older value of the same name.
# printf is a shell builtin, so the value never appears in a process list.
write_secret() {
    local name=$1 value=$2 temporary
    install -d -m 700 "$CONF_DIR" || return 1
    temporary=$(mktemp "$CONF_DIR/.secrets.XXXXXX") || return 1
    if [[ -f $SECRETS ]]; then
        grep -v "^$name=" "$SECRETS" >"$temporary" || true
    fi
    printf "%s='%s'\n" "$name" "$value" >>"$temporary" &&
        chmod 600 "$temporary" &&
        mv -f "$temporary" "$SECRETS"
}

# --- helpers for the setup steps (tested in ops/tests/test_ops.py) ---------------------------------------

# The length of a stored secret and nothing else, so a check can say "too short" without showing it.
secret_length() {
    local line
    line=$(grep -m1 "^$1=" "$SECRETS" 2>/dev/null) || return 1
    line=${line#*=}
    line=${line#\'}
    line=${line%\'}
    echo "${#line}"
}

# A new random secret: 64 characters from a-z A-Z 0-9 - _ (secrets.token_urlsafe(48), made by Python's
# secrets module). It goes to stdout. Capture it in a shell variable: never put it on a command line.
make_secret_key() { python3 -c 'import secrets; print(secrets.token_urlsafe(48))'; }

# Make sure TRAILDEN_SECRET_KEY is in the secrets file. Prints nothing. Returns:
#   0 it was there and is long enough (nothing changed)    10 it was missing and is made now
#   1 it is there but shorter than 32 characters (left alone: the app would refuse it)
#   2 it could not be made or stored
ensure_secret_key() {
    local length value
    if has_secret TRAILDEN_SECRET_KEY; then
        length=$(secret_length TRAILDEN_SECRET_KEY) || return 1
        ((length >= 32)) || return 1
        return 0
    fi
    value=$(make_secret_key) || return 2
    if ! valid_secret "$value" || ((${#value} < 32)); then
        unset value
        return 2
    fi
    write_secret TRAILDEN_SECRET_KEY "$value" || {
        unset value
        return 2
    }
    unset value
    return 10
}

# Create app.env (root only, mode 600) with the default host names if the file is missing. An existing file
# is never rewritten: its values are yours (step 2 adds the Cloudflare Access values). Returns 0 = was there
# (mode fixed if needed), 10 = created, 1 = failed.
ensure_app_env() {
    local temporary
    if [[ -f $APP_ENV ]]; then
        [[ $(stat -c %a "$APP_ENV") == 600 ]] || chmod 600 "$APP_ENV" || return 1
        return 0
    fi
    install -d -m 700 "$CONF_DIR" || return 1
    temporary=$(mktemp "$CONF_DIR/.app.env.XXXXXX") || return 1
    if printf "TRAILDEN_ALLOWED_HOSTS='%s'\n" "$DEFAULT_ALLOWED_HOSTS" >"$temporary" &&
        chmod 600 "$temporary" && mv -f "$temporary" "$APP_ENV"; then
        return 10
    fi
    rm -f "$temporary"
    return 1
}

# The release tag of a checkout: the highest tag exactly on HEAD that has the shape vN.N.N, or "unknown" when HEAD has
# none. (Other tags on the same commit don't matter, and "git describe" might pick one of them.)
release_tag() {
    local tag best=""
    while IFS= read -r tag; do
        [[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || continue
        if [[ -z $best ]] || tag_is_newer "$tag" "$best"; then best=$tag; fi
    done < <(git -C "$1" tag --points-at HEAD 2>/dev/null || true)
    echo "${best:-unknown}"
}

# Both of these set CHANGED to 1 when they wrote something, else 0 (call them directly, not in $( ) ).
# write_text_if_changed FILE MODE TEXT: the file holds TEXT and a line end, with that mode.
write_text_if_changed() {
    local file=$1 mode=$2 text=$3 temporary
    CHANGED=0
    if [[ -f $file && $(<"$file") == "$text" && $(stat -c %a "$file") == "$mode" ]]; then return 0; fi
    temporary=$(mktemp "$file.XXXXXX") || return 1
    if printf '%s\n' "$text" >"$temporary" && chmod "$mode" "$temporary" && mv -f "$temporary" "$file"; then
        CHANGED=1
        return 0
    fi
    rm -f "$temporary"
    return 1
}

# install_if_changed SOURCE TARGET MODE: copy a file unless the target already has the same content and mode.
install_if_changed() {
    local source=$1 target=$2 mode=$3
    CHANGED=0
    if [[ -f $target ]] && cmp -s "$source" "$target" && [[ $(stat -c %a "$target") == "$mode" ]]; then return 0; fi
    install -m "$mode" "$source" "$target" || return 1
    CHANGED=1
}

# Fixed words and numbers only (no journal text): enough to tell a sandbox failure from an app refusal.
unit_codes() {
    local unit
    for unit in "$@"; do
        printf '  %s: %s\n' "$unit" "$(systemctl show -p ActiveState -p SubState -p Result -p ExecMainStatus "$unit" 2>/dev/null | tr '\n' ' ')"
    done
}

# unit_main_pid UNIT: the process id systemd keeps for the unit's main process, or 0.
unit_main_pid() { systemctl show -p MainPID --value "$1" 2>/dev/null || echo 0; }

# wait_for_web_health SECONDS: 0 as soon as 127.0.0.1:8000/healthz answers exactly "ok", 1 if it doesn't in time.
wait_for_web_health() {
    local limit=$1 body="" start=$SECONDS
    while ((SECONDS - start < limit)); do
        body=$(curl -fsS --noproxy '*' -m 3 "http://127.0.0.1:$WEB_PORT/healthz" 2>/dev/null || true)
        [[ $body == ok ]] && return 0
        sleep 1
    done
    return 1
}

# --- the Cloudflare package and the tunnel token (tested in ops/tests/test_ops.py) -----------------------

# The sha256 of a file, as 64 hex characters.
file_sha256() {
    local sum
    sum=$(sha256sum <"$1") || return 1
    printf '%s\n' "${sum%% *}"
}

# 0 when the file is exactly the pinned Cloudflare key.
key_matches_pin() { [[ -f $1 ]] && [[ $(file_sha256 "$1") == "$CLOUDFLARE_KEY_SHA256" ]]; }

# install_signing_key SOURCE TARGET: puts the key in place if it differs (sets CHANGED). Only a file with the
# pinned sha256 is ever installed. Returns 0 ok, 2 the source is not the pinned key, 1 it could not be copied.
install_signing_key() {
    CHANGED=0
    key_matches_pin "$1" || return 2
    install_if_changed "$1" "$2" 644
}

# The one line of cloudflared.list (Cloudflare's own line for Ubuntu 24.04 "noble", pkg.cloudflare.com).
apt_source_line() { printf 'deb [signed-by=%s] %s noble main' "$KEYRING" "$CLOUDFLARE_APT_URL"; }

# os_codename FILE: the VERSION_CODENAME of an os-release file ("noble"), or nothing.
os_codename() {
    # shellcheck disable=SC1090  # the file is /etc/os-release, or a test's copy
    ( . "$1" 2>/dev/null && printf '%s' "${VERSION_CODENAME:-}" )
}

# version_from_text TEXT: the first N.N.N in TEXT (what "cloudflared --version" says; its exact words are not
# documented, so only the digits are taken). Prints it, or returns 1.
version_from_text() {
    local LC_ALL=C text=$1 shape='([0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9})'
    [[ $text =~ $shape ]] || return 1
    printf '%s' "${BASH_REMATCH[1]}"
}

# version_at_least HAVE NEED: 0 when HAVE >= NEED. Fields are compared as numbers (2025.10.0 > 2025.4.0), a
# missing field counts as 0. Anything that isn't dotted numbers returns 2.
version_at_least() {
    local LC_ALL=C shape='^[0-9]{1,9}(\.[0-9]{1,9})*$' i a b
    local -a have_parts need_parts
    [[ $1 =~ $shape && $2 =~ $shape ]] || return 2
    IFS=. read -ra have_parts <<<"$1"
    IFS=. read -ra need_parts <<<"$2"
    for ((i = 0; i < ${#have_parts[@]} || i < ${#need_parts[@]}; i++)); do
        a=$((10#${have_parts[i]:-0}))
        b=$((10#${need_parts[i]:-0}))
        ((a == b)) && continue
        ((a > b)) && return 0
        return 1
    done
    return 0
}

# cloudflared_path: where "cloudflared" is on the path, with links followed, or nothing. This only looks.
cloudflared_path() {
    local found
    found=$(command -v cloudflared) || return 0
    readlink -f "$found" || true
}

# cloudflared_version BINARY: the version of that program as N.N.N, or nothing. Runs the program: only on the NAS.
cloudflared_version() {
    local text
    text=$("$1" --version </dev/null 2>/dev/null) || return 1
    version_from_text "$text"
}

# write_token_file FILE TOKEN: the file holds the token and nothing else (no NAME=, no line end), root only.
# The token goes through the shell's own printf, never a command line.
write_token_file() {
    local file=$1 value=$2 temporary
    install -d -m 700 "$(dirname "$file")" || return 1
    temporary=$(mktemp "$file.XXXXXX") || return 1
    if printf '%s' "$value" >"$temporary" && chmod 600 "$temporary" && mv -f "$temporary" "$file"; then return 0; fi
    rm -f "$temporary"
    return 1
}

# --- the Cloudflare Access settings (ops/set-config.sh access) ------------------------------------------
# The same rules as web/src/trailden_web/envconf.py. A test feeds both the same samples, and parses what the
# script writes with envconf: whatever these accept, envconf must accept with the same value, because the app
# refuses to start on a value it does not like. All ASCII only (envconf refuses anything else too).
readonly RE_TEAM_DOMAIN='^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.cloudflareaccess\.com$'
readonly RE_TEAM_NAME='^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$'
readonly RE_AUDIENCE='^[A-Za-z0-9_-]{8,128}$'
readonly RE_EMAIL='^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$'
readonly EMAIL_MAX_CHARS=254

# trim_ws VALUE: drops, at both ends, exactly what Python's str.strip() drops from an ASCII string: space, tab,
# line ends, vertical tab, form feed and the separators 0x1c-0x1f.
trim_ws() {
    local LC_ALL=C value=$1 ws=$' \t\n\v\f\r\034\035\036\037'
    value=${value#"${value%%[!"$ws"]*}"}
    value=${value%"${value##*[!"$ws"]}"}
    printf '%s' "$value"
}

# normalize_team_domain VALUE: envconf.parse_team_domain. Prints the lower-case domain; 1 if it isn't one.
# Empty is refused here (envconf reads it as "not set").
normalize_team_domain() {
    local LC_ALL=C value
    value=$(trim_ws "$1")
    value=${value,,}
    [[ $value =~ $RE_TEAM_DOMAIN ]] || return 1
    printf '%s' "$value"
}

# team_domain_from_input TYPED: what a person types is the team name ("myteam") or the whole domain.
team_domain_from_input() {
    local LC_ALL=C value
    value=$(trim_ws "$1")
    value=${value,,}
    if [[ $value =~ $RE_TEAM_NAME ]]; then value=$value.cloudflareaccess.com; fi
    normalize_team_domain "$value"
}

# normalize_audience VALUE: envconf.parse_audience. Prints it; 1 if it isn't an application audience tag.
normalize_audience() {
    local LC_ALL=C value
    value=$(trim_ws "$1")
    [[ $value =~ $RE_AUDIENCE ]] || return 1
    printf '%s' "$value"
}

# normalize_emails LIST: envconf.parse_emails. Comma separated; prints them lower-case, comma separated,
# each once, in order. 1 if any entry isn't an address, or the list is empty.
normalize_emails() {
    local LC_ALL=C rest=$1 part email result="" seen=","
    local -a parts=()
    while [[ $rest == *,* ]]; do
        parts+=("${rest%%,*}")
        rest=${rest#*,}
    done
    parts+=("$rest")
    for part in "${parts[@]}"; do
        part=$(trim_ws "$part")
        [[ -n $part ]] || continue
        ((${#part} <= EMAIL_MAX_CHARS)) || return 1
        email=${part,,}
        [[ $email =~ $RE_EMAIL ]] || return 1
        [[ $seen == *",$email,"* ]] && continue
        seen+="$email,"
        result+="${result:+,}$email"
    done
    [[ -n $result ]] || return 1
    printf '%s' "$result"
}

# set_app_env_values NAME=value ...: writes these NAME='value' lines into app.env (root only, mode 600),
# replacing an older line of the same name and keeping every other line. All at once, or not at all. The values
# must already have passed the checks above (none of them can hold a quote).
set_app_env_values() {
    local status=0 pair temporary
    local -a drop=()
    ensure_app_env || status=$?
    ((status == 0 || status == 10)) || return 1
    for pair in "$@"; do drop+=(-e "^${pair%%=*}="); done
    temporary=$(mktemp "$CONF_DIR/.app.env.XXXXXX") || return 1
    {
        grep -v "${drop[@]}" "$APP_ENV" || true
        for pair in "$@"; do printf "%s='%s'\n" "${pair%%=*}" "${pair#*=}"; done
    } >"$temporary" && chmod 600 "$temporary" && mv -f "$temporary" "$APP_ENV" && return 0
    rm -f "$temporary"
    return 1
}

# --- backups, restores, locks and the small state files (backup.sh, restore.sh, restore-test.sh, update.sh) ---
# Tested in ops/tests/test_backup_restore.py and ops/tests/test_update.py.

# utc_now: 2026-12-05T03:31:12Z, the one time format of every state file.
utc_now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# write_state FILE LINE...: the file holds exactly these key=value lines, mode 644, written to a temporary file and
# renamed. The folder belongs to the app user, so root never writes into it with ">" (a link planted there would
# be followed); a rename replaces a link instead. Sets CHANGED like write_text_if_changed.
write_state() {
    local file=$1 text
    shift
    text=$(printf '%s\n' "$@")
    write_text_if_changed "$file" 644 "$text"
}

# as_postgres COMMAND...: the command as the database's own superuser (peer login on the local socket).
as_postgres() { runuser -u postgres -- "$@"; }
# create_database NAME OWNER: the app's database is made like this (UTF-8, C.UTF-8, from template0).
create_database() { as_postgres createdb -E UTF8 --locale=C.UTF-8 -T template0 -O "$2" "$1"; }
# drop_database NAME: gone, with whoever is still connected. No error if it isn't there.
drop_database() { as_postgres dropdb --if-exists --force "$1"; }

# restore_dump DUMP DATABASE: load a dump into an existing, empty database. The file is read as the app user (the one
# user known to reach the NAS dataset) and piped in. Everything restored belongs to the app's role, whoever restores.
# One transaction: a dump that fails half-way leaves the database empty, never half-filled. Call with pipefail set.
restore_dump() {
    as_app cat -- "$1" | as_postgres pg_restore --single-transaction --exit-on-error --no-owner \
        --role="$APP_USER" --dbname="$2"
}

# take_lock NAME WAIT_SECONDS: this shell holds the lock NAME (a file in LOCK_DIR) until it ends. Returns 1 if someone
# else holds it (after waiting WAIT_SECONDS; 0 = don't wait), 2 if the lock file can't be opened.
take_lock() {
    local fd
    exec {fd}>"$LOCK_DIR/trailden-$1.lock" || return 2
    if (($2 > 0)); then flock -w "$2" "$fd"; else flock -n "$fd"; fi
}

# tag_is_newer NEW CURRENT: 0 when release tag NEW (vN.N.N) is a higher version than CURRENT. Anything else: 1.
tag_is_newer() {
    version_at_least "${1#v}" "${2#v}" || return 1
    ! version_at_least "${2#v}" "${1#v}"
}

# --- the dump files ---
# backup.sh writes trailden-<UTC yyyymmddTHHMMSSZ>.dump, or ...-pre-update.dump for the update's safety dump.
# Only names of exactly this shape are ever listed, counted, kept or deleted: nothing else in the folder is touched,
# and the dates come from the names, never from file times.
readonly RE_BACKUP_NAME='^trailden-([0-9]{4})([0-9]{2})([0-9]{2})T[0-9]{6}Z(-pre-update)?\.dump$'
readonly BACKUP_KEEP_NIGHTLY=14      # the newest 14 nightly dumps ...
readonly BACKUP_KEEP_MONTHS=12       # ... and the newest nightly dump of each of the 12 newest months that have one ...
readonly BACKUP_KEEP_PRE_UPDATE=5    # ... and, apart from those, the newest 5 pre-update dumps

# list_backups: the dump names in the backup folder, one per line (read as the app user; "?" replaces odd characters
# in other names, so a name can never fake a second line).
list_backups() {
    local LC_ALL=C name
    while IFS= read -r name; do
        if [[ $name =~ $RE_BACKUP_NAME ]]; then printf '%s\n' "$name"; fi
    done < <(as_app ls -A -q -- "$BACKUP_DIR" 2>/dev/null || true)
    return 0
}

# newest_backup KIND: reads names on stdin; prints the newest of that kind ("nightly" or "pre-update"), or nothing.
newest_backup() {
    local LC_ALL=C name best=""
    while IFS= read -r name; do
        [[ $name =~ $RE_BACKUP_NAME ]] || continue
        if [[ $1 == pre-update ]]; then [[ -n ${BASH_REMATCH[4]} ]] || continue; else [[ -z ${BASH_REMATCH[4]} ]] || continue; fi
        if [[ -z $best || $name > $best ]]; then best=$name; fi
    done
    if [[ -n $best ]]; then printf '%s\n' "$best"; fi
    return 0
}

# backup_names_to_delete: reads names on stdin; prints the ones the rotation removes (see the three KEEP numbers).
backup_names_to_delete() {
    local LC_ALL=C name month count
    local -a all=() nightly=() pre=()
    local -A keep=() months=()
    while IFS= read -r name; do
        [[ $name =~ $RE_BACKUP_NAME ]] || continue
        all+=("$name")
        if [[ -n ${BASH_REMATCH[4]} ]]; then pre+=("$name"); else nightly+=("$name"); fi
    done
    if ((${#nightly[@]})); then mapfile -t nightly < <(printf '%s\n' "${nightly[@]}" | sort -r); fi
    if ((${#pre[@]})); then mapfile -t pre < <(printf '%s\n' "${pre[@]}" | sort -r); fi
    count=0
    for name in "${nightly[@]}"; do
        if ((count < BACKUP_KEEP_NIGHTLY)); then keep[$name]=1; fi
        count=$((count + 1))
        month=${name:9:6}  # yyyymm: the name starts with "trailden-" (9 characters)
        if [[ -z ${months[$month]:-} ]] && ((${#months[@]} < BACKUP_KEEP_MONTHS)); then
            months[$month]=1
            keep[$name]=1  # newest first, so the first one seen of a month is that month's newest
        fi
    done
    count=0
    for name in "${pre[@]}"; do
        if ((count < BACKUP_KEEP_PRE_UPDATE)); then keep[$name]=1; fi
        count=$((count + 1))
    done
    for name in "${all[@]}"; do
        if [[ -z ${keep[$name]:-} ]]; then printf '%s\n' "$name"; fi
    done | sort
    return 0
}
