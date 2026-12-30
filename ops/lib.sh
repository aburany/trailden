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
readonly UNIT_DIR=${TRAINING_UNIT_DIR:-/etc/systemd/system}
# The app's own folder. Only one file is in it that matters here: update-request, which the web app writes and root
# only reads and deletes. The folder also holds update-request-sent, the web app's own record of its last press (for
# the 15 s between two presses); root never reads it. Tests point TRAINING_STATE_DIR at a temporary folder.
readonly STATE_DIR=${TRAINING_STATE_DIR:-$APP_HOME}
readonly UPDATE_REQUEST_FILE=$STATE_DIR/update-request    # written by the web app: "check" or "update vN.N.N"
# Everything root writes for the status page is in a folder of its own that only root can write (root:root, 755),
# so the app user, which could be compromised, can read it and can never change or replace a file in it. Root
# writes there with plain "write to a temporary name, rename" (ensure_result_dir makes sure it is what it should
# be first). Tests point TRAINING_RESULT_DIR at a temporary folder.
readonly RESULT_DIR=${TRAINING_RESULT_DIR:-/var/lib/trailden-state}
# One line, the release tag; the status page shows it. Tests point this at a temporary file.
readonly RELEASE_FILE=${TRAINING_RELEASE_FILE:-$RESULT_DIR/release}
readonly UPDATE_AVAILABLE_FILE=$RESULT_DIR/update-available  # one line: the newest release tag the last check found
readonly UPDATE_CHECK_FILE=$RESULT_DIR/update-check        # when the last check ran, and how it went
readonly UPDATE_RESULT_FILE=$RESULT_DIR/update-result      # the last update: from, to, outcome, step
readonly BACKUP_RESULT_FILE=$RESULT_DIR/backup-result
readonly RESTORE_TEST_FILE=$RESULT_DIR/restore-test-result
# Which dumps backup.sh made: name, size, sha256, kind, time. Only dumps listed here, with a sha256 that still matches,
# are ever restored, tested or rotated away. The dump folder belongs to the app user, so a file in it proves nothing.
readonly BACKUP_MANIFEST=$RESULT_DIR/backups
# The dumps live on the NAS dataset, so they survive the loss of the container.
readonly BACKUP_DIR=${TRAINING_BACKUP_DIR:-$SRV/data/backups}
# flock files: one per kind of job, in a folder only root can enter (a lock file in a shared folder such as /run/lock
# could be a link planted by the app user). Tests point TRAINING_LOCK_DIR at a temporary folder.
readonly LOCK_DIR=${TRAINING_LOCK_DIR:-/run/trailden}
# How long a backup, restore or update waits for another one that is running before it gives up. Tests make it short.
readonly LOCK_WAIT=${TRAINING_LOCK_WAIT:-900}
# Tool output of backup.sh, restore.sh and restore-test.sh (root only, like the bootstrap log). Not readonly: a script
# that can't write to it points it at /dev/null (choose_log).
BACKUP_LOG=${TRAINING_BACKUP_LOG:-/var/log/training-backup.log}
# How long reading a dump for its sha256, and reading what the app user left behind, may take at most. Tests make them short.
readonly HASH_TIMEOUT=${TRAINING_HASH_TIMEOUT:-1200}
readonly READ_TIMEOUT=${TRAINING_READ_TIMEOUT:-5}
# Names of variables that a helper started as the app user keeps besides PATH and HOME (as_app). Only the tests set
# this (their stand-ins need to be told where they are); on the NAS it is empty.
readonly AS_APP_KEEP=${TRAINING_AS_APP_KEEP:-}
readonly WEB_PORT=8000                    # gunicorn listens on 127.0.0.1 only; the tunnel hands requests to it
readonly DEFAULT_ALLOWED_HOSTS='trailden.wolfsden.zone,127.0.0.1,localhost'
# How long the web app gets to answer /healthz after a (re)start. Tests make it short.
readonly HEALTH_WAIT=${TRAINING_HEALTH_WAIT:-30}
# The unit "migrate" runs in (manage.sh starts it with systemd-run, so it is a unit of its own: the time limit of
# a bootstrap ends the scripts, never this unit). It has a fixed name, so that update.sh can stop it by name.
readonly MIGRATE_UNIT=trailden-migrate
# The unit ops/manage.sh gives "import_both" (the dry run of both exports, and their real import): a fixed name, so a
# second one can't be started while one still runs (a real import whose terminal was closed goes on as this unit).
readonly IMPORT_BOTH_UNIT=trailden-import-both
# The same for "import_card" (the nights of a ResMed card).
readonly IMPORT_CARD_UNIT=trailden-import-card

