#!/usr/bin/env bash
# Says what is in one of your export ZIPs (Strava, Garmin) WITHOUT any value from it, so the report can be
# pasted into the chat. Run as root, in the container.
#   ops/inventory.sh                lists the files in the inbox: sizes and numbers first (safe to paste), then
#                                   the file names (for you only: they may hold your name)
#   ops/inventory.sh 2              the inventory of #2 in that list
#   ops/inventory.sh NAME.zip       the same, by file name (a plain file directly in the inbox, not a link)
# Optional limits (whole numbers), when the report says an archive was refused for being too big:
#   --max-members N   --max-total-gb N   --max-member-gb N   --max-ratio N
# Optional, the memory the run may use (the default is 3 GB; a run that goes over is stopped by systemd):
#   --memory-gb N
#
# The ZIP is unpacked into /srv/training/data/unpacked/<UTC yyyymmddTHHMMSSZ>/ and described by
# "trailden-engine inventory", which runs as the app user inside a systemd sandbox: no network and no sockets,
# the inbox read-only, the only place it can write is the unpacked folder, the database socket, the app's home
# and the backups out of sight, at most MEMORY_GB of memory (no swap) and 64 tasks, no core dumps.
# The report (text and JSON) is saved next to the unpacked folder. The ZIP's own file name is never printed by
# this script after the listing, and it is on no command line: the program gets the path on standard input.
set -euo pipefail
umask 027
here=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
cd /
# shellcheck source=ops/lib.sh
source "$here/lib.sh"
[[ -n ${TRAINING_CONF_DIR:-} ]] || require_root

readonly UNIT=trailden-inventory.service
readonly DEFAULT_MEMORY_GB=3
NAMES=()
SIZES=()

usage() {
    echo "Usage: ops/inventory.sh [NUMBER | FILE-NAME] [--max-members N] [--max-total-gb N] [--max-member-gb N] [--max-ratio N] [--memory-gb N]"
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
    echo "Next: ops/inventory.sh 1     (the number of the file you want described)"
}

