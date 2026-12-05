# shellcheck shell=bash
# shellcheck disable=SC2034  # the paths are used by the scripts that source this file
# Shared by the ops scripts. Paths and ids of the NAS container, and small helpers.
# Nothing here prints a secret or a value from your data: every line the scripts print is safe to paste.

readonly APP_UID=568            # "apps" on TrueNAS: the one id that is the same on the NAS and in the container
readonly APP_USER=training
readonly APP_HOME=/var/lib/training
readonly OPT_DIR=/opt/training
readonly CODE_DIR=$OPT_DIR/app  # this git checkout, owned by root: the app can't change its own code
readonly VENV=$OPT_DIR/venv
readonly SRV=/srv/training      # the two NAS datasets: inbox (read-only for the app) and data
# Tests point this at a temporary folder; on the NAS it is always /etc/training.
readonly CONF_DIR=${TRAINING_CONF_DIR:-/etc/training}
readonly SECRETS=$CONF_DIR/secrets.env
readonly APP_ENV=$CONF_DIR/app.env        # settings that are not secret: host names, the Cloudflare Access values
# One line, the release tag; the status page shows it. Tests point this at a temporary file.
readonly RELEASE_FILE=${TRAINING_RELEASE_FILE:-$APP_HOME/release}
readonly UNIT_DIR=${TRAINING_UNIT_DIR:-/etc/systemd/system}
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

# The exact git tag of a checkout (v1.2.3), or "unknown" when HEAD has none.
release_tag() { git -C "$1" describe --tags --exact-match 2>/dev/null || echo unknown; }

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
