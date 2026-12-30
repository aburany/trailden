"""Command line: ``inspect FILE``, ``structure FILE``, ``inventory ARCHIVE --into FOLDER`` and
``unpack ARCHIVE --into FOLDER`` (or, instead of ARCHIVE, ``--archive-from-stdin``: the path is read from
standard input).

``inspect`` shows your numbers (start time, distance, heart rate...): for your eyes only.
``structure``, ``inventory``, ``unpack`` and every error report show no values: safe to paste. ``unpack``
only unpacks (the same rules and limits as ``inventory``), for an importer that reads the folder afterwards.
Nothing here ever echoes a path, a file name or a library's message: argument errors, failures and reports
hold fixed words, whole numbers and class names only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import sys
import threading
import traceback
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from types import FrameType
from typing import Any, NoReturn

from trailden_engine.archive import DEFAULT_LIMITS, ArchiveError, ArchiveErrorCode, ArchiveLimits, unpack
from trailden_engine.errors import EngineError
from trailden_engine.inventory import inventory_archive, report_paths
from trailden_engine.inventory.cardscan import rounded_mb
from trailden_engine.loading import load_path
from trailden_engine.pipeline import read_activity
from trailden_engine.readers.resmed import holds_a_card
from trailden_engine.structure import describe
from trailden_engine.version import ENGINE_VERSION


def _jsonable(value: object) -> object:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _inspect(path: Path) -> dict[str, object]:
    activity = read_activity(path)
    return {
        "note": "Contains your own values. Don't paste this; use 'structure' for a report you can share.",
        "format": activity.identity.format.value,
        "sport": activity.sport,
        "sub_sport": activity.sub_sport,
        "sport_family": activity.sport_family,
        "indoor": activity.indoor,
        "pause_source": activity.track.pause_source.value,
        "dropped": activity.track.dropped,
        "summary": asdict(activity.summary),
        "utc_offset_min": activity.utc_offset_min,  # where the watch was: your eyes only, like the rest here
        "device_totals": asdict(activity.device_totals),
        "seconds": len(activity.streams),
        "channels": sorted(activity.streams.channels),
        "engine_version": activity.engine_version,
    }


class _QuietParser(argparse.ArgumentParser):
    """argparse's own error text quotes the offending argument (a file name, a number): not here."""

    def error(self, message: str) -> NoReturn:
        self.exit(2, "trailden-engine: usage error (see --help)\n")


_MAX_PATH_BYTES = 4096  # PATH_MAX on Linux


def _path_from_stdin() -> Path | None:
    """The archive's path, read from standard input (ops/inventory.sh gives it there, so that the ZIP's name
    is not on the program's command line, which systemd writes to its journal and ``systemctl status`` shows;
    review 1-4, A10/N5). All of standard input is the path, byte for byte: nothing is stripped."""
    stream = getattr(sys.stdin, "buffer", None)
    if stream is None:
        return None
    try:
        raw = stream.read(_MAX_PATH_BYTES + 1)
    except OSError:
        return None
    if not raw or len(raw) > _MAX_PATH_BYTES or b"\0" in raw:
        return None
    return Path(os.fsdecode(raw))


def _whole_number(text: str) -> int:
    if not text.isascii() or not text.isdigit() or len(text) > 9 or int(text) < 1:
        raise argparse.ArgumentTypeError("a whole number from 1")
    return int(text)


# The folder names ops/inventory.sh gives: a UTC time, no one's name.
_STAMP_NAME = re.compile(r"\d{8}T\d{6}Z")
_KEPT_MESSAGE = "the unpacked files were kept; delete the folder when you no longer need it"
_PARTIAL_MESSAGE = ("a hidden .partial-* folder next to the unpacked folder could not be removed; "
                    "ops/inventory.sh removes it at its next run, or delete it by hand")


def _stop(signum: int, _frame: FrameType | None) -> None:
    """SIGTERM (systemd stopping the unit) and SIGHUP end the run the way Ctrl-C does, so the unpacking
    removes its hidden ``.partial-*`` folder on the way out instead of leaving it."""
    raise SystemExit(128 + signum)


