#!/usr/bin/env bash
# Replaces the live database with a dump. For a disaster (see "After a disaster" in ops/README.md). Run as root:
#   ops/restore.sh <dump>            asks you to type RESTORE, then replaces the database
#   ops/restore.sh --yes <dump>      no question (update.sh uses this to undo a failed update)
#   ops/restore.sh --db-only ...     only the database: no migrate, no start, no health check (update.sh uses this:
#                                    the packages in the virtualenv may be the wrong release's, and the old release's
#                                    own bootstrap syncs, migrates and starts them afterwards)
#   ops/restore.sh --unlisted <dump> a dump that backup.sh did not make on this machine (see below). Asks you to type
#                                    RESTORE; can't be combined with --yes.
# <dump> is a file, or a name in the backup folder (trailden-20261205T033112Z.dump).
#
# Only a dump that backup.sh made is restored: it has to be in the manifest (/var/lib/trailden-state/backups, which
# only root can write), and the file has to have exactly the size and sha256 recorded then. The backup folder belongs
# to the app user, so any other file in it could have been put there by the app. After a disaster the manifest is gone
# with the container: then, and only then, a person who has checked where the file comes from uses --unlisted.
#
# Steps: take the update lock and the database lock, check the file (without --yes it is also looked at once before
# you are asked, so that a wrong file is refused at once), stop the web app, the worker and the tunnel, drop and
# recreate the database (owned by the app's role), load the dump AS THE APP USER (never as PostgreSQL's superuser: a
# dump can carry any SQL), run migrate (the dump may be older than the code), start the services, check the web app
# answers. The check and the load happen while both locks are held. If loading fails the database is left empty and
# the services stopped: nothing half-restored ever runs. Run it again with the same file once the cause is gone.
#
# Every line printed is safe to paste. Tool output goes to the backup log.
set -euo pipefail
umask 022
here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
start_dir=$PWD  # a dump given as ./name.dump is relative to where this was run, not to /
cd /
# shellcheck source=ops/lib.sh
source "$here/lib.sh"

usage() { echo "Usage: ops/restore.sh [--yes] [--db-only] [--unlisted] <dump file or name>"; exit 2; }
assume_yes=0 db_only=0 unlisted=0 dump=""
for argument in "$@"; do
    case $argument in
        --yes) assume_yes=1 ;;
        --db-only) db_only=1 ;;
        --unlisted) unlisted=1 ;;
        -*) usage ;;
        *) [[ -z $dump ]] || usage; dump=$argument ;;
    esac
done
[[ -n $dump ]] || usage
if ((unlisted && assume_yes)); then
    echo "restore: --unlisted needs a person to type RESTORE, so it can't be used with --yes. Nothing done."
    exit 2
fi
if [[ $dump == */* && $dump != /* ]]; then dump=$start_dir/$dump; fi
[[ -n ${TRAINING_CONF_DIR:-} ]] || require_root

readonly STOP_UNITS=(trailden-web.service trailden-worker.service)
readonly START_UNITS=(trailden-web.service trailden-worker.service)

log() { printf '%s %s\n' "$(utc_now)" "$*" >>"$BACKUP_LOG" 2>/dev/null || true; }

# check_trusted: without --unlisted the dump must be one backup.sh made: a file of the backup folder, named as
# backup.sh names them, listed in the manifest, with the recorded size and sha256 (read as the app user).
check_trusted() {
    local name folder status=0
    name=$(basename -- "$dump")
    folder=$(readlink -f -- "$(dirname -- "$dump")" 2>/dev/null || true)
    if [[ ! $name =~ $RE_BACKUP_NAME || $folder != "$(readlink -f -- "$BACKUP_DIR" 2>/dev/null || true)" ]]; then
        failed "restore" "that isn't a file of $BACKUP_DIR named like a dump of backup.sh. After a disaster, see \"After a disaster\" in ops/README.md (--unlisted)"
        exit 1
    fi
    backup_trust "$name" || status=$?
    case $status in
        0) ;;
        1) failed "restore" "backup.sh did not make that file (it isn't in the manifest). After a disaster, see \"After a disaster\" in ops/README.md (--unlisted)"; exit 1 ;;
        *) failed "restore" "that file is not the one backup.sh made: it has changed, or it isn't a plain file. Nothing was touched"; exit 1 ;;
    esac
}

# check_dump: nothing is touched until the file has proved to be a dump backup.sh made (or, with --unlisted, a
# PostgreSQL dump). Ends the script with a message if it hasn't.
check_dump() {
    if ! as_app test -f "$dump" </dev/null 2>>"$BACKUP_LOG"; then
        failed "restore" "that file isn't there, or the app user can't read it. Nothing was touched"
        exit 1
    fi
    if ((!unlisted)); then check_trusted; fi
    if ! as_app pg_restore --list "$dump" </dev/null >/dev/null 2>>"$BACKUP_LOG"; then
        failed "restore" "that file isn't a PostgreSQL dump, see $BACKUP_LOG"
        exit 1
    fi
}

main() {
    local answer="" tunnel_was_up=0 shown
    BACKUP_LOG=$(choose_log "$BACKUP_LOG")
    # A bare name is looked up in the backup folder.
    if [[ $dump != */* ]]; then dump=$BACKUP_DIR/$dump; fi

    # A first look before a person is asked, so that a wrong file is refused before anybody types. It does not count:
    # the file is in the app user's folder and may change while the question is open or the locks are waited for.
    if ((!assume_yes)); then check_dump; fi

    shown=$(basename -- "$dump")
    [[ $shown =~ $RE_BACKUP_NAME ]] || shown="the file you gave"
    if ((!assume_yes)); then
        if ((unlisted)); then
            printf 'backup.sh did not make %s on this machine, and nothing proves who did. Use it only if you know where it comes from.\n' "$shown"
        fi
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

    # An update (or its check) and a restore must not run side by side; update.sh, which calls this for its rollback, holds
    # that lock already and hands it down (take_lock knows). Then the database lock, always in this order.
    take_lock update "$LOCK_WAIT" || { lock_failure $? "restore: an update or check" "nothing changed"; exit $?; }
    take_lock db "$LOCK_WAIT" || { lock_failure $? "restore: a backup or another restore" "nothing changed"; exit $?; }
    # The check that counts: with both locks held (so no rotation can remove the file now), and the file is loaded
    # below while they are still held. The question was asked before the locks were taken: holding them while a
    # person reads would hold up every backup and update for as long as the question stays open.
    check_dump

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
    as_app_pg psql -Xq -d "$APP_USER" -c ANALYZE </dev/null >>"$BACKUP_LOG" 2>&1 || log "analyze failed"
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
