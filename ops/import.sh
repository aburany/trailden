#!/usr/bin/env bash
# Imports one of your export ZIPs. For now: the Strava archive, as a DRY RUN that writes nothing and prints
# counts and fixed codes only (safe to paste). Run as root, in the container.
#   ops/import.sh                              lists the files in the inbox, as ops/inventory.sh does
#   ops/import.sh strava 2 --dry-run           the dry run of #2 in that list (or its file name instead of 2)
#   ops/import.sh strava 2 --dry-run --keep    the same, and the unpacked files are kept (it says where)
#   --athlete-id N                             whose files to match against, if the app has more than one athlete
# The real import waits until the Garmin importer and the merge exist (Akos, 8 Dec). Without --dry-run it is
# refused; it runs only with the deliberate switch --real-import-before-the-merge (see ops/README.md).
# Optional limits (whole numbers), when the unpacking says an archive was refused for being too big:
#   --max-members N   --max-total-gb N   --max-member-gb N   --max-ratio N
# Optional, the memory the unpacking may use (the default is 3 GB):
#   --memory-gb N
#
# Two steps, as for the inventory:
# 1. The ZIP is unpacked into /srv/training/data/unpacked/<UTC yyyymmddTHHMMSSZ>/ by "trailden-engine unpack",
#    as the app user inside the inventory's systemd sandbox, property for property (no network and no sockets,
#    so no database; the inbox read-only; only the unpacked folder writable; the database socket, the app's
#    home and the backups out of sight; a memory limit with no swap, 64 tasks, no core dumps).
# 2. "trailden-web import_strava" reads the unpacked folder as the app user, with the database, through
#    ops/manage.sh (the app's settings; no secret on a command line).
# The unpacked folder is removed at the end (unless --keep). The ZIP's own file name is never printed after the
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
readonly REAL_SWITCH=--real-import-before-the-merge
NAMES=()
SIZES=()

usage() {
    echo "Usage: ops/import.sh [strava NUMBER|FILE-NAME --dry-run [--keep] [--athlete-id N] [--max-members N] [--max-total-gb N] [--max-member-gb N] [--max-ratio N] [--memory-gb N]]"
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
        printf '  #%-3d %9s  %s\n' "$((index + 1))" "$(size_text "${SIZES[index]}")" "$(ext_text "${NAMES[index]}")"
    done
    echo
    echo "----- FILE NAMES BELOW: FOR YOUR EYES ONLY, DO NOT PASTE THEM (they may hold your name) -----"
    for index in "${!NAMES[@]}"; do
        printf '  #%-3d %s\n' "$((index + 1))" "${NAMES[index]//[[:cntrl:]]/?}"
    done
    echo "----- END OF NAMES -----"
    echo
    echo "Next: ops/import.sh strava 1 --dry-run     (the number of the Strava ZIP)"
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

held_back() {
    echo "import: the real import is held back: nothing is imported for real until the Garmin importer and the"
    echo "merge exist. Run the dry run instead (it writes nothing): ops/import.sh strava $1 --dry-run"
    echo "(To import for real all the same, the deliberate switch is $REAL_SWITCH; see ops/README.md.)"
}

# remove_unpacked TARGET KEEP: the unpacked folder goes, unless KEEP is 1; either way the script says where it is
# when it stays.
remove_unpacked() {
    local target=$1 keep=$2
    as_app test -d "$target" </dev/null || return 0
    if ((keep == 1)); then
        echo "The unpacked files are kept in $target (delete them when you are done: rm -r $target)"
    elif as_app rm -rf -- "$target" </dev/null; then
        echo "The unpacked files were removed."
    else
        echo "The unpacked files could not be removed: they are in $target (delete them: rm -r $target)"
    fi
}

main() {
    local source="" selection="" mode="" keep=0 target stamp status=0 memory_gb=$DEFAULT_MEMORY_GB
    local -a limits=() athlete=()
    if (($# == 0)); then
        show_list
        exit 0
    fi
    case $1 in
        -h | --help)
            usage
            exit 0
            ;;
        strava)
            source=$1
            shift
            ;;
        garmin)
            echo "import: the Garmin importer is not built yet (the inventory of its export comes first)."
            exit 2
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
    [[ -n $source && -n $selection ]] || {
        usage
        exit 2
    }

    read_inbox
    select_archive "$selection"
    if [[ -z $mode ]]; then
        held_back "$NUMBER"
        exit 2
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
    as_app install -d -m 750 -- "$UNPACKED_DIR" </dev/null || {
        failed "import" "can't make $UNPACKED_DIR as the app user"
        exit 1
    }
    # Holding the lock, any ".partial-*" folder is left over from a run that was killed.
    as_app find "$UNPACKED_DIR" -maxdepth 1 -type d -name '.partial-*' -exec rm -rf -- {} + </dev/null || true

    stamp=$(date -u +%Y%m%dT%H%M%SZ)
    if as_app test -e "$UNPACKED_DIR/$stamp"; then
        sleep 1
        stamp=$(date -u +%Y%m%dT%H%M%SZ)
    fi
    target=$UNPACKED_DIR/$stamp

    trap 'systemctl stop "$UNIT" >/dev/null 2>&1 || true' INT TERM
    echo "Step 1 of 2: unpacking archive #$NUMBER (this can take a while for a big export)..."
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
        "$VENV/bin/trailden-engine" unpack --archive-from-stdin --into "$target" --number "$NUMBER" \
        "${limits[@]}" < <(printf '%s' "$INBOX_DIR/$NAME") || status=$?
    trap - INT TERM
    echo
    if ((status != 0)); then
        failed "import, step 1 (#$NUMBER)" "exit $status. The lines above say why, in fixed words and numbers; paste them."
        echo "If it says a limit was reached, run it again with the flag it names, for example: ops/import.sh strava $NUMBER $mode --max-total-gb 200"
        echo "If it stopped at exit 1 with no lines from the program above, it went over the memory limit: add --memory-gb 6"
        remove_unpacked "$target" "$keep"
        return "$status"
    fi
    ok "import, step 1 (#$NUMBER)"

    echo "Step 2 of 2: reading it as the app user ($mode)..."
    # A stop here can't stop the command (manage.sh starts it as a unit of its own), which may still be reading
    # the folder: so the folder is not removed, the script says where it is.
    trap 'echo; echo "import: stopped. The command may still be running; the unpacked files are in $target: delete them when it has ended: rm -r $target"; exit 130' INT TERM
    "$here/manage.sh" import_strava "$target" "$mode" --number "$NUMBER" "${athlete[@]}" </dev/null || status=$?
    trap - INT TERM
    echo
    if ((status == 0)); then
        ok "import, step 2 (#$NUMBER)"
        if [[ $mode == --dry-run ]]; then
            echo "Paste the report above (everything from TRAILDEN STRAVA IMPORT on): it holds counts and codes only."
        fi
    else
        failed "import, step 2 (#$NUMBER)" "exit $status. The lines above say why, in fixed words; paste them."
    fi
    remove_unpacked "$target" "$keep"
    return "$status"
}

main "$@"
