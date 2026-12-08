#!/usr/bin/env bash
# Looks for a newer release of the app, and updates to one. Root only.
#   ops/update.sh --check          fetch the tags, note the newest release (the daily timer does this)
#   ops/update.sh vN.N.N           update to that release (any tag that exists; by hand)
#   ops/update.sh --from-request   what trailden-update.service runs when the status page's button wrote a request
#
# The web app can't run root code. Its buttons only write one line into /var/lib/training/update-request, "check"
# or "update vN.N.N"; trailden-update.path notices the file and starts this script, which is the only thing that
# acts on it. That file is input from a less privileged user: it is read (at most 64 bytes, only if it is a plain
# file, opened without blocking, so a pipe planted there can't hang root) and DELETED before anything else can fail
# or wait, and only two exact shapes are accepted. An update request must name the newest release root's own fetch
# finds, and it must be newer than the one running.
#
# An update request from the page is refused, and nothing is done, while update-result says rollback_failed: see
# run_update.
#
# An update: fetch, take a pre-update dump (ops/backup.sh --before-update, which says which file it made), check the new
# tag out, run ITS bootstrap.sh --non-interactive. If that fails the old commit is checked out again, that very dump is
# restored when the migrations changed, can't be compared, or the bootstrap was cut off by its time limit (then
# the unit its migrate runs in is stopped first), and the OLD bootstrap runs: the virtualenv, the database and the
# services end up as they were. A bootstrap that only failed in its optional steps (the recompute, the tunnel) is
# not a failed update: the outcome is updated_with_warning. The outcome goes to /var/lib/trailden-state/update-result
# for the status page, as fixed words only; the detail goes to /var/log/training-update.log (root only).
#
# Everything printed is fixed words and release tags: safe to paste. Every line is inside a function, and main is
# the last thing in the file: the checkout this script lives in is replaced while it runs.
set -euo pipefail
umask 022
here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
cd /
# shellcheck source=ops/lib.sh
source "$here/lib.sh"

# Tests point this at a temporary file; on the NAS it is always /var/log/training-update.log. Not readonly: main points
# it at /dev/null when nothing can be written to it (a full log must never stop an update or its rollback).
UPDATE_LOG=${TRAINING_UPDATE_LOG:-/var/log/training-update.log}
readonly RE_TAG=$RE_RELEASE_TAG
readonly RE_UPDATE_REQUEST='^update (v[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9})$'
readonly RE_PRE_UPDATE_NAME='^trailden-[0-9]{8}T[0-9]{6}Z-pre-update\.dump$'
readonly REQUEST_MAX_BYTES=64
# Every step that can hang has a bound, so that a hang becomes a failure the rollback can handle instead of a kill by
# the unit's own timeout (trailden-update.service, 7200 s: more than all of these, twice over, can take).
readonly FETCH_TIMEOUT=${TRAINING_FETCH_TIMEOUT:-120}
readonly BOOTSTRAP_TIMEOUT=${TRAINING_BOOTSTRAP_TIMEOUT:-900}  # bootstrap.sh: apt, uv sync, migrate, restart, health
readonly DATABASE_TIMEOUT=${TRAINING_DATABASE_TIMEOUT:-1800}   # backup.sh and restore.sh: dump and load
readonly KILL_AFTER=${TRAINING_KILL_AFTER:-30}                  # a step that ignores the first signal is killed
# After a bounded step has ended: how long run_bounded waits for the last of its output to reach the log.
readonly OUTPUT_WAIT=${TRAINING_OUTPUT_WAIT:-5}
# "systemctl stop" of the migrate unit: systemd gives a unit 90 s to end before it kills it.
readonly UNIT_STOP_TIMEOUT=${TRAINING_UNIT_STOP_TIMEOUT:-120}
readonly MIGRATIONS_SQL="SELECT app || ' ' || name FROM django_migrations ORDER BY (app || ' ' || name) COLLATE \"C\""

# Set while an update runs; the result file and the rollback read them.
FROM=unknown
TO=none
FROM_REV=""
MIGRATIONS_BEFORE=unreadable
PRE_UPDATE_DUMP=""
# 1 when the new release's bootstrap did not end by itself (its time limit, a kill): nobody knows then how far its
# "migrate" got, and the rollback restores the dump whatever the list of applied migrations says.
BOOTSTRAP_CUT_OFF=0
REQUEST_KIND=bad
REQUEST_TAG=""
FETCH_PROBLEM=""
# 1 while this run only answers a request and has changed nothing yet (see record_is_kept).
REQUEST_ANSWER=0

