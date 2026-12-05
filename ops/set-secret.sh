#!/usr/bin/env bash
# Type a secret on the NAS. It is stored where only root can read it, and is never printed, logged or put on
# a command line.
#   ops/set-secret.sh garmin    the Garmin Personal API key  -> /etc/training/secrets.env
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
fi