def _kept(into: Path) -> dict[str, object]:
    """What to say when the unpacked tree is in place but the run did not finish: the folder's name when it is
    a time stamp (never a name someone chose), and a fixed sentence."""
    return {"unpacked_files_kept": True,
            "unpacked_folder": into.name if _STAMP_NAME.fullmatch(into.name) else None,
            "unpacked_files_note": _KEPT_MESSAGE}


def _partial_folders(into: Path) -> set[str]:
    """The hidden ``.partial-*`` folders next to the target (where the unpacking works), by name."""
    try:
        with os.scandir(into.parent) as entries:
            return {entry.name for entry in entries
                    if entry.name.startswith(".partial-") and entry.is_dir(follow_symlinks=False)}
    except OSError:
        return set()


def _left_behind(into: Path, before: set[str]) -> dict[str, object]:
    """What to say when this run's hidden folder is still there at the end (its removal failed, or was stopped
    by force). One that was there before the run is not this run's and is not mentioned."""
    if _partial_folders(into) - before:
        return {"partial_folder_left": True, "partial_folder_note": _PARTIAL_MESSAGE}
    return {}


def _limits(args: argparse.Namespace) -> ArchiveLimits:
    return DEFAULT_LIMITS.with_overrides(members=args.max_members, total_gb=args.max_total_gb,
                                         member_gb=args.max_member_gb, ratio=args.max_ratio)


def _inventory(args: argparse.Namespace) -> int:
    return _guarded(args, lambda kept, before: _run_inventory(args, _limits(args), kept, before))


def _unpack(args: argparse.Namespace) -> int:
    return _guarded(args, lambda kept, before: _run_unpack(args, _limits(args), kept, before))


