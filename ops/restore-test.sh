#!/usr/bin/env bash
# Proves that a backup can really be restored. Run as root; trailden-restore-test.timer does it every month.
#   ops/restore-test.sh           restores the newest nightly dump into a scratch database
#   ops/restore-test.sh --fresh   takes a new dump first (ops/backup.sh), then tests that one
#
# The dump is restored into a scratch database, trailden_restore_test, that is dropped again whatever happens. Then
# every table's row count is compared with the live database, and the lists of applied migrations are compared. The
# live app is never touched. Only table names and numbers are looked at, printed or stored: no row contents.
#
# The tables that change every minute are left out (they would differ by the time the test has finished):
#   procrastinate_*        the job queue (and its worker and event tables)
#   core_workerheartbeat   the worker's heartbeat, written once a minute
# Anything else is compared exactly, so without --fresh a row added since the dump shows up as a mismatch. The timer
# uses --fresh for that reason: the dump is then seconds old.
#
# The result goes to /var/lib/training/restore-test-result for the status page: ok, count_mismatch, restore_failed
# or no_backup. Every line printed is safe to paste.
set -euo pipefail
umask 022
here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
cd /
# shellcheck source=ops/lib.sh
source "$here/lib.sh"

fresh=0
case ${1:-} in
    "") ;;
    --fresh) fresh=1 ;;
    *) echo "Usage: ops/restore-test.sh [--fresh]"; exit 2 ;;
esac
[[ $# -le 1 ]] || { echo "Usage: ops/restore-test.sh [--fresh]"; exit 2; }
[[ -n ${TRAINING_CONF_DIR:-} ]] || require_root

readonly SCRATCH=trailden_restore_test
# One line per table: "<name> <rows>". query_to_xml counts each table without building SQL in the shell.
readonly COUNT_SQL="SELECT table_name || ' ' || (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I.%I', table_schema, table_name), false, true, '')))[1]::text FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name"
readonly MIGRATIONS_SQL="SELECT app || ' ' || name FROM django_migrations ORDER BY (app || ' ' || name) COLLATE \"C\""
readonly MAX_NAMES=20

log() { printf '%s %s\n' "$(utc_now)" "$*" >>"$BACKUP_LOG"; }

# busy NAME: 0 for the tables that change every minute (see the top of the file).
busy() { [[ $1 == procrastinate_* || $1 == core_workerheartbeat ]]; }

# record OUTCOME TABLES MISMATCHED NAMES MIGRATIONS
record() {
    write_state "$RESTORE_TEST_FILE" "time=$(utc_now)" "outcome=$1" "tables=$2" "mismatched=$3" \
        "mismatched_tables=$4" "migrations=$5" || echo "restore test: could not write $RESTORE_TEST_FILE"
}

scratch_cleanup() { drop_database "$SCRATCH" </dev/null >>"$BACKUP_LOG" 2>&1 || true; }

main() {
    local newest dump live scratch name rows_a rows_b tables=0 bad=0 migrations=same names=""
    local live_migrations scratch_migrations
    local -A live_rows=() scratch_rows=() seen=()
    local -a mismatches=()
    touch "$BACKUP_LOG" && chmod 600 "$BACKUP_LOG"

    # A fresh dump first, taken before this test takes its own lock (the dump takes the same one). If it fails, the
    # status page shows that through backup-result, and the newest dump still on disk is tested.
    if ((fresh)); then "$here/backup.sh" || true; fi

    if ! take_lock db "$LOCK_WAIT"; then
        echo "restore test: a backup or restore is running, nothing done"
        exit 75
    fi
    newest=$(list_backups | newest_backup nightly)
    [[ -n $newest ]] || newest=$(list_backups | newest_backup pre-update)
    if [[ -z $newest ]]; then
        record no_backup 0 0 none unknown
        failed "restore test" "there is no dump in the backup folder"
        exit 1
    fi
    dump=$BACKUP_DIR/$newest

    trap scratch_cleanup EXIT
    log "restore test of $newest"
    scratch_cleanup
    if ! { create_database "$SCRATCH" "$APP_USER" && restore_dump "$dump" "$SCRATCH"; } </dev/null >>"$BACKUP_LOG" 2>&1; then
        record restore_failed 0 0 none unknown
        failed "restore test" "the newest dump ($newest) did not restore, see $BACKUP_LOG"
        exit 1
    fi

    if ! live=$(as_postgres psql -XqtA -d "$APP_USER" -c "$COUNT_SQL" </dev/null 2>>"$BACKUP_LOG") ||
        ! scratch=$(as_postgres psql -XqtA -d "$SCRATCH" -c "$COUNT_SQL" </dev/null 2>>"$BACKUP_LOG"); then
        record restore_failed 0 0 none unknown
        failed "restore test" "can't count the rows, see $BACKUP_LOG"
        exit 1
    fi
    while read -r name rows_a; do
        [[ -n $name ]] || continue
        live_rows[$name]=$rows_a
        seen[$name]=1
    done <<<"$live"
    while read -r name rows_b; do
        [[ -n $name ]] || continue
        scratch_rows[$name]=$rows_b
        seen[$name]=1
    done <<<"$scratch"
    while IFS= read -r name; do
        [[ -n $name ]] || continue
        if busy "$name"; then continue; fi
        tables=$((tables + 1))
        if [[ ${live_rows[$name]:-missing} != "${scratch_rows[$name]:-missing}" ]]; then
            bad=$((bad + 1))
            mismatches+=("$name")
        fi
    done < <(printf '%s\n' "${!seen[@]}" | LC_ALL=C sort)

    # The applied migrations have to be the same list, not only the same number.
    live_migrations=$(as_postgres psql -XqtA -d "$APP_USER" -c "$MIGRATIONS_SQL" </dev/null 2>/dev/null || true)
    scratch_migrations=$(as_postgres psql -XqtA -d "$SCRATCH" -c "$MIGRATIONS_SQL" </dev/null 2>/dev/null || true)
    if [[ -z $scratch_migrations || -z $live_migrations ]]; then
        migrations=unknown
    elif [[ $live_migrations == "$scratch_migrations" ]]; then
        migrations=same
    else
        migrations=differ
    fi

    # Names go into the result file and the screen: only plain table names are ever written.
    local count=0
    for name in "${mismatches[@]}"; do
        if ((count >= MAX_NAMES)); then break; fi
        [[ $name =~ ^[a-z0-9_]{1,63}$ ]] || name=odd_name
        names+=${names:+,}$name
        count=$((count + 1))
    done
    if [[ $bad -eq 0 && $migrations == same ]]; then
        record ok "$tables" 0 none same
        ok "restore test ($newest, $tables tables)"
        return 0
    fi
    record count_mismatch "$tables" "$bad" "${names:-none}" "$migrations"
    failed "restore test" "$bad of $tables tables differ from the live database, migrations: $migrations"
    for name in "${mismatches[@]}"; do
        [[ $name =~ ^[a-z0-9_]{1,63}$ ]] || continue
        printf '  table %s: restored %s rows, live %s rows\n' "$name" "${scratch_rows[$name]:-none}" "${live_rows[$name]:-none}"
    done
    echo "If you took no backup just before, run: ops/restore-test.sh --fresh"
    return 1
}

# Run it, unless a test has sourced this file.
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main; fi
