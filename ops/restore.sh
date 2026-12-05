#!/usr/bin/env bash
# Replaces the live database with a dump. For a disaster (see "After a disaster" in ops/README.md). Run as root:
#   ops/restore.sh <dump>            asks you to type RESTORE, then replaces the database
#   ops/restore.sh --yes <dump>      no question (update.sh uses this to undo a failed update)
#   ops/restore.sh --db-only ...     only the database: no migrate, no start, no health check (update.sh uses this:
#                                    the packages in the virtualenv may be the wrong release's, and the old release's
#                                    own bootstrap syncs, migrates and starts them afterwards)
# <dump> is a file, or a name in the backup folder (trailden-20261205T033112Z.dump).
#
# Steps: check the file is a real dump, stop the web app, the worker and the tunnel, drop and recreate the database
# (owned by the app's role), load the dump, run migrate (the dump may be older than the code), start the services,
# check the web app answers. If loading fails the database is left empty and the services stopped: nothing
# half-restored ever runs. Run it again with the same file once the cause is gone.
#
# Every line printed is safe to paste. Tool output goes to the backup log.
set -euo pipefail
umask 022
here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
start_dir=$PWD  # a dump given as ./name.dump is relative to where this was run, not to /
cd /
# shellcheck source=ops/lib.sh
source "$here/lib.sh"

usage() { echo "Usage: ops/restore.sh [--yes] [--db-only] <dump file or name>"; exit 2; }
assume_yes=0 db_only=0 dump=""
for argument in "$@"; do
    case $argument in
        --yes) assume_yes=1 ;;
        --db-only) db_only=1 ;;
        -*) usage ;;
        *) [[ -z $dump ]] || usage; dump=$argument ;;
    esac
done
[[ -n $dump ]] || usage
if [[ $dump == */* && $dump != /* ]]; then dump=$start_dir/$dump; fi
[[ -n ${TRAINING_CONF_DIR:-} ]] || require_root

readonly STOP_UNITS=(trailden-web.service trailden-worker.service)
readonly START_UNITS=(trailden-web.service trailden-worker.service)

log() { printf '%s %s\n' "$(utc_now)" "$*" >>"$BACKUP_LOG"; }

main() {
    local answer="" tunnel_was_up=0 shown
    # A bare name is looked up in the backup folder.
    if [[ $dump != */* ]]; then dump=$BACKUP_DIR/$dump; fi
    touch "$BACKUP_LOG" && chmod 600 "$BACKUP_LOG"

    # Nothing is touched until the file has proved to be a PostgreSQL dump.
    if ! as_app test -f "$dump" </dev/null 2>>"$BACKUP_LOG"; then
        failed "restore" "that file isn't there, or the app user can't read it"
        exit 1
    fi
    if ! as_app pg_restore --list "$dump" </dev/null >/dev/null 2>>"$BACKUP_LOG"; then
        failed "restore" "that file isn't a PostgreSQL dump, see $BACKUP_LOG"
        exit 1
    fi

    shown=$(basename -- "$dump")
    [[ $shown =~ $RE_BACKUP_NAME ]] || shown="the file you gave"
    if ((!assume_yes)); then
        printf 'This REPLACES the live database with %s. Everything saved since then is lost.\n' "$shown"
        printf 'The web app, the worker and the tunnel are stopped meanwhile.\n'
        printf 'Type RESTORE to replace the live database, anything else cancels: '
        IFS= read -r answer || true  # exactly what was typed: no trimming
        echo
        if [[ $answer != RESTORE ]]; then
            echo "restore: not confirmed, nothing changed"
            exit 1
        fi
    fi

    if ! take_lock db "$LOCK_WAIT"; then
        echo "restore: a backup or another restore is running, nothing changed"
        exit 75
    fi

    log "restore from $shown"
    if systemctl is-active --quiet trailden-tunnel.service; then tunnel_was_up=1; fi
    if ! { systemctl stop "${STOP_UNITS[@]}" && { ((!tunnel_was_up)) || systemctl stop trailden-tunnel.service; }; } \
        </dev/null >>"$BACKUP_LOG" 2>&1; then
        failed "restore" "can't stop the services, see $BACKUP_LOG"
        exit 1
    fi
    if ! { drop_database "$APP_USER" && create_database "$APP_USER" "$APP_USER"; } </dev/null >>"$BACKUP_LOG" 2>&1; then
        failed "restore" "can't recreate the database. The services stay stopped. See $BACKUP_LOG"
        exit 1
    fi
    if ! restore_dump "$dump" "$APP_USER" </dev/null >>"$BACKUP_LOG" 2>&1; then
        failed "restore" "the dump didn't load. The database is empty and the services stay stopped. Run this again once the cause is gone (see $BACKUP_LOG)"
        exit 1
    fi
    # Fresh tables have no statistics yet; a failure here is not worth stopping for.
    as_postgres psql -Xq -d "$APP_USER" -c ANALYZE </dev/null >>"$BACKUP_LOG" 2>&1 || log "analyze failed"
    if ((db_only)); then
        ok "restore (database only)"
        return 0
    fi

    # The dump may be older than the code: migrate brings the tables up to date.
    if ! "$here/manage.sh" migrate --noinput </dev/null >>"$BACKUP_LOG" 2>&1; then
        failed "restore" "the dump loaded, but migrate didn't finish. The services stay stopped. See $BACKUP_LOG"
        exit 1
    fi
    if ! systemctl start "${START_UNITS[@]}" </dev/null >>"$BACKUP_LOG" 2>&1; then
        failed "restore" "can't start the services. Codes:"
        unit_codes "${START_UNITS[@]}"
        exit 1
    fi
    if ((tunnel_was_up)); then
        systemctl start trailden-tunnel.service </dev/null >>"$BACKUP_LOG" 2>&1 ||
            { failed "restore" "the tunnel didn't start. Codes:"; unit_codes trailden-tunnel.service; exit 1; }
    fi
    if ! wait_for_web_health "$HEALTH_WAIT"; then
        failed "restore" "no \"ok\" from 127.0.0.1:$WEB_PORT/healthz in $HEALTH_WAIT s. Codes:"
        unit_codes "${START_UNITS[@]}"
        exit 1
    fi
    log "restore done"
    ok "restore"
}

# Run it, unless a test has sourced this file.
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main; fi
