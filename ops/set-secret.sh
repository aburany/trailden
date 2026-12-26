#!/usr/bin/env bash
# Type a secret on the NAS. It is stored where only root can read it, and is never printed, logged or put on
# a command line.
#   ops/set-secret.sh garmin    the Garmin Personal API key  -> /etc/training/secrets.env; a worker that runs is
#                               started again, because it reads the key when it starts
#   ops/set-secret.sh tunnel    the Cloudflare tunnel token  -> /etc/training/tunnel-token, a file of its own:
#                               the web app reads secrets.env and must never see the tunnel token
set -euo pipefail
here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
# shellcheck source=ops/lib.sh
source "$here/lib.sh"

case "${1:-}" in
    garmin)
        name=GARMIN_API_KEY label="Garmin key"
        hint="Tell Claude which kinds of characters it has (not the key)."
        ;;
    tunnel)
        name="" label="Tunnel token"
        hint="The token is one long line with no spaces: paste only the token, not the install command."
        ;;
    *)
        echo "Usage: ops/set-secret.sh garmin|tunnel"
        exit 2
        ;;
esac
[[ -n ${TRAINING_CONF_DIR:-} ]] || require_root

# Not in the middle of an update or a setup: both write secrets.env and start the worker, and between the new code and its
# migrations the worker must not start. Looked at before the key is asked for (nothing is pasted for nothing) and held
# from the moment it is saved until the worker runs again. (bootstrap.sh gives its lock back before it asks for the key.)
not_during_an_update() {
    [[ $1 == garmin ]] || return 0
    local status=0
    take_lock bootstrap "$2" || status=$?
    ((status == 0)) || { lock_failure "$status" "$label: an update or a setup" "nothing saved. Try again when it is done, in a few minutes" || exit $?; }
}
not_during_an_update "$1" 0
release_lock bootstrap

value=""
read -rsp "$label (paste it, nothing is shown; Enter alone skips): " value || true
echo
# Pasting often brings a space or a line end along: drop them at both ends.
value="${value#"${value%%[![:space:]]*}"}"
value="${value%"${value##*[![:space:]]}"}"

if [[ -z $value ]]; then
    echo "$label: skipped. Later: ops/set-secret.sh ${1}"
    exit 3
fi
if ! valid_secret "$value"; then
    unset value
    failed "$label" "unexpected characters or length, nothing saved. $hint"
    exit 1
fi
not_during_an_update "$1" "$LOCK_WAIT"
if [[ $1 == tunnel ]]; then
    if ! write_token_file "$TUNNEL_TOKEN_FILE" "$value"; then
        unset value
        failed "$label" "can't write $TUNNEL_TOKEN_FILE"
        exit 1
    fi
else
    write_secret "$name" "$value"
fi
length=${#value}
unset value
# The length shows at once whether a whole pasted line was taken by mistake.
ok "$label saved ($length characters)"
if [[ $1 == tunnel ]]; then
    echo "Next: run ops/bootstrap.sh again. It starts the tunnel, and again whenever the token has changed."
    exit 0
fi
# (Tests set TRAINING_CONF_DIR and a stand-in for systemctl; on the NAS neither is ever set.)
control=systemctl
[[ -z ${TRAINING_CONF_DIR:-} ]] || control=${TRAINING_SYSTEMCTL:-true}
if ! "$control" is-active --quiet trailden-worker.service </dev/null; then
    echo "The worker is not running. It reads the new key when it starts."
elif "$control" restart trailden-worker.service </dev/null; then
    ok "worker started again with the new key (the page Settings shows how the Garmin sync goes)"
else
    failed "worker" "the key is saved, but the worker did not start again. Run: systemctl restart trailden-worker.service"
    exit 1
fi
