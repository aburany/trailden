#!/usr/bin/env bash
# Imports your export ZIPs, the Strava and the Garmin archive, and the ZIP of a ResMed card (its nights). A DRY RUN
# writes nothing and prints counts and fixed codes only (safe to paste); the real import of the exports is of BOTH
# together, a card's is of its own. Run as root, in the container.
#   ops/import.sh                              lists the files in the inbox, as ops/inventory.sh does
#   ops/import.sh strava 2 --dry-run           the dry run of #2 in that list (or its file name instead of 2)
#   ops/import.sh garmin 1 --dry-run           the dry run of Garmin's export, #1
#   ops/import.sh garmin 1 --dry-run --compare 2
#                                              the same, and compared with Strava's export, #2 (counts only)
#   ops/import.sh both --strava 2 --garmin 1 --dry-run
#                                              both exports together: each one's dry run, then the merge
#                                              (what the real import of both would make of them, as one)
#   ops/import.sh both --strava 2 --garmin 1 --import-for-real
#                                              THE REAL IMPORT of both (the deliberate switch): a backup of
#                                              the database first, then Strava's export, then Garmin's; it
#                                              waits for the worker and prints the merge's check at the end
#   ops/import.sh card 3 --dry-run             the dry run of a ResMed card, #3
#   ops/import.sh card 3 --import-for-real     its nights for real: a backup of the database first
#   --keep                                     the unpacked files are kept (it says where)
#   --athlete-id N                             whose files these are, if the app has more than one athlete
#   --wait-minutes N                           how long the real import waits for the worker at most (60)
# One export alone is never imported for real (Akos, 9 Dec: both go in together): "strava" and "garmin" are
# dry runs only, and the old switch --real-import-before-the-merge is refused. Without a mode (--dry-run or
# --import-for-real) nothing runs. An archive of the wrong kind is refused right after it is unpacked (the
# inbox numbers are by file name, and shift when a ZIP is added): "this looks like a Strava export", "... a
# Garmin export", "... the card of a ResMed machine", "... neither". The real import of both checks both exports before its first write (a changed layout,
# a list file that does not read, units the counts don't back): if either would be refused, nothing is written.
# Run again, it writes nothing a second time (and says so).
# Optional limits (whole numbers), when the unpacking says an archive was refused for being too big:
#   --max-members N   --max-total-gb N   --max-member-gb N   --max-ratio N
# Optional, the memory the unpacking may use (the default is 3 GB):
#   --memory-gb N
#
# Two steps, as for the inventory (three for the real import: the backup comes between them):
# 1. The ZIP is unpacked into /srv/training/data/unpacked/<UTC yyyymmddTHHMMSSZ>/ by "trailden-engine unpack",
#    as the app user inside the inventory's systemd sandbox, property for property (no network and no sockets,
#    so no database; the inbox read-only; only the unpacked folder writable; the database socket, the app's
#    home and the backups out of sight; a memory limit with no swap, 64 tasks, no core dumps). With --compare,
#    the second ZIP the same way, into a folder of its own, after the first; with both, Strava's ZIP first,
#    then Garmin's.
# 2. "trailden-web import_strava" (or "import_garmin", "import_both", "import_card") reads the unpacked folder(s) as the app
#    user, with the database, through ops/manage.sh (the app's settings; no secret on a command line).
#    Before the real import, "ops/backup.sh --before-import" dumps the database (kind pre-import: in the
#    manifest, rotated like the others: the newest 3 kept, and the oldest one); no whole dump, no import. The
#    end names this run's dump and, when an older one is kept, the oldest: after a run that failed or was
#    stopped, that one is the way back to before the import.
# The unpacked folders are removed at the end (unless --keep). A ZIP's own file name is never printed after the
# listing and is on no command line: the program gets the path on standard input.
set -euo pipefail
umask 027
here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
cd /
# shellcheck source=ops/lib.sh
source "$here/lib.sh"
[[ -n ${TRAINING_CONF_DIR:-} ]] || require_root