# A log that can't be written to is no reason to stop: the update, and above all its rollback, go on.
log() { printf '%s %s\n' "$(utc_now)" "$*" >>"$UPDATE_LOG" 2>/dev/null || true; }
usage() { echo "Usage: ops/update.sh --check | vN.N.N | --from-request"; exit 2; }
refuse_to_run() { echo "update: $1, nothing done"; exit 2; }

# The one place a git command is built: the checkout, and never a prompt.
in_code() { GIT_TERMINAL_PROMPT=0 git -C "$CODE_DIR" "$@"; }

# This script changes the checkout it runs from. It must be the deployed one: never a development copy.
guard_code_dir() {
    local own code
    own=$(readlink -f "$here/..")
    code=$(readlink -f "$CODE_DIR" 2>/dev/null || true)
    if [[ -z ${TRAINING_CODE_DIR:-} ]]; then
        [[ $own == "$OPT_DIR/app" ]] || refuse_to_run "this checkout isn't $OPT_DIR/app"
    elif [[ $code == "$own" && $code != "$OPT_DIR/app" ]]; then
        refuse_to_run "TRAINING_CODE_DIR is the checkout this script runs from"
    fi
    in_code rev-parse --git-dir >/dev/null 2>&1 || refuse_to_run "$CODE_DIR isn't a git checkout"
}

# The release tag the checkout is exactly on, or "unknown".
current_release() {
    local tag
    tag=$(release_tag "$CODE_DIR")
    if [[ $tag =~ $RE_TAG ]]; then printf '%s' "$tag"; else printf unknown; fi
}

# --- the request ---------------------------------------------------------------------------------------------

# take_request: read what the web app left, and delete it, before anything that can fail or wait. Sets REQUEST_KIND
# (check, update or bad) and REQUEST_TAG. A file that is a link, a folder, a pipe, too big or not plain text is "bad", and
# is removed too: a request left in place would start this service again and again. It is read by read_bounded (lib.sh):
# opened without blocking and without following a link, a plain file only, at most 64 bytes, under a time limit.
take_request() {
    local LC_ALL=C raw=""
    REQUEST_KIND=bad
    REQUEST_TAG=""
    if [[ -f $UPDATE_REQUEST_FILE && ! -L $UPDATE_REQUEST_FILE ]]; then
        # read_bounded adds an "x" after the very last byte: only one line end, at the very end, is allowed.
        if raw=$(read_bounded "$UPDATE_REQUEST_FILE" "$REQUEST_MAX_BYTES"); then
            raw=${raw%x}
            raw=${raw%$'\n'}
        else
            raw=""
        fi
    fi
    rm -rf --one-file-system -- "$UPDATE_REQUEST_FILE" || log "could not remove the request"
    if [[ $raw == check ]]; then
        REQUEST_KIND=check
    elif [[ $raw =~ $RE_UPDATE_REQUEST ]]; then
        REQUEST_KIND=update
        REQUEST_TAG=${BASH_REMATCH[1]}
    fi
}

# --- the result files ----------------------------------------------------------------------------------------

# record_is_kept OUTCOME: whether the result file must stay as it is instead of being replaced by OUTCOME. The file is
# the only record of an update that failed, and what is in the request file is up to the app user: a junk line, a
# press that meets the lock, or "update" with a release that gets refused would each replace the record, and
# "rollback_failed" (the one outcome the status report counts as a problem) would be gone with one write. So while
# this run only answers a request and has changed nothing (REQUEST_ANSWER):
#   - a failed rollback (rollback_failed, also one recorded for an update that was cut off) is replaced by nothing;
#   - a plain rollback (rolled_back: not a problem, the old release runs) is not replaced by "busy" or
#     "bad_request"; an update request that is refused does replace it, or the button would seem to do nothing.
# An update that really starts (run_update, from the checkout on) and every run by hand write as always: that is
# also how root clears the record. (On top of rollback_failed an update request never gets that far: run_update refuses
# it first, see there.)
record_is_kept() {
    ((REQUEST_ANSWER)) || return 1
    case $(result_value outcome) in
        rollback_failed) return 0 ;;
        rolled_back) [[ $1 == busy || $1 == bad_request ]] ;;
        *) return 1 ;;
    esac
}

