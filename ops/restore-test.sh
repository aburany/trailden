#!/usr/bin/env bash
# Proves that a backup can really be restored. Run as root; trailden-restore-test.timer does it every month.
#   ops/restore-test.sh           restores the newest nightly dump into a scratch database
#   ops/restore-test.sh --fresh   takes a new dump first (ops/backup.sh), then tests that one
#
# The dump is restored into a scratch database, trailden_restore_test, that is dropped again whatever happens. Then
# every table's row count is compared with the live database, and the lists of applied migrations are compared. The
# live app is never touched. Only table names and numbers are looked at, printed or stored: no row contents. A table
# whose name isn't plain (a-z, 0-9, _) counts as one that differs and is shown only as "odd_name". Of the tables with
# weights, nights and health values (private, below) only that the two differ is said, without the name or a number.
# Only a dump that backup.sh made is tested: it has to be in the manifest with the recorded sha256 (see lib.sh). Dump-like
# files in the folder that are not are left alone and counted (unlisted_files). The dump is loaded, and the tables
# are counted, as the app user, never as PostgreSQL's superuser: what is in a dump or a restored database is the app's.
# Before it starts it checks that the disk of the PostgreSQL data folder has twice the live database's size free.
#
# The tables that change every minute are left out (they would differ by the time the test has finished):
#   procrastinate_*        the job queue (and its worker and event tables)
#   core_workerheartbeat   the worker's heartbeat, written once a minute
# Anything else is compared exactly, so without --fresh a row added since the dump shows up as a mismatch. The timer
# uses --fresh for that reason: the dump is then seconds old.
#
# The result goes to /var/lib/trailden-state/restore-test-result for the status page: ok, count_mismatch,
# restore_failed, no_backup or no_space. Every line printed is safe to paste.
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
# The only shape of psql's line that is believed: a plain table name (as Django and Procrastinate make them) and a
# number. A table name is the app's: it may hold spaces, line ends and escape codes.
readonly RE_COUNT_LINE='^([a-z0-9_]{1,63}) ([0-9]{1,18})$'

# How long reading every listed dump may take, all of them together (check_listed). Tests make it short.
readonly SWEEP_TIMEOUT=${TRAINING_SWEEP_TIMEOUT:-900}

log() { printf '%s %s\n' "$(utc_now)" "$*" >>"$BACKUP_LOG" 2>/dev/null || true; }
UNLISTED=0
LISTED=""

# busy NAME: 0 for the tables that change every minute (see the top of the file).
busy() { [[ $1 == procrastinate_* || $1 == core_workerheartbeat ]]; }

# private NAME: 0 for the tables whose number of rows is nobody's business: what Withings sent, the machine's nights, what
# he typed in on the page "Health". What is printed here gets pasted.
private() { [[ $1 =~ ^training_(healthentry|machinenight|matnight|scaleweight)$ ]]; }

# record OUTCOME TABLES MISMATCHED NAMES MIGRATIONS
record() {
    write_state "$RESTORE_TEST_FILE" "time=$(utc_now)" "outcome=$1" "tables=$2" "mismatched=$3" \
        "mismatched_tables=$4" "migrations=$5" "unlisted_files=$UNLISTED" ||
        echo "restore test: could not write $RESTORE_TEST_FILE"
}

# enough_space: 0 when the disk the PostgreSQL data folder is on has at least twice the live database's size free (the
# scratch copy needs about that much, and a full disk would stop the live database too). 1: not enough. 2: can't tell.
enough_space() {
    local data_dir size free
    data_dir=$(as_postgres psql -XqtA -d postgres -c 'SHOW data_directory' </dev/null 2>>"$BACKUP_LOG") || return 2
    size=$(as_app_pg psql -XqtA -d "$APP_USER" -c 'SELECT pg_database_size(current_database())' </dev/null 2>>"$BACKUP_LOG") || return 2
    free=$(df --output=avail -B1 -- "$data_dir" 2>>"$BACKUP_LOG" | tail -n 1 | tr -dc 0-9) || return 2
    [[ $size =~ ^[0-9]{1,15}$ && $free =~ ^[0-9]{1,18}$ ]] || return 2
    ((free >= 2 * size)) || return 1
}

scratch_cleanup() { drop_database "$SCRATCH" </dev/null >>"$BACKUP_LOG" 2>&1 || true; }

