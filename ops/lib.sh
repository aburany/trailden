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
readonly UNIT_DIR=/etc/systemd/system
readonly WEB_PORT=8000                    # gunicorn listens on 127.0.0.1 only; Cloudflare's tunnel comes later
readonly DEFAULT_ALLOWED_HOSTS='trailden.wolfsden.zone,127.0.0.1,localhost'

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