# write_result OUTCOME STEP RESTORED: update-result. FROM and TO are tags or fixed words, never anything else.
write_result() {
    if record_is_kept "$1"; then
        log "result '$1' (step '$2') not recorded: the record of the update that failed is kept"
        return 0
    fi
    write_state "$UPDATE_RESULT_FILE" "time=$(utc_now)" "from=$FROM" "to=$TO" "outcome=$1" "step=$2" "restored=$3" ||
        echo "update: could not write $UPDATE_RESULT_FILE"
}

# result_value KEY: what the result file says for KEY right now, or nothing. The file is root's own (only root
# can write its folder), and each caller still checks the value against the few shapes it may have.
result_value() {
    local line
    [[ -f $UPDATE_RESULT_FILE && ! -L $UPDATE_RESULT_FILE ]] || return 0
    line=$(grep -m1 -- "^$1=" "$UPDATE_RESULT_FILE" 2>/dev/null) || return 0
    printf '%s' "${line#*=}"
}

# note_cut_off: called once this run holds the update lock, so no update is running now. A result that still says
# "running" then is of an update that never ended: the container was restarted, the unit was stopped, or it was
# killed (for memory, or by the unit's own time limit). update.sh has no way to roll back from that, so nothing
# was. It is recorded at once as the one outcome the status report counts as a problem, rollback_failed, with
# the step "none" (no step of a rollback failed: there was no rollback), and with the releases the cut-off update
# named. Without this the page says "running" for two hours and then nothing at all.
note_cut_off() {
    local from to
    [[ $(result_value outcome) == running ]] || return 0
    from=$(result_value from)
    to=$(result_value to)
    [[ $from =~ $RE_TAG ]] || from=unknown
    [[ $to =~ $RE_TAG ]] || to=none
    log "the last update ($from -> $to) was cut off before it ended: recorded as rollback_failed"
    FROM=$from
    TO=$to
    write_result rollback_failed none no
    FROM=unknown
    TO=none
    failed "update" "the last update, $from to $to, was cut off before it ended, and nothing was rolled back. See \"If an update was cut off\" in ops/README.md"
}

# note_busy: a request that found another update or check running. A running update keeps its own result.
note_busy() {
    local now_running=0
    if [[ -f $UPDATE_RESULT_FILE && ! -L $UPDATE_RESULT_FILE ]] && grep -qx 'outcome=running' -- "$UPDATE_RESULT_FILE"; then
        now_running=1
    fi
    if ((now_running)); then return 0; fi
    FROM=$(current_release)
    TO=none
    if [[ $REQUEST_KIND == update ]]; then TO=$REQUEST_TAG; fi
    write_result busy lock no
}

# log_sink: copies what it reads into the update log, and goes on reading whatever happens to the log. It is what
# stands between a bounded step and the log file: the scripts update.sh starts (restore.sh, bootstrap.sh, backup.sh)
# run under "set -e" and print lines, so if their output were the file itself, the first line that can't be written
# (the disk filled up during the update; choose_log only looked at the start) would end them, in the middle of
# a rollback. Writing into this never fails. It keeps nothing of this script's: no lock descriptor (it may outlive
# the script by a moment), no terminal. Only ever run as a process of its own, as run_bounded does (it closes the
# descriptors of the process it runs in: a subshell inside it would leave them open in the process around it).
# It ends when its input ends, and by nothing else: the step runs in a process group of its own ("timeout" makes
# one), so Ctrl-C or the hang-up of a dropped ssh at a run by hand never reach a restore or a setup. This is in
# update.sh's group. If one of those signals ended it, the step's next printed line would end the step.
log_sink() {
    local fd
    trap '' INT QUIT HUP TERM
    exec >/dev/null 2>&1
    for fd in /proc/self/fd/*; do
        fd=${fd##*/}
        if [[ $fd =~ ^[0-9]+$ ]] && ((fd > 2)); then exec {fd}>&-; fi
    done
    cat >>"$UPDATE_LOG" || cat >/dev/null || true
}

