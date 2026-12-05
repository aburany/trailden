#!/usr/bin/env bash
# Type the Cloudflare Access settings on the NAS. They are not secrets, but nothing is printed back: every
# line this prints is safe to paste.
#   ops/set-config.sh access    your Cloudflare team name, the application's AUD tag, and the email(s) that may
#                               sign in -> /etc/training/app.env (TRAILDEN_ACCESS_TEAM_DOMAIN,
#                               TRAILDEN_ACCESS_AUD, TRAILDEN_ALLOWED_EMAILS). Other lines there are kept.
#
# The rules are the app's own (web/src/trailden_web/envconf.py), so a value saved here is one the app starts
# with. Nothing is saved unless all three are good. Then the web app is restarted, if it is running.
set -euo pipefail
here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
# shellcheck source=ops/lib.sh
source "$here/lib.sh"

if [[ ${1:-} != access ]]; then
    echo "Usage: ops/set-config.sh access"
    exit 2
fi
[[ -n ${TRAINING_CONF_DIR:-} ]] || require_root

label="Access settings"
team="" audience="" emails=""
read -rp "Cloudflare team name (myteam, or myteam.cloudflareaccess.com; Enter alone skips): " team || true
if [[ -z $(trim_ws "$team") ]]; then
    echo "$label: skipped. Later: ops/set-config.sh access"
    exit 3
fi
if ! domain=$(team_domain_from_input "$team"); then
    failed "$label" "the team name should be just the name from the Cloudflare dashboard (letters, digits, hyphens), like myteam. Nothing saved."
    exit 1
fi
read -rp "Application Audience (AUD) tag of the Access application (Enter alone skips): " audience || true
if [[ -z $(trim_ws "$audience") ]]; then
    echo "$label: skipped. Later: ops/set-config.sh access"
    exit 3
fi
if ! audience=$(normalize_audience "$audience"); then
    failed "$label" "the AUD tag should be 8 to 128 letters, digits, - or _, with no spaces. Nothing saved."
    exit 1
fi
read -rp "Your email, the one allowed to sign in (more: separate with commas; Enter alone skips): " emails || true
if [[ -z $(trim_ws "$emails") ]]; then
    echo "$label: skipped. Later: ops/set-config.sh access"
    exit 3
fi
if ! emails=$(normalize_emails "$emails"); then
    failed "$label" "that is not a list of plain email addresses (letters, digits and . _ % + - only). Nothing saved."
    exit 1
fi

if ! set_app_env_values "TRAILDEN_ACCESS_TEAM_DOMAIN=$domain" "TRAILDEN_ACCESS_AUD=$audience" "TRAILDEN_ALLOWED_EMAILS=$emails"; then
    unset domain audience emails
    failed "$label" "can't write $APP_ENV"
    exit 1
fi
unset domain audience emails
ok "$label saved"

# The app reads app.env when it starts: restart it, then ask it whether it came up.
if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet trailden-web.service; then
    if ! systemctl restart trailden-web.service </dev/null; then
        failed "web app" "restart failed. Codes:"
        unit_codes trailden-web.service
        exit 1
    fi
    if wait_for_web_health "$HEALTH_WAIT"; then
        ok "web app restarted"
    else
        failed "web app" "restarted, but no \"ok\" from 127.0.0.1:$WEB_PORT/healthz in $HEALTH_WAIT s. Codes:"
        unit_codes trailden-web.service
        exit 1
    fi
else
    echo "The web app isn't running, so nothing was restarted. ops/bootstrap.sh starts it."
fi
