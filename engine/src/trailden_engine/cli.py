"""Command line: ``inspect FILE``, ``structure FILE`` and ``inventory ARCHIVE --into FOLDER``.

``inspect`` shows your numbers (start time, distance, heart rate...): for your eyes only.
``structure``, ``inventory`` and every error report show no values: safe to paste. Nothing here ever
echoes a path, a file name or a library's message: argument errors, failures and reports hold fixed words,
whole numbers and class names only.
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import NoReturn

from trailden_engine.archive import DEFAULT_LIMITS, ArchiveError
from trailden_engine.errors import EngineError
from trailden_engine.inventory import inventory_archive, report_paths
from trailden_engine.loading import load_path
from trailden_engine.pipeline import read_activity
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
        "device_totals": asdict(activity.device_totals),
        "seconds": len(activity.streams),
        "channels": sorted(activity.streams.channels),
        "engine_version": activity.engine_version,
    }


class _QuietParser(argparse.ArgumentParser):
    """argparse's own error text quotes the offending argument (a file name, a number): not here."""

    def error(self, message: str) -> NoReturn:
        self.exit(2, "trailden-engine: usage error (see --help)\n")


def _whole_number(text: str) -> int:
    if not text.isascii() or not text.isdigit() or len(text) > 9 or int(text) < 1:
        raise argparse.ArgumentTypeError("a whole number from 1")
    return int(text)


def _inventory(args: argparse.Namespace) -> int:
    limits = DEFAULT_LIMITS.with_overrides(members=args.max_members, total_gb=args.max_total_gb,
                                           member_gb=args.max_member_gb, ratio=args.max_ratio)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        inventory = inventory_archive(args.archive, args.into, number=args.number, limits=limits,
                                      lenient_headers=args.lenient_headers)
        text = inventory.to_text()
        saved = True
        try:
            text_path, json_path = report_paths(args.into)
            text_path.write_text(text, encoding="utf-8")
            json_path.write_text(inventory.to_json(), encoding="utf-8")
        except OSError:
            saved = False
    except ArchiveError as error:
        print(json.dumps({"archive": args.number, **error.report()}, indent=2))
        if args.debug:
            traceback.print_exception(error, file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - the last line of defence: a fixed code and the class name
        print(json.dumps({"archive": args.number, "error": "internal_error", "cause_type": type(exc).__name__,
                          "engine_version": ENGINE_VERSION}, indent=2))
        if args.debug:
            traceback.print_exception(exc, file=sys.stderr)
        return 2
    sys.stdout.write(text)
    if saved:
        print("\nThe report is saved next to the unpacked folder: its name + .inventory.txt and .json.")
        return 0
    print("\nThe report could not be saved next to the unpacked folder (write_failed).")
    return 3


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
    inventory = commands.add_parser("inventory", help="unpack an export ZIP and say what is in it, no values "
                                    "(safe to paste)")
    inventory.add_argument("archive", type=Path)
    inventory.add_argument("--into", type=Path, required=True, help="a new, empty folder to unpack into")
    inventory.add_argument("--number", type=_whole_number, default=1,
                           help="the archive's number in the report")
    inventory.add_argument("--max-members", type=_whole_number, help="limit on ZIP members (default 250000)")
    inventory.add_argument("--max-total-gb", type=_whole_number, help="limit on unpacked GB (default 64)")
    inventory.add_argument("--max-member-gb", type=_whole_number, help="limit on one member, GB (default 8)")
    inventory.add_argument("--max-ratio", type=_whole_number, help="limit on unpacked bytes per compressed "
                           "byte (default 200)")
    inventory.add_argument("--lenient-headers", action="store_true",
                           help="confirm a CSV header when 90 %% of its cells are name-shaped, not all")
    args = parser.parse_args(argv)
    if args.command == "inventory":
        return _inventory(args)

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
