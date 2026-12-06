#!/usr/bin/env bash
# Dumps the database to the NAS dataset. Run as root; trailden-backup.timer does it every night.
#   ops/backup.sh                  a nightly dump: trailden-<UTC time>.dump
#   ops/backup.sh --before-update  the dump update.sh takes first: trailden-<UTC time>-pre-update.dump
#
# The dump is made by pg_dump logged in as the app's own database role (not as PostgreSQL's superuser: what is in the
# database is the app's), and the file is written by the app user (the one user known to reach the NAS dataset), as a
# temporary name first and renamed when whole. A new dump is read back completely
# (pg_restore -f /dev/null, as the app user), its size and sha256 are noted, and the dump is entered in the manifest,
# /var/lib/trailden-state/backups (root's own: the app user can't write there). The dump folder belongs to the app
# user, so a file in it proves nothing: only dumps in the manifest, with a sha256 that still matches, are ever restored,
# tested or rotated away (lib.sh). Files in the folder that the manifest doesn't list are never touched; they are
# counted as unlisted_files in the result. After a good dump old ones are rotated away (14 nightly, the newest of each
# of 12 months, 5 pre-update). Secrets are not in a dump: they are in /etc/training. The result goes to
# /var/lib/trailden-state/backup-result for the status page.
#
# update.sh sets TRAINING_BACKUP_NAME_FILE to a file of its own: the name of the dump made is written there, so that
# the update restores exactly this file if it has to roll back.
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
log() { printf '%s %s\n' "$(utc_now)" "$*" >>"$BACKUP_LOG" 2>/dev/null || true; }
cleanup() {
    if [[ -n $partial ]]; then as_app rm -f -- "$partial" || true; fi
}

# finish OUTCOME SIZE_MB MESSAGE: the result file for the status page, then the one line, then the exit code.
finish() {
    local outcome=$1 size=$2 message=$3 kept unlisted
    kept=$(listed_backups | wc -l)
    unlisted=$(unlisted_backups | wc -l)
    write_state "$BACKUP_RESULT_FILE" "time=$(utc_now)" "outcome=$outcome" "kind=$kind" "size_mb=$size" "kept=$kept" \
        "unlisted_files=$unlisted" || echo "backup: could not write $BACKUP_RESULT_FILE"
    if [[ $outcome == ok ]]; then
        ok "backup ($kind, $size MB, $kept kept)"
        return 0
    fi
    failed "backup" "$message"
    return 1
}

# rotate: after a good dump. Only dumps the manifest lists are ever deleted, and only after their sha256 has been checked
# once more; one that no longer matches is left where it is (unlisted from now on). Entries of dumps that are gone are
# dropped from the manifest.
rotate() {
    local doomed name
    local -a dropped=()
    local -A present=()
    while IFS= read -r name; do present[$name]=1; done < <(list_backups)
    while IFS= read -r name; do
        [[ -n ${present[$name]:-} ]] || dropped+=("$name")
    done < <(manifest_names)
    while IFS= read -r doomed; do
        [[ -n $doomed ]] || continue
        if backup_trust "$doomed"; then
            if as_app rm -f -- "$BACKUP_DIR/$doomed" </dev/null >>"$BACKUP_LOG" 2>&1; then
                dropped+=("$doomed")
            else
                log "could not remove an old dump"
            fi
        else
            log "an old dump no longer matches its record: left alone, no longer trusted"
            dropped+=("$doomed")
        fi
    done < <(listed_backups | backup_names_to_delete)
    if ((${#dropped[@]})); then
        manifest_write "$(printf '%s\n' "${dropped[@]}")" "" || log "could not update the manifest after the rotation"
    fi
}

main() {
    local stamp name size fingerprint hash entry
    BACKUP_LOG=$(choose_log "$BACKUP_LOG")
    trap cleanup EXIT
    # One dump, restore or restore test at a time: they would trip over each other's scratch database.
    take_lock db "$LOCK_WAIT" || { lock_failure $? "backup: another backup or restore"; exit $?; }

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
    if ! as_app_pg pg_dump --format=custom --dbname="$APP_USER" </dev/null 2>>"$BACKUP_LOG" |
        as_app_stdin sh -c 'cat >"$1"' _ "$partial" 2>>"$BACKUP_LOG"; then
        finish dump_failed 0 "pg_dump didn't finish, see $BACKUP_LOG"
        return 1
    fi
    # Only a whole archive is kept: all of it has to read back (pg_restore reads every block of the file and
    # writes the script it would run to nowhere; the table of contents alone would not notice a cut-short file).
    if ! as_app pg_restore -f /dev/null -- "$partial" </dev/null >/dev/null 2>>"$BACKUP_LOG"; then
        finish dump_failed 0 "the new dump can't be read back, see $BACKUP_LOG"
        return 1
    fi
    # The size and the sha256 of the file as it is now, read as the app user.
    if ! fingerprint=$(backup_fingerprint "$partial") || [[ ! $fingerprint =~ ^([0-9]{1,15})\ ([0-9a-f]{64})$ ]]; then
        finish write_failed 0 "can't read the new dump to note its sha256, see $BACKUP_LOG"
        return 1
    fi
    size=${BASH_REMATCH[1]}
    hash=${BASH_REMATCH[2]}
    # Everything that touches the dataset is done by the app user: root may not see into it. "mv -n" says nothing when it
    # moved nothing, so the old name must be gone afterwards.
    if ! as_app chmod 640 -- "$partial" </dev/null >>"$BACKUP_LOG" 2>&1 ||
        ! as_app mv -T -n -- "$partial" "$BACKUP_DIR/$name" </dev/null >>"$BACKUP_LOG" 2>&1 ||
        as_app test -e "$partial"; then
        finish write_failed 0 "can't put the new dump in place, see $BACKUP_LOG"
        return 1
    fi
    partial=""
    # The dump counts as a backup only from here on: it is in the manifest, which only root can write.
    entry="$name $size $hash $kind $(utc_now)"
    if ! manifest_write "" "$entry"; then
        as_app rm -f -- "$BACKUP_DIR/$name" </dev/null >>"$BACKUP_LOG" 2>&1 || true
        finish write_failed 0 "can't write the manifest $BACKUP_MANIFEST"
        return 1
    fi
    if [[ -n ${TRAINING_BACKUP_NAME_FILE:-} ]]; then
        printf '%s\n' "$name" >"$TRAINING_BACKUP_NAME_FILE" 2>/dev/null || log "could not note the name of the dump"
    fi
    size=$(((size + 1048575) / 1048576))

    # Rotation runs only after a good dump, so a failing night never shrinks the stock.
    rotate
    log "dump done ($kind)"
    finish ok "$size" ""
}

# Run it, unless a test has sourced this file.
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
