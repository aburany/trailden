"""``trailden-web import_card FOLDER (--dry-run | --import-for-real)``: the nights of a ResMed card
(``training/importers/card.py``).

``FOLDER`` is the ZIP of the card as ``trailden-engine unpack`` unpacked it (``ops/import.sh card`` does both
steps on the NAS). One of two modes, always named:

- ``--dry-run`` reads the card and the stored nights and says what an import would do. It writes nothing.
- ``--import-for-real`` stores them, all together or, on any failure, none (``nights.store``). Run again it
  writes nothing.

Both print the same report, counts and fixed words only: it can be pasted. The kind of the archive is checked
before anything is read. The machine's clock is read in the athlete's home time zone.

``--athlete-id`` picks the athlete; without it, the only one (none: a dry run says so, a real one is refused;
more than one: refused).
"""

from __future__ import annotations

import contextlib
import logging
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from trailden_web.training import nights
from trailden_web.training.days import home_zone_of
from trailden_web.training.importers import card, layout, strava
from trailden_web.training.importers.layout import ExportKind
from trailden_web.training.management.commands import import_both
from trailden_web.training.management.commands.import_strava import _whole_number
from trailden_web.training.zones import DEFAULT_HOME_ZONE, checked_zone

LOGGER = logging.getLogger("trailden_web.training")
NAME = "import_card"
REAL_SWITCH = import_both.REAL_SWITCH


class Command(BaseCommand):
    help = ("The nights of a ResMed card unpacked by 'trailden-engine unpack'. --dry-run writes nothing; "
            f"{REAL_SWITCH} stores them. Prints counts and fixed words only.")

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("folder", type=Path, help="the unpacked card")
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--dry-run", action="store_true", help="write nothing; say what an import would do")
        mode.add_argument(REAL_SWITCH, action="store_true", dest="real", help="store the nights")
        parser.add_argument("--athlete-id", type=_whole_number, default=None)
        parser.add_argument("--number", type=_whole_number, default=1,
                            help="the archive's number in the report")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            self._handle(options)
        except CommandError:
            raise
        except strava.ImportRefused as refused:
            raise CommandError(f"{NAME}: refused: {refused.code}") from None
        except Exception as exc:  # noqa: BLE001 - the last line of defence: a fixed code and the class name
            # An exception's text can quote a path or a row: a night's date, or its numbers.
            LOGGER.error("card import failed: %s", type(exc).__name__)
            raise CommandError(f"{NAME}: internal_error ({type(exc).__name__})") from None

    def _handle(self, options: dict[str, Any]) -> None:
        folder, number, real = Path(options["folder"]), options["number"], bool(options["real"])
        if folder.is_symlink() or not folder.is_dir():
            raise strava.ImportRefused("folder_missing")
        found = layout.kind_of(folder)
        if found is not ExportKind.CARD:
            raise CommandError(f"{NAME}: refused: {layout.refusal(number, found, ExportKind.CARD)}")
        athlete = import_both.athlete_of(NAME, options["athlete_id"], required=real)
        home = checked_zone(DEFAULT_HOME_ZONE) if athlete is None else home_zone_of(athlete)
        reading = card.analyse(folder, home)
        # The report too: when it fails, nothing is stored, as the script says.
        with transaction.atomic() if real else contextlib.nullcontext():
            decision = None
            if athlete is not None:
                decision = (nights.store if real else nights.decide)(athlete, reading.nights)
            report = card.report(reading, decision, number=number, real=real)
        self.stdout.write(report)