readonly UNIT=trailden-import.service
readonly INVENTORY_UNIT=trailden-inventory.service
readonly DEFAULT_MEMORY_GB=3
readonly REAL_SWITCH=--import-for-real
readonly OLD_REAL_SWITCH=--real-import-before-the-merge  # the single-export real mode of before: refused
readonly RE_PRE_IMPORT_NAME='^trailden-[0-9]{8}T[0-9]{6}Z-pre-import\.dump$'
readonly DEFAULT_WAIT_MINUTES=60
NAMES=()
SIZES=()

usage() {
    echo "Usage: ops/import.sh [strava|garmin NUMBER|FILE-NAME --dry-run [--compare NUMBER|FILE-NAME (garmin only)] [--keep] [--athlete-id N] [--max-members N] [--max-total-gb N] [--max-member-gb N] [--max-ratio N] [--memory-gb N]]"
    echo "   or: ops/import.sh both --strava NUMBER|FILE-NAME --garmin NUMBER|FILE-NAME --dry-run|--import-for-real [the same options but --compare] [--wait-minutes N (the real import)]"
    echo "   or: ops/import.sh card NUMBER|FILE-NAME --dry-run|--import-for-real [the same options but --compare]"
}

# read_inbox: NAMES and SIZES (bytes), the plain files directly in the inbox, sorted by name. Read as the app
# user (the one user known to reach the NAS datasets). Links, folders and anything deeper are not listed.
read_inbox() {
    local record
    NAMES=()
    SIZES=()
    as_app test -d "$INBOX_DIR" || {
        echo "No inbox folder at $INBOX_DIR."
        exit 2
    }
    while IFS= read -r -d '' record; do
        SIZES+=("${record%%$'\t'*}")
        NAMES+=("${record#*$'\t'}")
    done < <(as_app find "$INBOX_DIR" -maxdepth 1 -mindepth 1 -type f -printf '%s\t%f\0' | LC_ALL=C sort -z -t $'\t' -k2)
}

size_text() {
    local mb=$((($1 + 500000) / 1000000))
    if ((mb == 0)); then echo "<1 MB"; else echo "$mb MB"; fi
}

# ext_text NAME: the ending as a fixed word. Only a few known endings are shown: an ending can be a name.
ext_text() {
    local name=$1 ext
    if [[ $name != *.* ]]; then
        echo "(none)"
        return 0
    fi
    ext=${name##*.}
    ext=${ext,,}
    case $ext in
        zip | gz | json | csv | fit | gpx | tcx | tar) echo ".$ext" ;;
        *) echo "(other)" ;;
    esac
}