# --- the Cloudflare tunnel ------------------------------------------------------------------------------
readonly TUNNEL_UNIT=trailden-tunnel.service
# The tunnel token has a file of its own, so the web app (which reads secrets.env) never sees it.
readonly TUNNEL_TOKEN_FILE=$CONF_DIR/tunnel-token
# The sha256 of the token file the tunnel was last started with (never printed; root only).
readonly TUNNEL_MARKER=$CONF_DIR/tunnel-token.sha256
# The tunnel runs as a system user of its own, and reads a copy of the token that only root and that user can read
# (the token file itself stays root's alone). Not systemd's credentials: on the NAS (an Incus container, systemd 255)
# they did not reach a service that isn't root, with a dynamic user or a fixed one (v0.2.1, "permission denied").
readonly TUNNEL_USER=trailden-tunnel
# The copy's folder: root:trailden-tunnel 750. The unit file names the copy. Tests point TRAINING_TUNNEL_DIR at a
# temporary folder; on the NAS it is always /etc/trailden-tunnel.
readonly TUNNEL_DIR=${TRAINING_TUNNEL_DIR:-/etc/trailden-tunnel}
readonly TUNNEL_COPY=$TUNNEL_DIR/token  # root:trailden-tunnel 640, exactly the bytes of the token file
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

# as_app COMMAND...: run a command as the app user, with no extra groups. The command (a "helper": ls, pg_dump,
# python3 ...) runs with the app's own user id, so the app, if it is ever taken over, can look at it
# (/proc/<pid>/fd, /proc/<pid>/environ) and signal it. So a helper gets nothing of root's:
#   - no open file: every descriptor above 2 is closed first (in a subshell of its own: this script keeps them).
#     Above all that is the lock descriptors (take_lock): anybody with the helper's user id could open one again
#     through /proc/<pid>/fd and then hold root's lock for as long as it likes;
#   - no environment: only PATH (to find the programs) and HOME (the app's own). A call that needs more says
#     so itself ("as_app env NAME=value command", see as_app_pg). Never use this for a command that needs
#     secrets (ops/garmin-check.sh shows the way for those);
#   - no terminal: a session of its own (setsid), and its input is /dev/null;
#   - no way up: --no-new-privs (a set-uid program would gain nothing).
# A session of its own also takes the helper out of this script's process group, where "timeout" and Ctrl-C would
# no longer reach it. So setsid always forks and waits, and the helper is killed when that waiting process
# dies (--pdeathsig KILL): a helper never outlives the script that started it. If a signal kills a helper, the
# status is the signal's number (setsid's way), not 128 + the number.
as_app() { as_app_stdin "$@" </dev/null; }

# as_app_stdin COMMAND...: the same, but the command reads what this call is given on standard input. Only for
# a helper that is fed through a pipe.
as_app_stdin() (
    local fd name
    local -a helper_env=("PATH=${PATH:-/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin}" "HOME=$APP_HOME")
    # Tests name the variables their stand-ins need (TRAINING_AS_APP_KEEP). On the NAS it is never set.
    for name in $AS_APP_KEEP; do
        if [[ $name =~ ^[A-Za-z_][A-Za-z0-9_]*$ && $name != PATH && $name != HOME && -n ${!name+set} ]]; then
            helper_env+=("$name=${!name}")
        fi
    done
    [[ -d /proc/self/fd ]] || { echo "as_app: /proc is not there, so root's open files can't be closed" >&2; exit 1; }
    for fd in /proc/self/fd/*; do
        fd=${fd##*/}
        if [[ $fd =~ ^[0-9]+$ ]] && ((fd > 2)); then exec {fd}>&-; fi
    done
    exec setsid --fork --wait env -i "${helper_env[@]}" \
        setpriv --reuid="$APP_UID" --regid="$APP_UID" --clear-groups --no-new-privs --pdeathsig KILL -- "$@"
)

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