# check_listed: reads every dump the manifest lists (LISTED), the newest first, and says in one line how many no
# longer match their record (a number only, never a name). The test itself only reads the newest one, so a dump
# that was destroyed or replaced later would otherwise only be found the day it is needed. The status page does not
# show this number: it is in this script's output (the journal) and the backup log. Bounded in time as a whole
# (SWEEP_TIMEOUT): what can't be read in that time is counted as not read.
check_listed() {
    local name want got status total=0 changed=0 unread=0 left start=$SECONDS
    while IFS= read -r name; do
        [[ -n $name ]] || continue
        total=$((total + 1))
        left=$((SWEEP_TIMEOUT - (SECONDS - start)))
        if ((left <= 0)); then
            unread=$((unread + 1))
            continue
        fi
        status=0
        want=$(manifest_entry "$name") || want=""
        got=$(backup_fingerprint "$BACKUP_DIR/$name" "$left") || status=$?
        if ((status == 124 || status == 137)); then
            unread=$((unread + 1))
        elif ((status != 0)) || [[ -z $want || $got != "$want" ]]; then
            changed=$((changed + 1))
        fi
    done < <(printf '%s\n' "$LISTED" | LC_ALL=C sort -r)
    ((total > 0)) || return 0
    log "listed dumps: $changed of $total changed, $unread not read in time"
    if ((changed == 0 && unread == 0)); then
        ok "listed dumps ($total read, all match)"
    elif ((unread == 0)); then
        failed "listed dumps" "$changed of $total no longer match their record in the manifest"
    else
        failed "listed dumps" "$changed of $total no longer match their record in the manifest; $unread could not be read in time"
    fi
}

# end_test STATUS: the end of every run that got as far as listing the dumps, once its result is written: the scratch
# copy is dropped (the trap would do that too, but not before the reading below), every listed dump is read
# (check_listed), and the script ends with STATUS, the test's own.
end_test() {
    scratch_cleanup
    check_listed
    exit "$1"
}

# note_count SIDE LINE: one line of psql's row counts, from the live database (SIDE live) or the restored copy
# (scratch), into main's arrays. Only a line of exactly RE_COUNT_LINE's shape is believed. Any other line is one odd
# table on that side; a name that comes twice on one side is odd too (a name with a line end in it can make a line
# that looks like another table's), on both sides. Nothing of an odd line is kept: it is never printed or stored.
note_count() {
    local LC_ALL=C side=$1 line=$2 name
    [[ -n $line ]] || return 0
    if [[ ! $line =~ $RE_COUNT_LINE ]]; then
        if [[ $side == live ]]; then odd_live=$((odd_live + 1)); else odd_scratch=$((odd_scratch + 1)); fi
        return 0
    fi
    name=${BASH_REMATCH[1]}
    if [[ -n ${seen_on[$side/$name]:-} ]]; then
        odd_names[$name]=1
        return 0
    fi
    seen_on[$side/$name]=1
    seen[$name]=1
    if [[ $side == live ]]; then live_rows[$name]=${BASH_REMATCH[2]}; else scratch_rows[$name]=${BASH_REMATCH[2]}; fi
}