# select_archive SELECTION: sets NUMBER (its place in the list) and NAME. Exits 2 for anything that is not a
# plain file directly in the inbox. It never prints what was typed.
select_archive() {
    local LC_ALL=C selection=$1 index
    if [[ $selection =~ ^[0-9]+$ ]]; then
        index=$((10#${selection:0:9}))
        if ((${#selection} > 9 || index < 1 || index > ${#NAMES[@]})); then
            echo "There is no such number in the inbox list. Run ops/inventory.sh with no argument to see it."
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
    echo "No such plain file in the inbox (links and folders are not taken). Run ops/inventory.sh to list it."
    exit 2
}

# A stop is Ctrl-C (INT), TERM, or a hang-up (HUP: the ssh session dropped, final check 3 S3). Each one stops the
# unit; the unpacked folder stays (an inventory keeps its files on purpose, and says where they are). Ctrl-C and
# TERM let the script go on to its usual failure lines, with systemd-run's own exit status. A hang-up ends it here,
# with 129: after it the terminal is gone and a print to it fails (EIO), so the handler stops the unit first, then
# prints, and a print that fails neither stops it nor turns into a failure of its own (set +e, its error to nowhere).
# A second signal can't cut it short. Nobody may read what it says: the next inventory or import names the folder at
# its start (name_leftovers). The unit and target are main's.

# stopped_by_hang_up: the trap of the moments the unit runs, for HUP.
stopped_by_hang_up() {
    trap '' INT TERM HUP
    set +e
    systemctl stop "$UNIT" >/dev/null 2>&1
    {
        echo
        echo "inventory: stopped."
        if as_app test -d "$target" </dev/null; then
            echo "The unpacked files of this run are still in $target: delete them when you are done: rm -r $target"
        fi
    } 2>/dev/null
    exit 129
}

main() {
    local selection="" target stamp status=0 memory_gb=$DEFAULT_MEMORY_GB
    local -a limits=()
    if (($# == 0)); then
        show_list
        exit 0
    fi
    case $1 in
        -h | --help)
            usage
            exit 0
            ;;
        --*) ;;
        *)
            selection=$1
            shift
            ;;
    esac
    while (($#)); do
        case $1 in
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
            *)
                usage
                exit 2
                ;;
        esac
    done
    [[ -n $selection ]] || {
        usage
        exit 2
    }

    read_inbox
    select_archive "$selection"

    # One inventory at a time. The lock is held until this shell ends. A still-running unit (a run whose
    # terminal was closed) counts too: it may be writing into a ".partial-*" folder.
    take_lock inventory 0 || {
        lock_failure $? "inventory: another inventory"
        exit $?
    }
    if systemctl is-active --quiet "$UNIT"; then
        echo "inventory: a previous inventory is still running ($UNIT), nothing done"
        exit 75
    fi
    as_app install -d -m 750 -- "$UNPACKED_DIR" </dev/null || {
        failed "inventory" "can't make $UNPACKED_DIR as the app user"
        exit 1
    }
    # Holding the lock, any ".partial-*" folder is left over from a run that was killed.
    as_app find "$UNPACKED_DIR" -maxdepth 1 -type d -name '.partial-*' -exec rm -rf -- {} + </dev/null || true
    # Holding the lock, with no inventory or import unit running: unpacked folders an earlier run left (it was
    # stopped, killed or hung up, or it was a run that went well: an inventory keeps its files) are named, never
    # deleted here: they may be the only copy of what the report said, and the run that left them may have been cut
    # off before it could say so.
    name_leftovers inventory

    stamp=$(date -u +%Y%m%dT%H%M%SZ)
    if as_app test -e "$UNPACKED_DIR/$stamp"; then
        sleep 1
        stamp=$(date -u +%Y%m%dT%H%M%SZ)
    fi
    target=$UNPACKED_DIR/$stamp

    trap 'systemctl stop "$UNIT" >/dev/null 2>&1 || true' INT TERM
    trap stopped_by_hang_up HUP
    echo "Unpacking and describing archive #$NUMBER (this can take a while for a big export)..."
    # The sandbox (man 5 systemd.exec): no network and no socket at all, the inbox read-only, nothing writable
    # but the unpacked folder; the database socket, the app's home (the Garmin token cache) and the backups out
    # of sight ("-": a path that is not there is skipped); the web unit's other hardening lines; no new
    # privileges; a memory limit with no swap (a file that would need more stops the run instead of the
    # container), no core dump (it would hold file contents), at most 64 tasks and 4 hours.
    # The ZIP's name is on no command line, which systemd writes to its journal (as the unit's description,
    # when none is given) and "systemctl status" shows: the program reads the path on its standard input,
    # which --pipe hands to it. Root's shell does not open the ZIP: only the app user can read the inbox.
    systemd-run --quiet --pipe --wait --collect --unit="${UNIT%.service}" \
        --description="Trailden inventory of an export" \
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
        "$VENV/bin/trailden-engine" inventory --archive-from-stdin --into "$target" --number "$NUMBER" \
        "${limits[@]}" < <(printf '%s' "$INBOX_DIR/$NAME") || status=$?
    trap - INT TERM HUP

    echo
    if ((status == 0)); then
        ok "inventory (#$NUMBER)"
        echo "Unpacked files:  $target"
        echo "The report:      $target.inventory.txt (and $target.inventory.json)"
        echo "Paste the report above into the chat. Delete the unpacked files when you are done: rm -r $target"
    else
        failed "inventory (#$NUMBER)" "exit $status. The lines above say why, in fixed words and numbers; paste them."
        echo "If it says a limit was reached, run it again with the flag it names, for example: ops/inventory.sh $NUMBER --max-total-gb 200"
        # systemd-run --wait passes on the program's own exit code; a unit stopped by its memory limit or its
        # time limit gives 1, one killed by a signal 255 (never 128 + the signal).
        echo "If it stopped at exit 1 with no lines from the program above, it went over the memory limit: run it again with more memory: ops/inventory.sh $NUMBER --memory-gb 6"
        echo "(Exit 1 after \"interrupted\": the 4-hour limit. Exit 255: it was killed. A line from systemd itself: it refused the sandbox.)"
        # A run that stops after the files were unpacked (a crash, the memory limit, a kill) leaves them: say so.
        if as_app test -d "$target" </dev/null; then
            echo "The unpacked files of this run are still in $target: delete them when you are done: rm -r $target"
        fi
    fi
    return "$status"
}

main "$@"
