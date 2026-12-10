"""``trailden-web import_garmin FOLDER --dry-run [--compare STRAVA-FOLDER]``: the Garmin archive importer
(``training/importers/garmin.py``).

``FOLDER`` is Garmin's export as ``trailden-engine unpack`` unpacked it; ``--compare`` names Strava's export,
unpacked the same way (``ops/import.sh`` does both steps on the NAS). **Only the dry run** (``--dry-run``,
always named): it reads the folder (and, with ``--compare``, Strava's) and, for the matching, the athlete's
stored files; **writes nothing** (no row, no file) and prints counts and fixed codes only, so the output can
be pasted.

The real import is of both exports at once (``trailden-web import_both --import-for-real``, importer part
4b; Ákos: both archives go in together). This command's old real switch
(``--real-import-before-the-merge``) is refused in fixed words (``both_exports_go_in_together``); the
importer's real path itself (``garmin.import_for_real``) is what the import of both calls.

The kind of each export is checked first, before anything is read: Garmin's folder must look like Garmin's
export, the compared one like Strava's, else a fixed refusal ("this looks like a Strava export", "... a
Garmin export", "... neither").

``--athlete-id`` picks the athlete; without it, the only one (none: the dry run says so; more than one: it
refuses). ``--number`` and ``--compare-number`` are the archives' numbers in the
inbox list, for the report.

Nothing it prints names a folder, a file, a workout's name, date, id or type: errors are fixed words and a
class name.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from trailden_web.core.models import Athlete
from trailden_web.training.importers import garmin, layout, strava
from trailden_web.training.importers.layout import ExportKind
from trailden_web.training.management.commands.import_strava import BOTH_TOGETHER, REAL_SWITCH, _whole_number

LOGGER = logging.getLogger("trailden_web.training")
NAME = "import_garmin"


class Command(BaseCommand):
    help = ("The dry run of a Garmin archive unpacked by 'trailden-engine unpack': writes nothing and prints "
            "counts only (--compare: against Strava's unpacked export too). (The real import is of both "
            "exports: import_both --import-for-real.)")

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("folder", type=Path, help="the unpacked Garmin export")
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--dry-run", action="store_true", help="write nothing; print counts and codes only")
        mode.add_argument(REAL_SWITCH, action="store_true", dest="real",
                          help="refused: the real import is of both exports (import_both)")
        parser.add_argument("--compare", type=Path, default=None,
                            help="the unpacked Strava export to compare with (dry run only)")
        parser.add_argument("--athlete-id", type=_whole_number, default=None)
        parser.add_argument("--number", type=_whole_number, default=1,
                            help="the archive's number in the report")
        parser.add_argument("--compare-number", type=_whole_number, default=None,
                            help="the Strava archive's number in the report")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            self._handle(options)
        except CommandError:
            raise
        except strava.ImportRefused as refused:
            raise CommandError(f"{NAME}: refused: {refused.code}") from None
        except Exception as exc:  # noqa: BLE001 - the last line of defence: a fixed code and the class name
            # An exception's text can quote a path or a value from the files (a file name holds an e-mail).
            LOGGER.error("garmin import failed: %s", type(exc).__name__)
            raise CommandError(f"{NAME}: internal_error ({type(exc).__name__})") from None

    def _handle(self, options: dict[str, Any]) -> None:
        if options["real"]:
            raise CommandError(f"{NAME}: {BOTH_TOGETHER}")
        number = options["number"]
        compare_folder: Path | None = options["compare"]
        compare_number = options["compare_number"] or (number + 1)
        # The kinds first: the inbox numbers shift when a ZIP is added, so a wrong number is refused before
        # the long reading.
        folder = Path(options["folder"])
        if folder.is_symlink() or not folder.is_dir():
            raise strava.ImportRefused("folder_missing")
        found = layout.kind_of(folder)
        if found is not ExportKind.GARMIN:
            raise CommandError(f"{NAME}: refused: {layout.refusal(number, found)}")
        if compare_folder is not None:
            if compare_folder.is_symlink() or not compare_folder.is_dir():
                raise strava.ImportRefused("compare_folder_missing")
            other = layout.kind_of(compare_folder)
            if other is not ExportKind.STRAVA:
                raise CommandError(f"{NAME}: refused: {layout.refusal(compare_number, other)}")
        athlete = self._athlete(options["athlete_id"])
        analysis = garmin.analyse(folder)
        compared = None
        if compare_folder is not None:
            compared = garmin.compare(analysis, strava.analyse(compare_folder))
        matched = garmin.match_stored(athlete.pk, analysis) if athlete is not None else None
        report = garmin.dry_run_report(analysis, matched, number=number, compared=compared,
                                       compare_number=compare_number if compare_folder is not None else None)
        self.stdout.write(report.to_text())

    @staticmethod
    def _athlete(athlete_id: int | None) -> Athlete | None:
        if athlete_id is not None:
            found = Athlete.objects.filter(pk=athlete_id).first()
            if found is None:
                raise CommandError(f"{NAME}: refused: no_such_athlete")
            return found
        athletes = list(Athlete.objects.order_by("pk")[:2])
        if len(athletes) > 1:
            raise CommandError(f"{NAME}: refused: athlete_ambiguous (give --athlete-id)")
        return athletes[0] if athletes else None