main() {
    local newest dump live scratch name line tables=0 bad=0 migrations=same names="" listed unlisted odd i
    local live_migrations scratch_migrations status hidden=0 odd_live=0 odd_scratch=0
    local -A live_rows=() scratch_rows=() seen=() seen_on=() odd_names=()
    local -a mismatches=()
    BACKUP_LOG=$(choose_log "$BACKUP_LOG")

    # A fresh dump first, taken before this test takes its own lock (the dump takes the same one). If it fails, the
    # status page shows that through backup-result, and the newest dump still on disk is tested.
    if ((fresh)); then "$here/backup.sh" || true; fi

    take_lock db "$LOCK_WAIT" || { lock_failure $? "restore test: a backup or restore"; exit $?; }
    # A scratch database left by a test that was killed hard is dropped first of all, holding the lock: before the
    # space check (it takes space itself) and before anything else can end this run. From here on it is dropped
    # again on the way out, whatever happens.
    trap scratch_cleanup EXIT
    scratch_cleanup
    # A folder that can't be listed is a failure, never "no backup".
    if ! listed=$(listed_backups) || ! unlisted=$(unlisted_backups); then
        log "the backup folder could not be listed"
        record restore_failed 0 0 none unknown
        failed "restore test" "can't list the backup folder as the app user"
        exit 1
    fi
    UNLISTED=$(grep -c . <<<"$unlisted" || true)
    LISTED=$listed
    # Only dumps backup.sh made (the manifest lists them), and the newest one has to match its recorded sha256.
    newest=$(newest_backup nightly <<<"$listed")
    [[ -n $newest ]] || newest=$(newest_backup pre-update <<<"$listed")
    if [[ -z $newest ]]; then
        record no_backup 0 0 none unknown
        failed "restore test" "there is no dump in the backup folder that backup.sh made"
        end_test 1
    fi
    status=0
    backup_trust "$newest" || status=$?
    if ((status != 0)); then
        record restore_failed 0 0 none unknown
        failed "restore test" "the newest dump ($newest) is not the file backup.sh made: it has changed, or isn't a plain file"
        end_test 1
    fi
    dump=$BACKUP_DIR/$newest

    status=0
    enough_space || status=$?
    if ((status == 1)); then
        record no_space 0 0 none unknown
        failed "restore test" "not enough free space on the database disk: a copy needs twice the size of the live database"
        end_test 1
    elif ((status != 0)); then
        record restore_failed 0 0 none unknown
        failed "restore test" "can't tell how much space there is, see $BACKUP_LOG"
        end_test 1
    fi

    log "restore test of $newest"
    if ! { create_database "$SCRATCH" "$APP_USER" && restore_dump "$dump" "$SCRATCH"; } </dev/null >>"$BACKUP_LOG" 2>&1; then
        record restore_failed 0 0 none unknown
        failed "restore test" "the newest dump ($newest) did not restore, see $BACKUP_LOG"
        end_test 1
    fi

    if ! live=$(as_app_pg psql -XqtA -d "$APP_USER" -c "$COUNT_SQL" </dev/null 2>>"$BACKUP_LOG") ||
        ! scratch=$(as_app_pg psql -XqtA -d "$SCRATCH" -c "$COUNT_SQL" </dev/null 2>>"$BACKUP_LOG"); then
        record restore_failed 0 0 none unknown
        failed "restore test" "can't count the rows, see $BACKUP_LOG"
        end_test 1
    fi
    while IFS= read -r line; do note_count live "$line"; done <<<"$live"
    while IFS= read -r line; do note_count scratch "$line"; done <<<"$scratch"
    while IFS= read -r name; do
        [[ -n $name ]] || continue
        if busy "$name" || [[ -n ${odd_names[$name]:-} ]]; then continue; fi
        tables=$((tables + 1))
        if [[ ${live_rows[$name]:-missing} != "${scratch_rows[$name]:-missing}" ]]; then
            bad=$((bad + 1))
            if private "$name"; then hidden=$((hidden + 1)); else mismatches+=("$name"); fi
        fi
    done < <(printf '%s\n' "${!seen[@]}" | LC_ALL=C sort)
    # A table whose line could not be read can't be compared: each one counts as a table that differs, "odd_name".
    odd=$((odd_live > odd_scratch ? odd_live : odd_scratch))
    odd=$((odd + ${#odd_names[@]}))
    tables=$((tables + odd))
    bad=$((bad + odd))

    # The applied migrations have to be the same list, not only the same number.
    live_migrations=$(as_app_pg psql -XqtA -d "$APP_USER" -c "$MIGRATIONS_SQL" </dev/null 2>/dev/null || true)
    scratch_migrations=$(as_app_pg psql -XqtA -d "$SCRATCH" -c "$MIGRATIONS_SQL" </dev/null 2>/dev/null || true)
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
    for ((i = 0; i < hidden && count < MAX_NAMES; i++)); do
        names+=${names:+,}private_table
        count=$((count + 1))
    done
    for ((i = 0; i < odd && count < MAX_NAMES; i++)); do
        names+=${names:+,}odd_name
        count=$((count + 1))
    done
    if [[ $bad -eq 0 && $migrations == same ]]; then
        record ok "$tables" 0 none same
        ok "restore test ($newest, $tables tables)"
        end_test 0
    fi
    record count_mismatch "$tables" "$bad" "${names:-none}" "$migrations"
    failed "restore test" "$bad of $tables tables differ from the live database, migrations: $migrations"
    for name in "${mismatches[@]}"; do
        [[ $name =~ ^[a-z0-9_]{1,63}$ ]] || continue
        printf '  table %s: restored %s rows, live %s rows\n' "$name" "${scratch_rows[$name]:-none}" "${live_rows[$name]:-none}"
    done
    if ((hidden == 1)); then
        echo "  1 table of weights, nights or health: the two differ (no name, no number)"
    elif ((hidden > 1)); then
        echo "  $hidden tables of weights, nights or health: the two differ (no name, no number)"
    fi
    if ((odd == 1)); then
        echo "  1 table with a name that is not plain (a-z, 0-9, _): not shown"
    elif ((odd > 1)); then
        echo "  $odd tables with a name that is not plain (a-z, 0-9, _): not shown"
    fi
    echo "If you took no backup just before, run: ops/restore-test.sh --fresh"
    end_test 1
}

# Run it, unless a test has sourced this file.
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main; fi