# run_bounded SECONDS COMMAND...: the command, its output into the update log (through log_sink), killed (with
# everything it started) when it takes longer than SECONDS: that is a failure (timeout says 124), like any other.
# Returns the status "timeout" gives. The sink ends when the command and all it started have closed their output;
# that is waited for, so that the log keeps its order, but only for OUTPUT_WAIT seconds: something the step left
# behind with its output still open must not hold up an update or a rollback.
run_bounded() {
    local seconds=$1 status=0 sink tries
    shift
    { timeout --kill-after="$KILL_AFTER" "$seconds" "$@" </dev/null || status=$?; } > >(log_sink) 2>&1
    sink=$!
    for ((tries = 0; tries < OUTPUT_WAIT * 20; tries++)); do
        kill -0 "$sink" 2>/dev/null || break
        sleep 0.05
    done
    return "$status"
}

# cut_off STATUS: whether a bounded step was ended from outside instead of ending by itself: by its time limit
# (timeout says 124, or 137 when it had to kill), or by any other signal (128 + the signal's number).
cut_off() { (($1 == 124 || $1 > 128)); }

# stop_migrate: after a bootstrap that was cut off. Its "migrate" runs as a unit of its own (ops/manage.sh hands it
# to systemd-run), and the time limit only ended the scripts that waited for it: a long migration would go on, and
# finish, after the rollback has looked at the database. Stop that unit and wait until it is down ("systemctl stop"
# comes back when it is). 0 when the unit is down, or was never there (then the stop fails, which is fine: only
# the state asked for afterwards counts); 1 when that can't be told.
stop_migrate() {
    local state
    log "stopping $MIGRATE_UNIT.service, in case the bootstrap that was cut off left it running"
    timeout --kill-after=10 "$UNIT_STOP_TIMEOUT" systemctl stop "$MIGRATE_UNIT.service" </dev/null >>"$UPDATE_LOG" 2>&1 || true
    state=$(timeout --kill-after=10 30 systemctl show -p ActiveState --value "$MIGRATE_UNIT.service" </dev/null 2>/dev/null) || state=""
    [[ $state == inactive || $state == failed ]]
}

# restart_services: web app and worker, then ask the app. After a rollback this makes sure that what runs is the old
# code: the old bootstrap restarts them only when the commit or a unit file changed or one isn't running, and
# a new release that failed before its own "services" step left them running, with the new code in the virtualenv.
restart_services() {
    systemctl restart trailden-web.service trailden-worker.service </dev/null >>"$UPDATE_LOG" 2>&1 &&
        wait_for_web_health "$HEALTH_WAIT"
}

# --- git -----------------------------------------------------------------------------------------------------

# git_fetch: fetch the tags. 0 or the failure's status. Its output goes to the log. FETCH_PROBLEM is "tag_moved" when
# the failure is that a release tag on GitHub no longer points where the local one does ("would clobber existing tag"):
# a release tag was moved or deleted and made again. Never forced: see "If a release tag was moved" in ops/README.md.
git_fetch() {
    local output="" status=0
    FETCH_PROBLEM=""
    log "fetch"
    output=$(LC_ALL=C timeout --kill-after=10 "$FETCH_TIMEOUT" git -C "$CODE_DIR" fetch --tags --prune --prune-tags origin \
        </dev/null 2>&1) || status=$?
    printf '%s\n' "$output" >>"$UPDATE_LOG" 2>/dev/null || true
    if ((status != 0)) && [[ $output == *"would clobber existing tag"* ]]; then FETCH_PROBLEM=tag_moved; fi
    return "$status"
}

# newest_tag: the highest release tag (exactly vN.N.N) in the checkout, or nothing.
newest_tag() {
    local tag best=""
    while IFS= read -r tag; do
        [[ $tag =~ $RE_TAG ]] || continue
        if [[ -z $best ]] || tag_is_newer "$tag" "$best"; then best=$tag; fi
    done < <(in_code for-each-ref --format='%(refname:strip=2)' refs/tags)
    if [[ -n $best ]]; then printf '%s' "$best"; fi
    return 0
}

# --- the check -----------------------------------------------------------------------------------------------

