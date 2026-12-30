#!/usr/bin/env bash
# Runs a trailden-web command as the app user, with the app's settings, e.g.:
#   ops/manage.sh status-report     the status report (counts and fixed codes only: safe to paste)
#   ops/manage.sh migrate --noinput
#   ops/manage.sh check
#
# The settings reach the command through systemd, which reads the files as root and starts the command as
# the app user: no secret is ever on a command line or in this shell. Output is whatever the command
# prints, so it is as safe to paste as the command is. Not for commands that ask questions (no terminal).
set -euo pipefail
here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
# shellcheck source=ops/lib.sh
source "$here/lib.sh"
[[ -n ${TRAINING_CONF_DIR:-} ]] || require_root  # (tests set TRAINING_CONF_DIR; on the NAS it is never set)

if [[ $# -eq 0 ]]; then
    echo "Usage: ops/manage.sh <trailden-web command> [arguments]   (for example: status-report)"
    exit 2
fi
if [[ ! -f $SECRETS ]]; then
    echo "No $SECRETS yet. Run ops/bootstrap.sh first."
    exit 2
fi
# systemd runs the command as a unit of its own, not as a child of this script: whatever ends this script (Ctrl-C,
# the time limit update.sh gives a bootstrap) does not end the command. For "migrate" that matters, so it gets a
# fixed unit name: update.sh stops it by that name after a bootstrap that was cut off, and
# "systemctl stop trailden-migrate" does the same by hand. "import_both" (both exports together: the dry run, and
# the real import, which goes on when its terminal is closed) has a fixed name too, so a second one can't start
# while one runs: systemd refuses a name that is in use; "import_card" likewise. Every other command gets a name systemd makes up.
# The unit has no time limit and no memory limit of its own (systemd-run sets none unless asked): a command runs
# as long as it needs, the real import of both and its wait for the worker included.
unit=()
if [[ $1 == migrate ]]; then unit=(--unit="$MIGRATE_UNIT"); fi
if [[ $1 == import_both ]]; then unit=(--unit="$IMPORT_BOTH_UNIT"); fi
if [[ $1 == import_card ]]; then unit=(--unit="$IMPORT_CARD_UNIT"); fi
# systemd puts a value of the unit's environment, which holds the secrets, where its command line says $NAME: every $
# typed here is doubled, which systemd reads as one plain $.
dollar='$'
typed=("${@//"$dollar"/"$dollar$dollar"}")
exec systemd-run --quiet --pipe --wait --collect \
    "${unit[@]}" \
    --uid="$APP_UID" --gid="$APP_UID" \
    --working-directory="$APP_HOME" \
    --setenv=HOME="$APP_HOME" \
    --setenv=DJANGO_SETTINGS_MODULE=trailden_web.settings \
    --property=EnvironmentFile="$SECRETS" \
    --property=EnvironmentFile=-"$APP_ENV" \
    --property=NoNewPrivileges=yes \
    "$VENV/bin/trailden-web" "${typed[@]}"
