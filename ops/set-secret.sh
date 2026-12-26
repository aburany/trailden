#!/usr/bin/env bash
# Type a secret on the NAS. It is stored where only root can read it, and is never printed, logged or put on
# a command line.
#   ops/set-secret.sh garmin    the Garmin Personal API key  -> /etc/training/secrets.env; a worker that runs is
#                               started again, because it reads the key when it starts
#   ops/set-secret.sh tunnel    the Cloudflare tunnel token  -> /etc/training/tunnel-token, a file of its own:
#                               the web app reads secrets.env and must never see the tunnel token
#   ops/set-secret.sh withings  the client id and the client secret of your Withings developer app -> secrets.env
set -euo pipefail
here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
# shellcheck source=ops/lib.sh
source "$here/lib.sh"

# no_update_now WAIT_SECONDS: takes the lock of an update or a setup, or says that one runs (the global `label` says what was
# not saved). Both write secrets.env and start the services, and between the new code and its migrations none may start.
# Looked at before anything is asked for (nothing is pasted for nothing) and held from the moment it is saved until the
# services run again. (bootstrap.sh gives its lock back before it asks for the Garmin key.)
no_update_now() {
    local status=0
    take_lock bootstrap "$1" || status=$?
    ((status == 0)) || lock_failure "$status" "$label: an update or a setup" "nothing saved. Try again when it is done, in a few minutes"
}

# "$1 (paste it ...)": the answer goes into `value`, without the spaces and line ends that pasting brings along.
ask_hidden() {
    value=""
    read -rsp "$1 (paste it, nothing is shown; Enter alone skips): " value || true
    echo
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
}

# Both values or neither: with one new and one old, Withings would refuse every sign-in.
set_withings() {
    local name value="" at=0
    label="Withings"
    no_update_now 0 || return $?
    release_lock bootstrap
    local -a names=(WITHINGS_CLIENT_ID WITHINGS_CLIENT_SECRET) labels=("Withings client id" "Withings client secret") values=()
    for name in "${names[@]}"; do
        label=${labels[at]}
        ask_hidden "$label"
        if [[ -z $value ]]; then
            echo "$label: skipped, nothing saved. Later: ops/set-secret.sh withings"
            return 3
        fi
        if ! valid_secret "$value"; then
            failed "$label" "unexpected characters or length, nothing saved. Copy it again from your app's page at Withings."
            return 1
        fi
        values+=("$value")
        at=$((at + 1))
    done
    if [[ ${values[0]} == "${values[1]}" ]]; then
        failed "Withings client secret" "is the same as the client id, nothing saved. Copy each from its own line."
        return 1
    fi
    label="Withings"
    no_update_now "$LOCK_WAIT" || return $?
    for at in 0 1; do
        if ! write_secret "${names[at]}" "${values[at]}"; then
            if ((at == 0)); then
                failed "${labels[at]}" "can't write $SECRETS, nothing saved"
            else
                failed "${labels[at]}" "can't write $SECRETS. The new client id is saved, the secret beside it is still the old one. Run ops/set-secret.sh withings again"
            fi
            return 1
        fi
        ok "${labels[at]} saved (${#values[at]} characters)"
    done
    # The services read the file when they start. Tests never reach the real systemctl.
    local control=systemctl unit
    [[ -z ${TRAINING_CONF_DIR:-} ]] || control=${TRAINING_SYSTEMCTL:-true}
    for unit in trailden-web trailden-worker; do
        "$control" is-active --quiet "$unit" || continue
        if ! "$control" restart "$unit"; then
            failed "restart" "$unit didn't restart. Run: systemctl restart trailden-web trailden-worker"
            return 1
        fi
        ok "$unit restarted"
    done
    echo 'Next: ops/manage.sh withings_check'
}

case "${1:-}" in
    withings)
        [[ -n ${TRAINING_CONF_DIR:-} ]] || require_root
        set_withings || exit $?
        exit 0
        ;;
    garmin)
        name=GARMIN_API_KEY label="Garmin key"
        hint="Tell Claude which kinds of characters it has (not the key)."
        ;;
    tunnel)
        name="" label="Tunnel token"
        hint="The token is one long line with no spaces: paste only the token, not the install command."
        ;;
    *)
        echo "Usage: ops/set-secret.sh garmin|tunnel|withings"
        exit 2
        ;;
esac
[[ -n ${TRAINING_CONF_DIR:-} ]] || require_root

if [[ $1 == garmin ]]; then
    no_update_now 0 || exit $?
    release_lock bootstrap
fi
ask_hidden "$label"

if [[ -z $value ]]; then
    echo "$label: skipped. Later: ops/set-secret.sh ${1}"
    exit 3
fi
if ! valid_secret "$value"; then
    unset value
    failed "$label" "unexpected characters or length, nothing saved. $hint"
    exit 1
fi
if [[ $1 == garmin ]]; then no_update_now "$LOCK_WAIT" || exit $?; fi
if [[ $1 == tunnel ]]; then
    if ! write_token_file "$TUNNEL_TOKEN_FILE" "$value"; then
        unset value
        failed "$label" "can't write $TUNNEL_TOKEN_FILE"
        exit 1
    fi
elif ! write_secret "$name" "$value"; then
    unset value
    failed "$label" "can't write $SECRETS, nothing saved"
    exit 1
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