run_check() {
    local newest running
    running=$(current_release)
    if ! git_fetch; then
        if [[ $FETCH_PROBLEM == tag_moved ]]; then
            write_state "$UPDATE_CHECK_FILE" "time=$(utc_now)" "outcome=fetch_failed" "step=tag_moved" || true
            failed "update check" "a release tag was moved on GitHub, nothing was fetched. See \"If a release tag was moved\" in ops/README.md"
        else
            write_state "$UPDATE_CHECK_FILE" "time=$(utc_now)" "outcome=fetch_failed" "step=fetch" || true
            failed "update check" "couldn't fetch the tags, see $UPDATE_LOG"
        fi
        return 1
    fi
    newest=$(newest_tag)
    if [[ -z $newest ]]; then
        rm -f -- "$UPDATE_AVAILABLE_FILE"
        write_state "$UPDATE_CHECK_FILE" "time=$(utc_now)" "outcome=no_tags" "step=none" || true
        failed "update check" "the repository has no release tag"
        return 1
    fi
    write_result_file "$UPDATE_AVAILABLE_FILE" "$newest" || { failed "update check" "can't write $UPDATE_AVAILABLE_FILE"; return 1; }
    write_state "$UPDATE_CHECK_FILE" "time=$(utc_now)" "outcome=ok" "step=none" || { failed "update check" "can't write $UPDATE_CHECK_FILE"; return 1; }
    ok "update check (newest $newest, running $running)"
}

# --- the update ----------------------------------------------------------------------------------------------

# migration_fingerprint: a checksum of the list of applied migrations, or "unreadable".
migration_fingerprint() {
    local list
    if ! list=$(as_app_pg psql -XqtA -d "$APP_USER" -c "$MIGRATIONS_SQL" </dev/null 2>>"$UPDATE_LOG") || [[ -z $list ]]; then
        echo unreadable
        return 0
    fi
    printf '%s\n' "$list" | sha256sum | cut -d' ' -f1
}

# finish OUTCOME STEP RESTORED: the result file and the one line. 0 for an update that is done or not needed.
finish() {
    local outcome=$1 step=$2 restored=$3 label="update to $TO" database="not touched"
    write_result "$outcome" "$step" "$restored"
    if [[ $restored == yes ]]; then database=restored; fi
    case $outcome in
        updated) ok "$label" ;;
        updated_with_warning) ok "$label (a warning at '$step': an optional step failed, the app runs. See ops/README.md)" ;;
        current) ok "update ($TO is already running)" ;;
        refused) failed "$label" "refused at '$step', nothing was changed" ;;
        rolled_back) failed "$label" "failed at '$step', rolled back to $FROM (database $database)" ;;
        rollback_failed) failed "$label" "failed, and the rollback failed at '$step'. See $UPDATE_LOG. Services may be stopped" ;;
        *) failed "update" "$outcome" ;;
    esac
    [[ $outcome == updated || $outcome == updated_with_warning || $outcome == current ]]
}

# run_bootstrap: runs the bootstrap of the checkout, bounded, and sets BOOTSTRAP_WARNING to the first optional step that
# failed, if the exit code says so. Returns its exit code: 0 = every step worked, 3 = only optional steps failed (the
# app and its worker run: that is not a failed update), anything else = a failure. The bootstrap tells which optional
# steps through the file named in TRAINING_BOOTSTRAP_WARNING_FILE (a file of root's own).
BOOTSTRAP_WARNING=""
run_bootstrap() {
    local file status=0 word
    BOOTSTRAP_WARNING=""
    file=$(mktemp "$LOCK_DIR/bootstrap-warning.XXXXXX") || file=""
    TRAINING_BOOTSTRAP_WARNING_FILE=$file run_bounded "$BOOTSTRAP_TIMEOUT" "$CODE_DIR/ops/bootstrap.sh" --non-interactive || status=$?
    if ((status == 3)); then
        word=bootstrap
        if [[ -n $file ]]; then
            word=$(head -n 1 -- "$file" 2>/dev/null || true)
            case $word in recompute | tunnel_package | tunnel) ;; *) word=bootstrap ;; esac
        fi
        BOOTSTRAP_WARNING=$word
    fi
    if [[ -n $file ]]; then rm -f -- "$file"; fi
    return "$status"
}