show_list() {
    local index
    read_inbox
    if ((${#NAMES[@]} == 0)); then
        echo "The inbox is empty. Put the export ZIP in the training-inbox share first."
        return 0
    fi
    echo "Files in the inbox. These lines hold no names, so they are safe to paste:"
    for index in "${!NAMES[@]}"; do
        printf '  #%-3d %s\n' "$((index + 1))" "$(ext_text "${NAMES[index]}")"
    done
    echo
    echo "----- FILE NAMES BELOW: FOR YOUR EYES ONLY, DO NOT PASTE THEM (they may hold your name; a card's size tells how long it was used) -----"
    for index in "${!NAMES[@]}"; do
        printf '  #%-3d %9s  %s\n' "$((index + 1))" "$(size_text "${SIZES[index]}")" "${NAMES[index]//[[:cntrl:]]/?}"
    done
    echo "----- END OF NAMES -----"
    echo
    echo "Next: ops/import.sh strava 1 --dry-run     (the number of the Strava ZIP)"
    echo "  or: ops/import.sh garmin 1 --dry-run --compare 2   (Garmin's ZIP, compared with Strava's)"
    echo "  or: ops/import.sh both --strava 2 --garmin 1 --dry-run   (both together: the merge)"
    echo "  or: ops/import.sh card 3 --dry-run   (the ZIP of the ResMed card)"
    echo "The real import, once the dry run of both (or of the card) reads right: the same line with --import-for-real"
}

# select_archive SELECTION: sets NUMBER (its place in the list) and NAME. Exits 2 for anything that is not a
# plain file directly in the inbox. It never prints what was typed.
select_archive() {
    local LC_ALL=C selection=$1 index
    if [[ $selection =~ ^[0-9]+$ ]]; then
        index=$((10#${selection:0:9}))
        if ((${#selection} > 9 || index < 1 || index > ${#NAMES[@]})); then
            echo "There is no such number in the inbox list. Run ops/import.sh with no argument to see it."
            exit 2
        fi
        NUMBER=$index
        NAME=${NAMES[index - 1]}
        return 0
    fi
    if [[ -z $selection || $selection == . || $selection == .. || $selection == -* || $selection == */* ||
        $selection =~ [[:cntrl:]] ]]; then
        echo "That is not a file name: it must be a plain name directly in the inbox (no slashes)."
        exit 2
    fi
    for index in "${!NAMES[@]}"; do
        if [[ ${NAMES[index]} == "$selection" ]]; then
            NUMBER=$((index + 1))
            NAME=$selection
            return 0
        fi
    done
    echo "No such plain file in the inbox (links and folders are not taken). Run ops/import.sh to list it."
    exit 2
}

# one_export_alone: a real import of one export was asked for (the old switch, or the new one without "both").
# Nothing that was typed is printed.
one_export_alone() {
    echo "import: one export alone is never imported for real: both go in together."
    echo "The dry run of one (it writes nothing): ops/import.sh strava NUMBER --dry-run   (or garmin)"
    echo "The real import of both: ops/import.sh both --strava NUMBER --garmin NUMBER $REAL_SWITCH"
}

# mode_needed SOURCE NUMBER [GARMIN-NUMBER]: no mode was given. Nothing runs without one.
mode_needed() {
    if [[ $1 == both ]]; then
        echo "import: both exports together needs a mode. The dry run (it writes nothing):"
        echo "  ops/import.sh both --strava $2 --garmin $3 --dry-run"
        echo "The real import of both (a backup first; see ops/README.md):"
        echo "  ops/import.sh both --strava $2 --garmin $3 $REAL_SWITCH"
    elif [[ $1 == card ]]; then
        echo "import: a mode is needed. The dry run (it writes nothing): ops/import.sh card $2 --dry-run"
        echo "The real import (a backup first; see ops/README.md): ops/import.sh card $2 $REAL_SWITCH"
    else
        echo "import: a mode is needed. The dry run (it writes nothing): ops/import.sh $1 $2 --dry-run"
        echo "(One export alone is never imported for real: both go in together, with \"both\".)"
    fi
}

# remove_unpacked KEEP TARGET...: the unpacked folders go, unless KEEP is 1; either way the script says where one is
# when it stays, and that they were removed once, however many there were. An empty TARGET: nothing to do.
remove_unpacked() {
    local keep=$1 target removed=0
    shift
    for target in "$@"; do
        [[ -n $target ]] || continue
        as_app test -d "$target" </dev/null || continue
        if ((keep == 1)); then
            echo "The unpacked files are kept in $target (delete them when you are done: rm -r $target)"
        elif as_app rm -rf -- "$target" </dev/null; then
            removed=1
        else
            echo "The unpacked files could not be removed: they are in $target (delete them: rm -r $target)"
        fi
    done
    if ((removed == 1)); then
        echo "The unpacked files were removed."
    fi
}

# A stop is Ctrl-C (INT), TERM, or a hang-up (HUP: the ssh session dropped, final check 3 S3). Each one does the
# same at each step; a hang-up ends with 129, the others with 130. After a hang-up the terminal is gone and a print
# to it fails (EIO): so the handlers below clean up first, then print, and a print that fails neither stops them
# nor turns into a failure of its own (set +e, its error to nowhere). A second signal can't cut them short.

# stopped_between_steps [CODE]: a stop after an unpacking and before step 3 (the kind check, the second unpacking's
# start, the backup): what was unpacked goes (or is named, with --keep), as on every other exit. The trap of these
# moments; target, compare_target and keep are main's.
stopped_between_steps() {
    local said
    trap '' INT TERM HUP
    set +e
    said=$(remove_unpacked "$keep" "$target" "$compare_target")
    {
        echo
        echo "import: stopped."
        if [[ -n $said ]]; then printf '%s\n' "$said"; fi
    } 2>/dev/null
    exit "${1:-130}"
}

# stopped_in_the_last_step CODE: a stop while the last step runs. It can't stop that command (manage.sh starts it as
# a unit of its own): it goes on, and the folders it reads are not removed: the script says where they are.
stopped_in_the_last_step() {
    trap '' INT TERM HUP
    set +e
    {
        echo
        if [[ $mode == "$REAL_SWITCH" && $source == card ]]; then
            echo "import: stopped. THE IMPORT GOES ON without this terminal (the unit $IMPORT_CARD_UNIT); it reads the unpacked files in $target: delete them when it has ended: rm -r $target"
            echo "What it did, when it has ended: ops/import.sh card $NUMBER --dry-run (after a whole import no night is new)"
        elif [[ $mode == "$REAL_SWITCH" ]]; then
            echo "import: stopped. THE IMPORT GOES ON without this terminal (the unit $IMPORT_BOTH_UNIT); it reads the unpacked files in $target and $compare_target: delete them when it has ended: rm -r $target $compare_target"
            echo "Its check, when it has ended: ops/manage.sh merge_audit"
        else
            echo "import: stopped. The command may still be running; the unpacked files are in $target${compare_target:+ and $compare_target}: delete them when it has ended: rm -r $target${compare_target:+ $compare_target}"
        fi
    } 2>/dev/null
    exit "$1"
}

# way_back DUMP: the end of a real run (whether step 3 worked or not): the way back to before the import. Every real run
# takes a dump of its own (DUMP), and after a run that failed or was stopped the next one's may hold part of the
# import. The rotation keeps the oldest pre-import dump (lib.sh), so when that is not DUMP it is named too.
way_back() {
    local oldest
    # A card's import is one transaction and never goes on from an earlier run: the way back is this run's own dump.
    # (The oldest one is from before the exports came in: going back to it would lose far more than these nights.)
    if [[ $source == card ]]; then
        echo "The database as it was before this import is the dump $1"
        return 0
    fi
    oldest=$(manifest_names | oldest_backup pre-import) || oldest=""
    if [[ -z $oldest || $oldest == "$1" ]]; then
        echo "The database as it was before this import is the dump $1"
        return 0
    fi
    echo "This run's own dump (the database as it was before this run): $1"
    echo "The oldest dump kept from before an import: $oldest"
    echo "If an earlier run began this import (it failed, was stopped or was refused), that oldest dump is the way back to before the import."
}

# new_target: a new folder name under the unpacked folder (a UTC time stamp no folder has yet).
new_target() {
    local stamp
    stamp=$(date -u +%Y%m%dT%H%M%SZ)
    while as_app test -e "$UNPACKED_DIR/$stamp" </dev/null; do
        sleep 1
        stamp=$(date -u +%Y%m%dT%H%M%SZ)
    done
    echo "$UNPACKED_DIR/$stamp"
}

# export_kind TARGET: garmin, strava, card or neither, by the same rule as the importers' (training/importers/layout.py):
# Garmin's has DI_CONNECT with an uploaded-files folder and a list of the workouts; Strava's an activities.csv at
# the top; a ResMed card a folder DATALOG, at the top or a few folders down. Only fixed names are looked for, as the app user, and nothing found is printed ("x" stands for it).
export_kind() {
    local target=$1 uploaded listed
    uploaded=$(as_app find "$target/DI_CONNECT" -mindepth 1 -maxdepth 1 -type d -name 'DI-Connect-*Uploaded-Files' \
        -printf x -quit 2>/dev/null || true)
    listed=$(as_app find "$target/DI_CONNECT/DI-Connect-Fitness" -mindepth 1 -maxdepth 1 -type f \
        -name '*_summarizedActivities.json' -printf x -quit 2>/dev/null || true)
    if [[ -n $uploaded && -n $listed ]]; then
        echo garmin
    elif [[ -n $(as_app find "$target" -mindepth 1 -maxdepth 1 -type f -name activities.csv -printf x -quit \
        2>/dev/null || true) ]]; then
        echo strava
    elif [[ -n $(as_app find "$target" -mindepth 1 -maxdepth 4 -type d -iname DATALOG -printf x -quit \
        2>/dev/null || true) ]]; then
        echo card
    else
        echo neither
    fi
}

# looks_like KIND WANTED: what a refusal says of an archive of that kind (these sentences, nothing else).
looks_like() {
    case $1 in
        card) echo "this looks like the card of a ResMed machine" ;;
        garmin) echo "this looks like a Garmin export" ;;
        strava) echo "this looks like a Strava export" ;;
        *)
            if [[ $2 == card ]]; then
                echo "this doesn't look like the card of a ResMed machine"
            else
                echo "this looks like neither a Garmin nor a Strava export"
            fi
            ;;
    esac
}

# unpack_into TARGET NUMBER NAME: step 1 for one archive, in the inventory's sandbox. Returns its exit status.
# (steps is main's: how many steps this run has. TARGET is one of main's folders: it is called "into" here, so that
# a stop handled in here, stopped_between_steps, sees main's target and compare_target.)
unpack_into() {
    local into=$1 NUMBER=$2 NAME=$3 status=0
    trap 'systemctl stop "$UNIT" >/dev/null 2>&1 || true' INT TERM
    # A hang-up: systemd-run's own wait may end with it and the unit would go on, so it is stopped here too; then
    # what was unpacked goes (it runs once systemd-run has come back).
    trap 'systemctl stop "$UNIT" >/dev/null 2>&1 || true; stopped_between_steps 129' HUP
    echo "Step 1 of $steps: unpacking archive #$NUMBER (this can take a while for a big export)..."
    # The inventory's sandbox, line for line (ops/inventory.sh; a test holds the two lists equal): every property
    # is proven on the NAS. Only the unit's name, its description and the program's command differ.
    systemd-run --quiet --pipe --wait --collect --unit="${UNIT%.service}" \
        --description="Trailden import: unpacking an export" \
        --uid="$APP_UID" --gid="$APP_UID" \
        --working-directory=/ \
        --setenv=HOME="$APP_HOME" \
        --property=NoNewPrivileges=yes \
        --property=ProtectSystem=strict \
        --property=ReadWritePaths="$UNPACKED_DIR" \
        --property=ReadOnlyPaths="$INBOX_DIR" \
        --property=InaccessiblePaths=-/run/postgresql \
        --property=InaccessiblePaths=-"$APP_HOME" \
        --property=InaccessiblePaths=-"$BACKUP_DIR" \
        --property=PrivateNetwork=yes \
        --property="RestrictAddressFamilies=~AF_UNIX AF_INET AF_INET6 AF_NETLINK AF_PACKET" \
        --property=PrivateTmp=yes \
        --property=PrivateDevices=yes \
        --property=ProtectHome=yes \
        --property=ProtectKernelTunables=yes \
        --property=ProtectKernelModules=yes \
        --property=ProtectControlGroups=yes \
        --property=RestrictNamespaces=yes \
        --property=RestrictSUIDSGID=yes \
        --property=RestrictRealtime=yes \
        --property=LockPersonality=yes \
        --property=MemoryDenyWriteExecute=yes \
        --property=SystemCallArchitectures=native \
        --property=SystemCallFilter=@system-service \
        --property=UMask=0027 \
        --property=LimitCORE=0 \
        --property=MemoryMax="${memory_gb}G" \
        --property=MemorySwapMax=0 \
        --property=TasksMax=64 \
        --property=RuntimeMaxSec=14400 \
        "$VENV/bin/trailden-engine" unpack --archive-from-stdin --into "$into" --number "$NUMBER" \
        "${limits[@]}" < <(printf '%s' "$INBOX_DIR/$NAME") || status=$?
    # From here until step 3, a stop removes what was unpacked (the caller's folders: stopped_between_steps).
    trap stopped_between_steps INT TERM
    trap 'stopped_between_steps 129' HUP
    echo
    if ((status != 0)); then
        failed "import, step 1 (#$NUMBER)" "exit $status. The lines above say why, in fixed words and numbers; paste them."
        echo "If it says a limit was reached, run it again with the flag it names, for example: $again --max-total-gb 200"
        echo "If it stopped at exit 1 with no lines from the program above, it went over the memory limit: add --memory-gb 6"
        return "$status"
    fi
    ok "import, step 1 (#$NUMBER)"
}

# check_kind TARGET NUMBER WANTED: refuses (exit 4, after removing what was unpacked) an archive of another kind.
check_kind() {
    local kind
    kind=$(export_kind "$1")
    [[ $kind == "$3" ]] && return 0
    echo "import: archive #$2: $(looks_like "$kind" "$3"). Nothing was read."
    echo "(The inbox numbers are by file name and shift when a ZIP is added: run ops/import.sh to see the list.)"
    remove_unpacked "$keep" "$target" "$compare_target"
    exit 4
}

main() {
    local source="" selection="" mode="" keep=0 target="" compare_target="" status=0 memory_gb=$DEFAULT_MEMORY_GB
    local compare_selection="" first_number first_name compare_number="" compare_name="" command again title numbers
    local strava_selection="" garmin_selection="" first_kind second_kind=strava steps=2 wait_minutes=""
    local name_file="" backup_name=""
    local -a limits=() athlete=() compare=() web=()
    if (($# == 0)); then
        show_list
        exit 0
    fi
    case $1 in
        -h | --help)
            usage
            exit 0
            ;;
        strava | garmin | both | card)
            source=$1
            shift
            ;;
        *)
            usage
            exit 2
            ;;
    esac
    if (($# > 0)) && [[ $1 != --* ]]; then
        selection=$1
        shift
    fi
    while (($#)); do
        case $1 in
            --dry-run | "$REAL_SWITCH")
                if [[ -n $mode && $mode != "$1" ]]; then
                    usage
                    exit 2
                fi
                mode=$1
                shift
                ;;
            "$OLD_REAL_SWITCH")
                if [[ $source == card ]]; then usage; else one_export_alone; fi
                exit 2
                ;;
            --wait-minutes)
                if (($# < 2)) || [[ ! $2 =~ ^[1-9][0-9]{0,3}$ || -n $wait_minutes ]]; then
                    usage
                    exit 2
                fi
                wait_minutes=$2
                shift 2
                ;;
            --compare)
                if (($# < 2)) || [[ -z $2 || $2 == --* || $source != garmin || -n $compare_selection ]]; then
                    usage
                    exit 2
                fi
                compare_selection=$2
                shift 2
                ;;
            --strava | --garmin)
                # "both" names each export by its flag, so the order can't be mixed up; each once.
                if (($# < 2)) || [[ -z $2 || $2 == --* || $source != both ]] ||
                    [[ $1 == --strava && -n $strava_selection ]] || [[ $1 == --garmin && -n $garmin_selection ]]; then
                    usage
                    exit 2
                fi
                if [[ $1 == --strava ]]; then strava_selection=$2; else garmin_selection=$2; fi
                shift 2
                ;;
            --keep)
                keep=1
                shift
                ;;
            --max-members | --max-total-gb | --max-member-gb | --max-ratio)
                if (($# < 2)) || [[ ! $2 =~ ^[1-9][0-9]{0,8}$ ]]; then
                    usage
                    exit 2
                fi
                limits+=("$1" "$2")
                shift 2
                ;;
            --memory-gb)
                if (($# < 2)) || [[ ! $2 =~ ^[1-9][0-9]{0,2}$ ]]; then
                    usage
                    exit 2
                fi
                memory_gb=$2
                shift 2
                ;;
            --athlete-id)
                if (($# < 2)) || [[ ! $2 =~ ^[1-9][0-9]{0,8}$ ]]; then
                    usage
                    exit 2
                fi
                athlete=(--athlete-id "$2")
                shift 2
                ;;
            *)
                usage
                exit 2
                ;;
        esac
    done
    if [[ $source == both ]]; then
        # Both names, by their flags; no number without one.
        if [[ -n $selection || -z $strava_selection || -z $garmin_selection ]]; then
            usage
            exit 2
        fi
        selection=$strava_selection
        compare_selection=$garmin_selection
        first_kind=strava
        second_kind=garmin
    else
        [[ -n $source && -n $selection ]] || {
            usage
            exit 2
        }
        first_kind=$source
    fi
    # One export alone is a dry run only; the wait is the real import's of both (a card's has nothing to wait for).
    if [[ $source != both && $source != card && $mode == "$REAL_SWITCH" ]]; then
        one_export_alone
        exit 2
    fi
    if [[ -n $wait_minutes && ($mode != "$REAL_SWITCH" || $source != both) ]]; then
        usage
        exit 2
    fi

    read_inbox
    select_archive "$selection"
    first_number=$NUMBER
    first_name=$NAME
    if [[ -n $compare_selection ]]; then
        select_archive "$compare_selection"
        compare_number=$NUMBER
        compare_name=$NAME
        NUMBER=$first_number
        NAME=$first_name
        if ((compare_number == first_number)); then
            if [[ $source == both ]]; then
                echo "import: --strava and --garmin name the same archive (#$first_number): give each export's own ZIP."
            else
                echo "import: --compare names the same archive (#$first_number): give the number of Strava's ZIP."
            fi
            exit 2
        fi
    fi
    if [[ -z $mode ]]; then
        mode_needed "$source" "$first_number" "$compare_number"
        exit 2
    fi
    if [[ $source == both ]]; then
        again="ops/import.sh both --strava $first_number --garmin $compare_number $mode"
        title="TRAILDEN BOTH IMPORTS"
        if [[ $mode == "$REAL_SWITCH" ]]; then steps=3; fi
    else
        again="ops/import.sh $source $first_number $mode${compare_selection:+ --compare $compare_number}"
        title="TRAILDEN ${source^^} IMPORT"
        if [[ $mode == "$REAL_SWITCH" ]]; then steps=3; fi
    fi

    # One at a time, and never next to an inventory: both unpack into the same folder, and each removes the
    # ".partial-*" folders it finds there while it holds this lock. A still-running unit of either (a run whose
    # terminal was closed) counts too.
    take_lock inventory 0 || {
        lock_failure $? "import: an inventory or an import"
        exit $?
    }
    if systemctl is-active --quiet "$UNIT" || systemctl is-active --quiet "$INVENTORY_UNIT"; then
        echo "import: a previous inventory or import is still running, nothing done"
        exit 75
    fi
    # A real import of both whose terminal was closed goes on as a unit of its own (ops/manage.sh).
    if systemctl is-active --quiet "$IMPORT_BOTH_UNIT.service"; then
        echo "import: an import of both exports is still running (started earlier), nothing done."
        echo "When it has ended, its check: ops/manage.sh merge_audit"
        exit 75
    fi
    if systemctl is-active --quiet "$IMPORT_CARD_UNIT.service"; then
        echo "import: an import of a card is still running (started earlier), nothing done."
        exit 75
    fi
    as_app install -d -m 750 -- "$UNPACKED_DIR" </dev/null || {
        failed "import" "can't make $UNPACKED_DIR as the app user"
        exit 1
    }
    # Holding the lock, any ".partial-*" folder is left over from a run that was killed.
    as_app find "$UNPACKED_DIR" -maxdepth 1 -type d -name '.partial-*' -exec rm -rf -- {} + </dev/null || true
    # Holding the lock, with no import or inventory unit active: unpacked folders an earlier run left (it was killed,
    # or stopped in its last step, whose command goes on reading them, or it had --keep) are named, never deleted
    # here: while systemd stops a unit ("deactivating") is-active already says no, and that run may still read them.
    name_leftovers import

    # Step 1, then right away the kind (the inbox numbers shift): a wrong archive is refused before anything
    # more is unpacked or read. With --compare, Strava's ZIP is unpacked the same way, after the first; with
    # both, Strava's first, then Garmin's.
    target=$(new_target)
    unpack_into "$target" "$NUMBER" "$NAME" || {
        status=$?
        remove_unpacked "$keep" "$target"
        return "$status"
    }
    check_kind "$target" "$NUMBER" "$first_kind"
    if [[ -n $compare_selection ]]; then
        compare_target=$(new_target)
        unpack_into "$compare_target" "$compare_number" "$compare_name" || {
            status=$?
            remove_unpacked "$keep" "$target" "$compare_target"
            return "$status"
        }
        check_kind "$compare_target" "$compare_number" "$second_kind"
        compare=(--compare "$compare_target" --compare-number "$compare_number")
    fi

    # The real import: a dump of the database first (ops/backup.sh, kind pre-import: in the manifest, so
    # restore.sh takes it). No whole dump, no import. backup.sh says which file it made, through a file of
    # root's own. (A stop here removes what was unpacked: the trap of unpack_into is still set.)
    if [[ $mode == "$REAL_SWITCH" ]]; then
        echo "Step 2 of $steps: a backup of the database, before anything is imported..."
        name_file=$(mktemp "$LOCK_DIR/import-backup.XXXXXX") || {
            failed "import, step 2 (the backup)" "can't make a note in $LOCK_DIR. Nothing was imported."
            remove_unpacked "$keep" "$target" "$compare_target"
            exit 1
        }
        TRAINING_BACKUP_NAME_FILE=$name_file "$here/backup.sh" --before-import </dev/null || status=$?
        backup_name=$(head -n 1 -- "$name_file" 2>/dev/null || true)
        rm -f -- "$name_file"
        if ((status != 0)) || [[ ! $backup_name =~ $RE_PRE_IMPORT_NAME ]]; then
            echo
            failed "import, step 2 (the backup)" "no backup, no import. Nothing was imported. The line above says why; when the backup works again (ops/backup.sh), run it again: $again"
            remove_unpacked "$keep" "$target" "$compare_target"
            if ((status == 0)); then status=1; fi
            exit "$status"
        fi
        ok "import, step 2 (the backup)"
        echo "The dump of the database as it was before this run: $backup_name"
    fi

    command=import_$source
    if [[ $source == both ]]; then
        web=(--strava "$target" --garmin "$compare_target" "$mode" --strava-number "$NUMBER"
            --garmin-number "$compare_number")
        if [[ $mode == "$REAL_SWITCH" ]]; then web+=(--wait-minutes "${wait_minutes:-$DEFAULT_WAIT_MINUTES}"); fi
    else
        web=("$target" "$mode" --number "$NUMBER" "${compare[@]}")
    fi
    if [[ $mode == "$REAL_SWITCH" ]]; then
        if [[ $source == card ]]; then
            echo "Step $steps of $steps: storing the nights as the app user..."
        else
            echo "Step $steps of $steps: importing both for real as the app user, then waiting for the worker..."
        fi
        # A stop here can't stop the import (manage.sh starts it as a unit of its own): it goes on, and the
        # folders it reads are not removed (stopped_in_the_last_step).
    else
        echo "Step $steps of $steps: reading it as the app user ($mode)..."
        # A stop here can't stop the command (manage.sh starts it as a unit of its own), which may still be
        # reading the folders: so they are not removed, the script says where they are (stopped_in_the_last_step).
    fi
    trap 'stopped_in_the_last_step 130' INT TERM
    trap 'stopped_in_the_last_step 129' HUP
    "$here/manage.sh" "$command" "${web[@]}" "${athlete[@]}" </dev/null || status=$?
    trap - INT TERM HUP
    echo
    # The last step reads both archives with --compare and both: it names both (Strava's first for both, as
    # unpacked).
    numbers="#$NUMBER${compare_number:+ and #$compare_number}"
    if ((status == 0)); then
        ok "import, step $steps ($numbers)"
        if [[ $mode == --dry-run ]]; then
            echo "Paste the report above (everything from $title on): it holds counts and codes only."
        else
            echo "Paste the report above (everything from $title on): it holds counts and codes only."
            way_back "$backup_name"
            if [[ $source == card ]]; then
                echo "(how to go back: \"The nights of the ResMed card\" in ops/README.md)."
            else
                echo "(how to go back: \"The real import of both exports\" in ops/README.md)."
            fi
        fi
    elif [[ $mode == "$REAL_SWITCH" && $source == card ]]; then
        failed "import, step $steps ($numbers)" "exit $status. The lines above say why, in fixed words; paste them."
        echo "Nothing was imported: the nights go in all together or not at all. To run it again: $again"
        way_back "$backup_name"
    elif [[ $mode == "$REAL_SWITCH" ]]; then
        failed "import, step $steps ($numbers)" "exit $status. The lines above say why, in fixed words; paste them."
        echo "If it says \"refused before anything was written\", nothing was imported. Else what was stored stays,"
        echo "and running it again goes on from there (it stores nothing twice): $again"
        way_back "$backup_name"
    else
        failed "import, step $steps ($numbers)" "exit $status. The lines above say why, in fixed words; paste them."
    fi
    remove_unpacked "$keep" "$target" "$compare_target"
    return "$status"
}

main "$@"