# ensure_secret_key [NAME]: make sure NAME (without one: TRAILDEN_SECRET_KEY) is in the secrets file. Prints nothing. Returns:
#   0 it was there and is long enough (nothing changed)    10 it was missing and is made now
#   1 it is there but shorter than 32 characters (left alone: the app would refuse it)
#   2 it could not be made or stored
ensure_secret_key() {
    local name=${1:-TRAILDEN_SECRET_KEY} length value
    if has_secret "$name"; then
        length=$(secret_length "$name") || return 1
        ((length >= 32)) || return 1
        return 0
    fi
    value=$(make_secret_key) || return 2
    if ! valid_secret "$value" || ((${#value} < 32)); then
        unset value
        return 2
    fi
    write_secret "$name" "$value" || {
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

# A release tag: vN.N.N, each number at most 9 digits (the web app reads tags with the same rule).
readonly RE_RELEASE_TAG='^v[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}$'

# The release tag of a checkout: the highest tag exactly on HEAD that has the shape vN.N.N, or "unknown" when HEAD has
# none. (Other tags on the same commit don't matter, and "git describe" might pick one of them.)
release_tag() {
    local tag best=""
    while IFS= read -r tag; do
        [[ $tag =~ $RE_RELEASE_TAG ]] || continue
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
    if printf '%s\n' "$text" >"$temporary" && chmod "$mode" "$temporary" && mv -f -T "$temporary" "$file"; then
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

# same_file A B: 0 when both paths lead to the same file (device and inode).
same_file() {
    [[ -e $1 && -e $2 ]] || return 1
    [[ $(stat -L -c '%d:%i' -- "$1" 2>/dev/null) == "$(stat -L -c '%d:%i' -- "$2" 2>/dev/null)" ]]
}

# own_folder DIR: 0 when DIR is a real folder (not a link), owned by whoever runs this (root, on the NAS) and writable by
# nobody else. The folders root writes into and keeps its locks in have to be that, or what they hold means nothing.
own_folder() {
    local owner mode
    [[ -d $1 && ! -L $1 ]] || return 1
    read -r owner mode < <(stat -c '%u %a' -- "$1" 2>/dev/null) || return 1
    [[ $owner == "$EUID" ]] || return 1
    (((8#$mode & 8#022) == 0))
}

# make_if_missing DIR MODE: makes DIR with that mode if nothing is there (only DIR itself, never the folders above
# it), and leaves whatever is there exactly as it is. 1 if it can't be made. Two scripts may do this at the same
# moment (after a boot): the one that comes second finds the folder made, which is fine.
make_if_missing() {
    [[ -e $1 || -L $1 ]] && return 0
    mkdir -m "$2" -- "$1" 2>/dev/null || [[ -d $1 ]]
}

# ensure_result_dir: the folder of the status page's files exists and is root's own. It is looked at first: a
# folder that is there is used only if it is right as it is (own_folder), and is never put right: a link, or a
# folder somebody else could write to (it may hold whatever they put there), is refused. Only a folder that is
# missing is made. Returns 1 if it is not right.
ensure_result_dir() {
    [[ ! -L $RESULT_DIR ]] || return 1
    make_if_missing "$RESULT_DIR" 755 || return 1
    own_folder "$RESULT_DIR"
}

# write_result_file FILE TEXT: the file holds TEXT and a line end, mode 644, in the root-owned result folder. Sets CHANGED
# (see write_text_if_changed). Written to a temporary name and renamed: the status page never sees half a file.
write_result_file() {
    ensure_result_dir || { CHANGED=0; return 1; }
    write_text_if_changed "$1" 644 "$2"
}

# write_state FILE LINE...: the file holds exactly these key=value lines (see write_result_file).
write_state() {
    local file=$1 text
    shift
    text=$(printf '%s\n' "$@")
    write_result_file "$file" "$text"
}

# choose_log FILE: prints FILE if a line can be appended to it, else /dev/null. A log that can't be written (the disk is
# full, the folder is gone) must never stop a backup, an update or a rollback: the tools it collects output from die
# on their first line under "set -e" if their output goes to a file that refuses it. Also tightens the mode of the file.
choose_log() {
    if { printf '%s log opened\n' "$(utc_now)" >>"$1"; } 2>/dev/null; then
        chmod 600 -- "$1" 2>/dev/null || true
        printf '%s' "$1"
    else
        printf '/dev/null'
    fi
}

# as_postgres COMMAND...: the command as the database's own superuser (peer login on the local socket). Only for making
# and dropping databases: whatever is IN the app's database is the app's, and nothing reads or runs it as the superuser.
as_postgres() { runuser -u postgres -- "$@"; }
# as_app_pg COMMAND...: a PostgreSQL client as the app user, logged in as its own role (peer login), so it can do no more
# to the database than the app can.
as_app_pg() {
    local program=$1
    shift
    as_app env HOME="$APP_HOME" "$program" --username="$APP_USER" "$@"
}
# create_database NAME OWNER: the app's database is made like this (UTF-8, C.UTF-8, from template0).
create_database() { as_postgres createdb -E UTF8 --locale=C.UTF-8 -T template0 -O "$2" "$1"; }
# drop_database NAME: gone, with whoever is still connected. No error if it isn't there.
drop_database() { as_postgres dropdb --if-exists --force "$1"; }

# restore_dump DUMP DATABASE: load a dump into an existing, empty database owned by the app's role. It runs AS THE APP
# USER, logged in as the app's role: a dump file lies in a folder the app can write, so what is in it must never run with
# more rights than the app has (a crafted archive can carry any SQL, and as the superuser it would be root's). One
# transaction: a dump that fails half-way leaves the database empty, never half-filled. --no-owner and --no-acl: everything
# restored belongs to the app's role, whoever made the dump.
restore_dump() {
    as_app_pg pg_restore --no-owner --no-acl --single-transaction --exit-on-error --dbname="$2" -- "$1"
}

# The locks this shell took itself (not the ones the script that started it handed down): release_lock gives back
# only these.
OWN_LOCKS=""

# take_lock NAME WAIT_SECONDS: this shell holds the lock NAME (a file in LOCK_DIR) until it ends. Returns 0 when it holds it,
# 75 if someone else holds it (after waiting WAIT_SECONDS; 0 = don't wait), 1 if the lock can't be used at all (the folder
# can't be made or isn't root's own, the file can't be opened): that is a failure, never "busy". A script that was started
# by one that holds the lock (update.sh runs restore.sh) inherits it open, and knows it from the variable
# TRAINING_LOCK_FD_<NAME>: then it holds it too, and does not wait for itself.
take_lock() {
    local name=$1 wait=$2 fd held status=0 old_umask variable=TRAINING_LOCK_FD_${1^^}
    # Looked at first, like the result folder (ensure_result_dir): never put right, made only when missing.
    if [[ -L $LOCK_DIR ]]; then return 1; fi
    make_if_missing "$LOCK_DIR" 700 || return 1
    own_folder "$LOCK_DIR" || return 1
    held=${!variable:-}
    if [[ $held =~ ^[0-9]{1,4}$ ]] && same_file "/proc/self/fd/$held" "$LOCK_DIR/trailden-$name.lock"; then return 0; fi
    # The lock file is root's alone (600), also one that an older release left readable for everybody: a descriptor
    # on it that somebody else got hold of can then not be opened again (opening checks the file's own mode).
    old_umask=$(umask)
    umask 077
    exec {fd}>"$LOCK_DIR/trailden-$name.lock" || status=1
    umask "$old_umask"
    ((status == 0)) || return 1
    chmod 600 -- "$LOCK_DIR/trailden-$name.lock" 2>/dev/null || { exec {fd}>&-; return 1; }
    if (($2 > 0)); then flock -w "$wait" -E 75 "$fd" || status=$?; else flock -n -E 75 "$fd" || status=$?; fi
    ((status == 0)) || return "$status"
    export "$variable=$fd"
    OWN_LOCKS+=" $name "
}

# release_lock NAME: give the lock NAME back now, not only when this shell ends. Only a lock this shell took itself: one
# that was handed down stays with the script that holds it (and this shell goes on counting it as held).
release_lock() {
    local name=$1 variable=TRAINING_LOCK_FD_${1^^} fd
    [[ $OWN_LOCKS == *" $name "* ]] || return 0
    fd=${!variable:-}
    if [[ $fd =~ ^[0-9]{1,4}$ ]]; then exec {fd}>&-; fi
    unset "$variable"
    OWN_LOCKS=${OWN_LOCKS/ $name /}
}

# lock_failure STATUS WHAT [TAIL]: what a script says when take_lock returned STATUS (not 0): "WHAT is running, TAIL" (TAIL
# is "nothing done" unless given), or that the lock can't be used. Prints the one line and returns the exit code to use.
lock_failure() {
    if (($1 == 75)); then
        echo "$2 is running, ${3:-nothing done}"
        return 75
    fi
    failed "lock" "can't use the lock folder $LOCK_DIR (it has to be a folder only root can write)"
    return 1
}

# name_leftovers SCRIPT: the unpacked folders of earlier runs of import.sh and inventory.sh (named by a UTC time stamp, as
# they name them) that are still there: how many, and the one line that deletes them. SCRIPT ("import" or "inventory") is
# the first word of the line. The scripts call it at their start, holding the inventory lock with no import or inventory
# unit running: a stopped or hung-up run may have left files, and nobody may have read what it said. Not deleted here: see
# the callers.
name_leftovers() {
    local LC_ALL=C script=$1 name listing
    local -a left=()
    listing=$(as_app find "$UNPACKED_DIR" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' </dev/null 2>/dev/null) || return 0
    while IFS= read -r name; do
        if [[ $name =~ ^[0-9]{8}T[0-9]{6}Z$ ]]; then left+=("$UNPACKED_DIR/$name"); fi
    done < <(sort <<<"$listing")
    ((${#left[@]} > 0)) || return 0
    echo "$script: unpacked folders left from an earlier run (it was stopped or killed, its ssh session dropped, or it had --keep): ${#left[@]}. They hold your exports."
    echo "Delete them when no import or inventory is running: rm -r ${left[*]}"
}

# The program read_bounded runs (python3 -I: isolated, it reads no module from the folder it is run in).
readonly READ_PROGRAM='
import os, stat, sys
try:
    fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
except OSError:
    sys.exit(1)
limit = int(sys.argv[2])
try:
    status = os.fstat(fd)
    if not stat.S_ISREG(status.st_mode) or status.st_size > limit:
        sys.exit(1)
    data = os.read(fd, limit + 1)
finally:
    os.close(fd)
if len(data) > limit or b"\0" in data or not data.isascii():
    sys.exit(1)
sys.stdout.buffer.write(data + b"x")
'
# read_bounded FILE MAX_BYTES: prints what a file holds, which is read as root. For a file the app user can write. It is
# opened without blocking and without following a link, must be a plain file of at most MAX_BYTES bytes, plain ASCII with
# no NUL, and the whole read is bounded in time. A folder, a pipe, a device, a link, a file that is too big or one that
# isn't text is refused (returns 1), never read. Prints exactly the bytes, plus an "x" at the very end (so that a final
# line end survives $( )).
read_bounded() {
    timeout --kill-after=2 "$READ_TIMEOUT" python3 -I -c "$READ_PROGRAM" "$1" "$2" 2>/dev/null
}

# The program backup_fingerprint runs, as the app user.
readonly HASH_PROGRAM='
import hashlib, os, stat, sys
try:
    fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
except OSError:
    sys.exit(1)
try:
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        sys.exit(1)
    digest, size = hashlib.sha256(), 0
    while True:
        block = os.read(fd, 1 << 20)
        if not block:
            break
        digest.update(block)
        size += len(block)
finally:
    os.close(fd)
print(size, digest.hexdigest())
'
# backup_fingerprint FILE [SECONDS]: prints "<size> <sha256>" of a dump, which is read AS THE APP USER and only if it is a
# plain file (not a link, not a pipe or a device: opened without blocking, so a pipe planted in the folder can't hang root).
# The size and the hash are of the very file that was opened. Bounded in time (HASH_TIMEOUT, or SECONDS): then the
# status is timeout's, 124 or 137. Returns 1 for anything else.
backup_fingerprint() {
    as_app timeout --kill-after=10 "${2:-$HASH_TIMEOUT}" python3 -I -c "$HASH_PROGRAM" "$1" </dev/null 2>/dev/null
}

# The program backup_hash_stream runs, as root.
readonly STREAM_HASH_PROGRAM='
import hashlib, os, sys
digest, size = hashlib.sha256(), 0
try:
    while True:
        block = os.read(0, 1 << 20)
        if not block:
            break
        digest.update(block)
        size += len(block)
        view = memoryview(block)
        while view:
            view = view[os.write(1, view):]
    with open(sys.argv[1], "w") as note:
        note.write(f"{size} {digest.hexdigest()}\n")
except OSError:
    sys.exit(1)
'
# backup_hash_stream NOTE: passes its input on to its output unchanged and, once all of it has gone by, writes
# "<size> <sha256>" of those bytes into NOTE (a file of root's own, in a folder only root can write). Runs as root,
# between pg_dump and the app user's file: the hash in the manifest is then of the bytes pg_dump sent, never of a
# file in the app user's folder, which the app could have swapped for one of its own while the dump was written.
# Fails (and writes nothing) when its reader goes away before the end.
backup_hash_stream() { python3 -I -c "$STREAM_HASH_PROGRAM" "$1"; }

# tag_is_newer NEW CURRENT: 0 when release tag NEW (vN.N.N) is a higher version than CURRENT. Anything else: 1.
tag_is_newer() {
    version_at_least "${1#v}" "${2#v}" || return 1
    ! version_at_least "${2#v}" "${1#v}"
}

# --- the dump files ---
# backup.sh writes trailden-<UTC yyyymmddTHHMMSSZ>.dump, or ...-pre-update.dump for the update's safety dump, or
# ...-pre-import.dump for the one taken before the real import of both exports (ops/import.sh).
# Only names of exactly this shape are ever listed, counted, kept or deleted: nothing else in the folder is touched,
# and the dates come from the names, never from file times.
readonly RE_BACKUP_NAME='^trailden-([0-9]{4})([0-9]{2})([0-9]{2})T[0-9]{6}Z(-pre-update|-pre-import)?\.dump$'
readonly BACKUP_KEEP_NIGHTLY=14      # the newest 14 nightly dumps ...
readonly BACKUP_KEEP_MONTHS=12       # ... and the newest nightly dump of each of the 12 newest months that have one ...
readonly BACKUP_KEEP_PRE_UPDATE=5    # ... and, apart from those, the newest 5 pre-update dumps ...
readonly BACKUP_KEEP_PRE_IMPORT=3    # ... and the newest 3 pre-import dumps, and the oldest one (never rotated away:
                                     # the way back when an import took more than one run, see ops/import.sh)

# list_backups: the dump names in the backup folder, one per line (read as the app user; "?" replaces odd characters
# in other names, so a name can never fake a second line). Returns 1, and prints nothing, when the folder can't be
# listed (the app user closed it or killed the "ls", the dataset had a hiccup): a listing that failed is never
# taken for an empty folder, or a manifest entry would be dropped because its file "is gone".
list_backups() {
    local LC_ALL=C name listing
    listing=$(as_app ls -A -q -- "$BACKUP_DIR" 2>/dev/null) || return 1
    while IFS= read -r name; do
        if [[ $name =~ $RE_BACKUP_NAME ]]; then printf '%s\n' "$name"; fi
    done <<<"$listing"
    return 0
}

# --- the manifest: which dumps backup.sh made ---
# One line per dump in BACKUP_MANIFEST, in the root-owned result folder: "<name> <size> <sha256> <kind> <time>". The dump
# folder belongs to the app user, so anything in it could have been put there by the app (or by whoever got hold of it):
# only a file the manifest names, whose size and sha256 still match, is restored, tested or rotated away. The others are
# left alone and counted (unlisted_files in the result files).
readonly RE_MANIFEST_LINE='^(trailden-[0-9]{8}T[0-9]{6}Z(-pre-update|-pre-import)?\.dump) ([0-9]{1,15}) ([0-9a-f]{64}) (nightly|pre-update|pre-import) ([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z)$'

# manifest_lines: the valid lines of the manifest, as they are written (a line that isn't of exactly that shape is skipped).
manifest_lines() {
    local LC_ALL=C line
    [[ -f $BACKUP_MANIFEST && ! -L $BACKUP_MANIFEST ]] || return 0
    while IFS= read -r line; do
        if [[ $line =~ $RE_MANIFEST_LINE ]]; then printf '%s\n' "$line"; fi
    done <"$BACKUP_MANIFEST"
    return 0
}

# manifest_entry NAME: prints "<size> <sha256>" of that dump; returns 1 if the manifest doesn't list it.
manifest_entry() {
    local LC_ALL=C line
    while IFS= read -r line; do
        [[ $line =~ $RE_MANIFEST_LINE ]] || continue
        if [[ ${BASH_REMATCH[1]} == "$1" ]]; then
            printf '%s %s\n' "${BASH_REMATCH[3]}" "${BASH_REMATCH[4]}"
            return 0
        fi
    done < <(manifest_lines)
    return 1
}

# manifest_names: the names the manifest lists, one per line.
manifest_names() {
    local line
    while IFS= read -r line; do printf '%s\n' "${line%% *}"; done < <(manifest_lines)
    return 0
}

# manifest_write DROP_NAMES NEW_LINE: rewrites the manifest without the dumps in DROP_NAMES (one per line) and with
# NEW_LINE added (empty: nothing added). An older line of NEW_LINE's own name is dropped too: a name comes back when the
# clock was set back, and the new dump is the one that is in the folder now. Under the db lock (callers hold it); the
# file is replaced atomically.
manifest_write() {
    local LC_ALL=C line name text="" gone
    gone=$'\n'$1$'\n'
    if [[ -n $2 ]]; then gone+=${2%% *}$'\n'; fi
    while IFS= read -r line; do
        name=${line%% *}
        [[ $gone == *$'\n'"$name"$'\n'* ]] && continue
        text+=${text:+$'\n'}$line
    done < <(manifest_lines)
    if [[ -n $2 ]]; then text+=${text:+$'\n'}$2; fi
    write_result_file "$BACKUP_MANIFEST" "$text"
}

# backup_trust NAME: whether the dump NAME in the backup folder can be believed. 0: the manifest lists it and the file in
# the folder has exactly the recorded size and sha256 (read as the app user, only as a plain file). 1: not listed.
# 2: listed, but the file is gone, isn't a plain file, or has changed.
backup_trust() {
    local want got
    want=$(manifest_entry "$1") || return 1
    got=$(backup_fingerprint "$BACKUP_DIR/$1") || return 2
    [[ $got == "$want" ]] || return 2
    return 0
}

# listed_backups: the dumps the manifest names that are still in the folder, one name per line (by name only: the
# sha256 is checked by backup_trust where a dump is used). Returns 1 when the folder can't be listed (list_backups).
listed_backups() {
    local name names
    local -A listed=()
    names=$(list_backups) || return 1
    while IFS= read -r name; do listed[$name]=1; done < <(manifest_names)
    while IFS= read -r name; do
        if [[ -n $name && -n ${listed[$name]:-} ]]; then printf '%s\n' "$name"; fi
    done <<<"$names"
    return 0
}

# unlisted_backups: the dump-shaped names in the folder that the manifest doesn't list. Returns 1 when the folder
# can't be listed.
unlisted_backups() {
    local name names
    local -A listed=()
    names=$(list_backups) || return 1
    while IFS= read -r name; do listed[$name]=1; done < <(manifest_names)
    while IFS= read -r name; do
        if [[ -n $name && -z ${listed[$name]:-} ]]; then printf '%s\n' "$name"; fi
    done <<<"$names"
    return 0
}

# newest_backup KIND: reads names on stdin; prints the newest of that kind ("nightly", "pre-update" or "pre-import"),
# or nothing.
newest_backup() {
    local LC_ALL=C name best="" suffix=""
    if [[ $1 != nightly ]]; then suffix=-$1; fi
    while IFS= read -r name; do
        [[ $name =~ $RE_BACKUP_NAME ]] || continue
        [[ ${BASH_REMATCH[4]} == "$suffix" ]] || continue
        if [[ -z $best || $name > $best ]]; then best=$name; fi
    done
    if [[ -n $best ]]; then printf '%s\n' "$best"; fi
    return 0
}

# oldest_backup KIND: as newest_backup, but the oldest of that kind (ops/import.sh names the oldest pre-import dump).
oldest_backup() {
    local LC_ALL=C name best="" suffix=""
    if [[ $1 != nightly ]]; then suffix=-$1; fi
    while IFS= read -r name; do
        [[ $name =~ $RE_BACKUP_NAME ]] || continue
        [[ ${BASH_REMATCH[4]} == "$suffix" ]] || continue
        if [[ -z $best || $name < $best ]]; then best=$name; fi
    done
    if [[ -n $best ]]; then printf '%s\n' "$best"; fi
    return 0
}

# backup_names_to_delete: reads names on stdin; prints the ones the rotation removes (see the four KEEP numbers).
backup_names_to_delete() {
    local LC_ALL=C name month count
    local -a all=() nightly=() pre=() import=()
    local -A keep=() months=()
    while IFS= read -r name; do
        [[ $name =~ $RE_BACKUP_NAME ]] || continue
        all+=("$name")
        case ${BASH_REMATCH[4]} in
            -pre-update) pre+=("$name") ;;
            -pre-import) import+=("$name") ;;
            *) nightly+=("$name") ;;
        esac
    done
    if ((${#nightly[@]})); then mapfile -t nightly < <(printf '%s\n' "${nightly[@]}" | sort -r); fi
    if ((${#pre[@]})); then mapfile -t pre < <(printf '%s\n' "${pre[@]}" | sort -r); fi
    if ((${#import[@]})); then mapfile -t import < <(printf '%s\n' "${import[@]}" | sort -r); fi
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
    count=0
    for name in "${import[@]}"; do
        if ((count < BACKUP_KEEP_PRE_IMPORT)); then keep[$name]=1; fi
        count=$((count + 1))
    done
    # The oldest pre-import dump stays too: every real run takes one, and after a run that failed or was stopped
    # the newer ones may hold part of an import. The oldest is the database as it was before it.
    if ((${#import[@]})); then keep[${import[-1]}]=1; fi
    for name in "${all[@]}"; do
        if [[ -z ${keep[$name]:-} ]]; then printf '%s\n' "$name"; fi
    done | sort
    return 0
}