# rollback STEP: STEP is where the update failed. Back to the old commit, the database back if the migrations
# changed (or if nobody can know: see below), then the OLD release's bootstrap (virtualenv, migrate, services, health).
# Nothing in here may end the script early: the callers say "rollback x || true", and every failure is a named outcome.
rollback() {
    local step=$1 restored=no after status=0
    log "update failed at $step: rolling back to $FROM_REV"
    # First of all, a migration the cut-off bootstrap may have left running is stopped. If that can't be made sure of,
    # the rollback goes on all the same: the restore below ends every session of the database before it replaces it
    # (dropdb --force), and a second "migrate" under the same unit name can't be started while the first is there.
    if ((BOOTSTRAP_CUT_OFF)) && ! stop_migrate; then
        log "could not make sure that $MIGRATE_UNIT.service has ended"
    fi
    if ! in_code -c advice.detachedHead=false checkout -q -f "$FROM_REV" </dev/null >>"$UPDATE_LOG" 2>&1; then
        finish rollback_failed rollback no || true
        return 1
    fi
    after=$(migration_fingerprint) || after=unreadable
    # Restore when the list of applied migrations differs, or when it can't be read to tell, or when the bootstrap
    # was cut off (a migration that was stopped half-way, or that finished a moment after this look, would not show
    # in the list). When the new release had no migration the database is left alone: the minutes of data since the
    # dump are kept, and the old code runs on the schema it knows. It is exactly the dump this update took
    # (restore.sh checks it against its record).
    if ((BOOTSTRAP_CUT_OFF)) || [[ $MIGRATIONS_BEFORE == unreadable || $after == unreadable || $after != "$MIGRATIONS_BEFORE" ]]; then
        log "restoring $PRE_UPDATE_DUMP"
        if ! run_bounded "$DATABASE_TIMEOUT" "$CODE_DIR/ops/restore.sh" --yes --db-only "$PRE_UPDATE_DUMP"; then
            finish rollback_failed restore no || true
            return 1
        fi
        restored=yes
    fi
    log "bootstrap of the old release"
    # 3 is fine here too: the old release's own optional steps (the recompute, the tunnel) may not work, and it still runs.
    run_bounded "$BOOTSTRAP_TIMEOUT" "$CODE_DIR/ops/bootstrap.sh" --non-interactive || status=$?
    if ((status != 0 && status != 3)); then
        # The old release's own migrate must not be left running either, whatever is done by hand next.
        if cut_off "$status" && ! stop_migrate; then log "could not make sure that $MIGRATE_UNIT.service has ended"; fi
        finish rollback_failed rollback "$restored" || true
        return 1
    fi
    if ! restart_services; then
        finish rollback_failed rollback "$restored" || true
        return 1
    fi
    finish rolled_back "$step" "$restored" || true
    return 1
}