def _guarded(args: argparse.Namespace, body: Callable[[list[bool], set[str]], int]) -> int:
    """Run ``body`` so that SIGTERM and SIGHUP end it like Ctrl-C, and say in fixed words what was left."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    before = _partial_folders(args.into)
    previous: dict[int, Any] = {}
    if threading.current_thread() is threading.main_thread():  # a handler can only be set there
        previous = {number: signal.signal(number, _stop) for number in (signal.SIGTERM, signal.SIGHUP)}
    kept: list[bool] = []  # not empty once the unpacked tree is in place
    try:
        return body(kept, before)
    except KeyboardInterrupt:
        _print_interrupted(args, kept, before)
        return 130
    except SystemExit as stop:
        _print_interrupted(args, kept, before)
        return int(stop.code) if isinstance(stop.code, int) else 1
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def _print_interrupted(args: argparse.Namespace, kept: list[bool], before: set[str]) -> None:
    report: dict[str, object] = {"archive": args.number, "error": "interrupted",
                                 "engine_version": ENGINE_VERSION}
    if kept:
        report.update(_kept(args.into))
    report.update(_left_behind(args.into, before))
    print(json.dumps(report, indent=2))


def _run_inventory(args: argparse.Namespace, limits: ArchiveLimits, kept: list[bool],
                   before: set[str]) -> int:
    try:
        inventory = inventory_archive(args.archive, args.into, number=args.number, limits=limits,
                                      after_unpack=lambda: kept.append(True))
        text = inventory.to_text()
        saved = True
        try:
            text_path, json_path = report_paths(args.into)
            text_path.write_text(text, encoding="utf-8")
            json_path.write_text(inventory.to_json(), encoding="utf-8")
        except OSError:
            saved = False
    except ArchiveError as error:
        print(json.dumps({"archive": args.number, **error.report(), **(_kept(args.into) if kept else {}),
                          **_left_behind(args.into, before)}, indent=2))
        if args.debug:
            traceback.print_exception(error, file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - the last line of defence: a fixed code and the class name
        print(json.dumps({"archive": args.number, "error": "internal_error", "cause_type": type(exc).__name__,
                          "engine_version": ENGINE_VERSION, **(_kept(args.into) if kept else {}),
                          **_left_behind(args.into, before)}, indent=2))
        if args.debug:
            traceback.print_exception(exc, file=sys.stderr)
        return 2
    sys.stdout.write(text)
    if _left_behind(args.into, before):
        print(f"\npartial_folder_left: {_PARTIAL_MESSAGE}.")
    if saved:
        print("\nThe report is saved next to the unpacked folder: its name + .inventory.txt and .json.")
        return 0
    print("\nThe report could not be saved next to the unpacked folder (write_failed).")
    return 3


def _run_unpack(args: argparse.Namespace, limits: ArchiveLimits, kept: list[bool], before: set[str]) -> int:
    try:
        try:
            size = args.archive.stat().st_size
        except OSError as exc:
            raise ArchiveError(ArchiveErrorCode.ARCHIVE_UNREADABLE, cause=exc) from exc
        result = unpack(args.archive, args.into, limits)
        kept.append(True)
    except ArchiveError as error:
        print(json.dumps({"archive": args.number, **error.report(), **_left_behind(args.into, before)},
                         indent=2))
        if args.debug:
            traceback.print_exception(error, file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - the last line of defence: a fixed code and the class name
        print(json.dumps({"archive": args.number, "error": "internal_error", "cause_type": type(exc).__name__,
                          "engine_version": ENGINE_VERSION, **(_kept(args.into) if kept else {}),
                          **_left_behind(args.into, before)}, indent=2))
        if args.debug:
            traceback.print_exception(exc, file=sys.stderr)
        return 2
    # The exact size of a ResMed card, with its number of nights, would tell the hours of use a night.
    card = holds_a_card(args.into)
    mb = rounded_mb if card else _whole_mb
    print(json.dumps({"archive": args.number, "unpacked": True, "archive_mb": mb(size),
                      "files": result.files, "folders": result.folders,
                      "nested_archives": result.nested_archives,
                      "nested_unreadable": result.nested_unreadable, "names_not_utf8": result.names_not_utf8,
                      "unpacked_mb": mb(result.bytes_written), **({"sizes_rounded_up": True} if card else {}),
                      "engine_version": ENGINE_VERSION, **_left_behind(args.into, before)}, indent=2))
    return 0


def _whole_mb(size: int) -> int:
    return (size + 500_000) // 1_000_000


def _archive_arguments(command: argparse.ArgumentParser, what: str) -> None:
    command.add_argument("archive", type=Path, nargs="?", help="the export ZIP (or --archive-from-stdin)")
    command.add_argument("--archive-from-stdin", action="store_true",
                         help="read the ZIP's path from standard input instead, the path exactly and "
                         "nothing after it (ops/inventory.sh and ops/import.sh: the ZIP's name is then not "
                         "on a command line, which systemd shows)")
    command.add_argument("--into", type=Path, required=True, help="a new, empty folder to unpack into")
    command.add_argument("--number", type=_whole_number, default=1, help=f"the archive's number in {what}")
    command.add_argument("--max-members", type=_whole_number, help="limit on ZIP members (default 250000)")
    command.add_argument("--max-total-gb", type=_whole_number, help="limit on unpacked GB (default 64)")
    command.add_argument("--max-member-gb", type=_whole_number, help="limit on one member, GB (default 8)")
    command.add_argument("--max-ratio", type=_whole_number, help="limit on unpacked bytes per compressed "
                         "byte (default 200)")


def main(argv: list[str] | None = None) -> int:
    parser = _QuietParser(prog="trailden-engine", description=__doc__,
                          formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--debug", action="store_true",
                        help="on errors, also print the full traceback (may contain values from the file)")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("inspect", "summary of one workout file (contains your values)"),
                       ("structure", "what the file is made of, no values (safe to paste)")):
        command = commands.add_parser(name, help=text)
        command.add_argument("file", type=Path)
    _archive_arguments(commands.add_parser("inventory", help="unpack an export ZIP and say what is in it, no "
                                           "values (safe to paste)"), "the report")
    _archive_arguments(commands.add_parser("unpack", help="only unpack an export ZIP (the inventory's rules "
                                           "and limits), for an importer; prints counts only"), "the output")
    args = parser.parse_args(argv)
    if args.command in ("inventory", "unpack"):
        if (args.archive is None) != args.archive_from_stdin:
            parser.error("give the archive, or --archive-from-stdin, not both")
        if args.archive_from_stdin:
            args.archive = _path_from_stdin()
            if args.archive is None:
                parser.error("no path on standard input")
        return _inventory(args) if args.command == "inventory" else _unpack(args)

    try:
        result = _inspect(args.file) if args.command == "inspect" else describe(load_path(args.file))
    except EngineError as error:
        print(json.dumps(error.report(), indent=2))
        if args.debug:
            traceback.print_exception(error, file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, default=_jsonable))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
