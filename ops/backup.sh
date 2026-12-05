#!/usr/bin/env bash
# Dumps the database to the NAS dataset. Run as root; trailden-backup.timer does it every night.
#   ops/backup.sh                  a nightly dump: trailden-<UTC time>.dump
#   ops/backup.sh --before-update  the dump update.sh takes first: trailden-<UTC time>-pre-update.dump
#
# The dump is made by PostgreSQL's own superuser, but the file is written by the app user (the one user known to
# reach the NAS dataset), as a temporary name first and renamed when whole. Then old dumps are rotated away (the
# rule is in lib.sh: 14 nightly, the newest of each of 12 months, 5 pre-update). Secrets are not in a dump: they
# are in /etc/training. The result goes to /var/lib/training/backup-result for the status page.
#
# Every line printed is safe to paste: numbers and fixed words. Tool output goes to the backup log.
set -euo pipefail
umask 022
here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
cd /
# shellcheck source=ops/lib.sh
source "$here/lib.sh"

kind=nightly suffix=""
case ${1:-} in
    "") ;;
    --before-update) kind=pre-update suffix=-pre-update ;;
    *) echo "Usage: ops/backup.sh [--before-update]"; exit 2 ;;
esac
[[ $# -le 1 ]] || { echo "Usage: ops/backup.sh [--before-update]"; exit 2; }
[[ -n ${TRAINING_CONF_DIR:-} ]] || require_root

partial=""
log() { printf '%s %s\n' "$(utc_now)" "$*" >>"$BACKUP_LOG"; }
cleanup() {
    if [[ -n $partial ]]; then as_app rm -f -- "$partial" || true; fi
}

count_kept() { list_backups | wc -l; }

# finish OUTCOME SIZE_MB MESSAGE: the result file for the status page, then the one line, then the exit code.
finish() {
    local outcome=$1 size=$2 message=$3 kept
    kept=$(count_kept)
    write_state "$BACKUP_RESULT_FILE" "time=$(utc_now)" "outcome=$outcome" "kind=$kind" "size_mb=$size" "kept=$kept" ||
        echo "backup: could not write $BACKUP_RESULT_FILE"
    if [[ $outcome == ok ]]; then
        ok "backup ($kind, $size MB, $kept kept)"
        return 0
    fi
    failed "backup" "$message"
    return 1
}

main() {
    local stamp name size doomed
    touch "$BACKUP_LOG" && chmod 600 "$BACKUP_LOG"
    trap cleanup EXIT
    # One dump, restore or restore test at a time: they would trip over each other's scratch database.
    if ! take_lock db "$LOCK_WAIT"; then
        echo "backup: another backup or restore is running, nothing done"
        exit 75
    fi

    as_app install -d -m 750 -- "$BACKUP_DIR" </dev/null >>"$BACKUP_LOG" 2>&1 ||
        { finish write_failed 0 "can't make the backup folder as the app user"; return 1; }
    as_app chmod 750 -- "$BACKUP_DIR" </dev/null >>"$BACKUP_LOG" 2>&1 || true
    # Holding the lock, any ".partial" file is left over from a dump that was cut short.
    as_app find "$BACKUP_DIR" -maxdepth 1 -name '.partial.*' -type f -delete </dev/null >>"$BACKUP_LOG" 2>&1 || true

    stamp=$(date -u +%Y%m%dT%H%M%SZ)
    name=trailden-$stamp$suffix.dump
    if as_app test -e "$BACKUP_DIR/$name"; then
        # A second dump of the same kind in the same second: wait it out rather than replace the first.
        sleep 1
        stamp=$(date -u +%Y%m%dT%H%M%SZ)
        name=trailden-$stamp$suffix.dump
    fi
    partial=$(as_app mktemp "$BACKUP_DIR/.partial.XXXXXX" </dev/null 2>>"$BACKUP_LOG") ||
        { partial=""; finish write_failed 0 "can't create a file in the backup folder as the app user"; return 1; }

    log "dump $kind"
    # shellcheck disable=SC2016  # the $1 is for the inner sh: it is the file name, passed as an argument
    if ! as_postgres pg_dump --format=custom --dbname="$APP_USER" </dev/null 2>>"$BACKUP_LOG" |
        as_app sh -c 'cat >"$1"' _ "$partial" 2>>"$BACKUP_LOG"; then
        finish dump_failed 0 "pg_dump didn't finish, see $BACKUP_LOG"
        return 1
    fi
    # Only a whole archive is kept: its table of contents has to read back.
    if ! as_app pg_restore --list "$partial" </dev/null >/dev/null 2>>"$BACKUP_LOG"; then
        finish dump_failed 0 "the new dump can't be read back, see $BACKUP_LOG"
        return 1
    fi
    # Everything that touches the dataset is done by the app user: root may not see into it. "mv -n" says nothing when it
    # moved nothing, so the old name must be gone afterwards.
    if ! as_app chmod 640 -- "$partial" </dev/null >>"$BACKUP_LOG" 2>&1 ||
        ! as_app mv -T -n -- "$partial" "$BACKUP_DIR/$name" </dev/null >>"$BACKUP_LOG" 2>&1 ||
        as_app test -e "$partial"; then
        finish write_failed 0 "can't put the new dump in place, see $BACKUP_LOG"
        return 1
    fi
    partial=""
    size=$(as_app stat -c %s -- "$BACKUP_DIR/$name") || size=0
    size=$(((size + 1048575) / 1048576))

    # Rotation runs only after a good dump, so a failing night never shrinks the stock.
    while IFS= read -r doomed; do
        [[ -n $doomed ]] || continue
        as_app rm -f -- "$BACKUP_DIR/$doomed" </dev/null >>"$BACKUP_LOG" 2>&1 || log "could not remove an old dump"
    done < <(list_backups | backup_names_to_delete)
    log "dump done ($kind)"
    finish ok "$size" ""
}

# Run it, unless a test has sourced this file.
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
