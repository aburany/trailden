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
exec systemd-run --quiet --pipe --wait --collect \
    --uid="$APP_UID" --gid="$APP_UID" \
    --working-directory="$APP_HOME" \
    --setenv=HOME="$APP_HOME" \
    --setenv=DJANGO_SETTINGS_MODULE=trailden_web.settings \
    --property=EnvironmentFile="$SECRETS" \
    --property=EnvironmentFile=-"$APP_ENV" \
    --property=NoNewPrivileges=yes \
    "$VENV/bin/trailden-web" "$@"