# run_update TAG SOURCE: SOURCE is "request" (stricter) or "hand".
run_update() {
    local tag=$1 source=$2 newest dump name_file status=0
    FROM=$(current_release)
    TO=$tag
    # Not from the page on top of a failed rollback (also the record of an update that was cut off, note_cut_off). The
    # database may then be half-migrated, or empty (cut off in the middle of a restore): an update would take its
    # pre-update dump of that state and, if it worked, write "updated" over the only sign that something went wrong.
    # So nothing is done, not even a fetch, and the record stays (this run has changed nothing, so write_result
    # would keep it anyway). A run by hand is not held back: that is how root clears the record once the app is right.
    if [[ $source == request && $(result_value outcome) == rollback_failed ]]; then
        log "update request for $tag refused: the record says rollback_failed; repair by hand, then run ops/update.sh by hand"
        failed "update to $tag" "refused: the last update failed and was not rolled back cleanly. Nothing was changed. Repair it by hand first: see \"If an update fails\" in ops/README.md"
        return 1
    fi
    # A bootstrap run by hand works in the very checkout, virtualenv and units this update is about to change. So the
    # update takes the bootstrap lock itself, before it changes anything, and the bootstraps it starts are handed it
    # (take_lock): they never wait for it. A bootstrap that is running now makes this update "busy": nothing was
    # changed, so there is nothing to roll back. (Before, the new release was checked out under the running
    # bootstrap, its own bootstrap waited for the lock until the time limit, and so did the rollback's.)
    take_lock bootstrap 0 || status=$?
    if ((status != 0)); then
        if [[ $source == request ]]; then
            if ((status == 75)); then write_result busy lock no; else write_result refused lock no; fi
        fi
        lock_failure "$status" "update: a bootstrap (ops/bootstrap.sh)"
        return $?
    fi
    write_result running none no
    log "update $FROM -> $TO ($source)"

    if ! git_fetch; then
        if [[ $FETCH_PROBLEM == tag_moved ]]; then finish refused tag_moved no || true; else finish refused fetch no || true; fi
        return 1
    fi
    if ! in_code rev-parse -q --verify "refs/tags/$tag^{commit}" </dev/null >/dev/null 2>&1; then
        finish refused tag no || true
        return 1
    fi
    if [[ $tag == "$FROM" ]]; then finish current none no; return 0; fi
    if [[ $source == request ]]; then
        # What the web app asked for is only believed when root's own fetch says the same: the newest release, and
        # newer than the one running (never a way back to an old one).
        newest=$(newest_tag)
        if [[ $tag != "$newest" ]]; then finish refused tag no || true; return 1; fi
        if [[ $FROM != unknown ]] && ! tag_is_newer "$tag" "$FROM"; then finish refused tag no || true; return 1; fi
    fi
    if [[ -n $(in_code status --porcelain --untracked-files=no </dev/null 2>/dev/null) ]]; then
        finish refused dirty no || true
        return 1
    fi

    # backup.sh writes the name of the dump it made into a file of root's own: the rollback restores exactly that
    # file, never "the newest pre-update dump in the folder" (the app user could put a newer one there).
    name_file=$(mktemp "$LOCK_DIR/backup-name.XXXXXX") || { finish refused backup no || true; return 1; }
    TRAINING_BACKUP_NAME_FILE=$name_file run_bounded "$DATABASE_TIMEOUT" "$CODE_DIR/ops/backup.sh" --before-update || status=$?
    dump=$(head -n 1 -- "$name_file" 2>/dev/null || true)
    rm -f -- "$name_file"
    if ((status != 0)) || [[ ! $dump =~ $RE_PRE_UPDATE_NAME ]]; then
        finish refused backup no || true
        return 1
    fi
    PRE_UPDATE_DUMP=$BACKUP_DIR/$dump
    MIGRATIONS_BEFORE=$(migration_fingerprint)
    FROM_REV=$(in_code rev-parse HEAD)
    # From here on things are changed: what this run writes now is the result of an update, not an answer to a
    # request. If the "running" above was not recorded (the record of a failed rollback was kept), it is now.
    REQUEST_ANSWER=0
    if [[ $(result_value outcome) != running ]]; then write_result running none no; fi

    if ! in_code -c advice.detachedHead=false checkout -q "refs/tags/$tag" </dev/null >>"$UPDATE_LOG" 2>&1; then
        rollback checkout || true
        return 1
    fi
    log "bootstrap of $tag"
    status=0
    run_bootstrap || status=$?
    if ((status == 3)); then
        # Only the optional steps (the recompute, the tunnel) failed. The app, the worker and the database are fine: never roll back for that.
        log "bootstrap of $tag: optional step failed ($BOOTSTRAP_WARNING)"
        finish updated_with_warning "$BOOTSTRAP_WARNING" no
        return 0
    elif ((status != 0)); then
        if cut_off "$status"; then
            BOOTSTRAP_CUT_OFF=1
            log "bootstrap of $tag was cut off (status $status): how far its migrate got is not known"
        fi
        rollback bootstrap || true
        return 1
    fi
    finish updated none no
}

main() {
    local mode=${1:-} tag="" status
    [[ $# -eq 1 ]] || usage
    case $mode in
        --check | --from-request) ;;
        *) [[ $mode =~ $RE_TAG ]] || usage; tag=$mode; mode=--update ;;
    esac
    [[ -n ${TRAINING_CONF_DIR:-} ]] || require_root
    UPDATE_LOG=$(choose_log "$UPDATE_LOG")

    # First of all, before the lock, the checks of the checkout and anything else that can fail or wait: the request
    # is read and deleted. A request left behind by a refusal would start this service again and again.
    if [[ $mode == --from-request ]]; then
        take_request
        REQUEST_ANSWER=1
    fi
    guard_code_dir
    take_lock update 0 || {
        status=$?
        if ((status == 75)); then
            if [[ $mode == --from-request ]]; then note_busy; fi
        elif [[ $mode == --from-request ]]; then
            FROM=$(current_release)
            TO=none
            write_result refused lock no
        fi
        lock_failure "$status" "update: another update or check"
        exit $?
    }
    note_cut_off

    case $mode in
        --check) run_check ;;
        --update) run_update "$tag" hand ;;
        --from-request)
            case $REQUEST_KIND in
                check) run_check ;;
                update) run_update "$REQUEST_TAG" request ;;
                *)
                    FROM=$(current_release)
                    TO=none
                    write_result bad_request request no
                    failed "update" "the request wasn't one of the two known shapes, nothing done"
                    return 1
                    ;;
            esac
            ;;
    esac
}

# Run it, unless a test has sourced this file. Nothing may come after main: the file is replaced while it runs.
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; exit $?; fi
