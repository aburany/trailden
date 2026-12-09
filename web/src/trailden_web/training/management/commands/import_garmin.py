"""``trailden-web import_garmin FOLDER --dry-run [--compare STRAVA-FOLDER]``: the Garmin archive importer
(``training/importers/garmin.py``).

``FOLDER`` is Garmin's export as ``trailden-engine unpack`` unpacked it; ``--compare`` names Strava's export,
unpacked the same way (``ops/import.sh`` does both steps on the NAS). One of two modes, always named:

- ``--dry-run``: reads the folder (and, with ``--compare``, Strava's) and, for the matching, the athlete's
  stored files; **writes nothing** (no row, no file) and prints counts and fixed codes only, so the output can
  be pasted;
- ``--real-import-before-the-merge``: stores the files, the names and the simple workouts (one
  ``ImportBatch`` of kind ``garmin_export``). Ákos' decision: nothing is imported for real until the merge
  exists, and then both archives go in together; so this mode is held back by its own long name (Strava's
  switch), and ``ops/import.sh`` refuses it unless given the same switch. ``--compare`` is the dry run's only.
  After its counts it prints the merge against the stored workouts (``merge_entered.audit_text``: the
  audit's counts, and what still waits for the worker).

The kind of each export is checked first, before anything is read: Garmin's folder must look like Garmin's
export, the compared one like Strava's, else a fixed refusal ("this looks like a Strava export", "... a
Garmin export", "... neither").

``--athlete-id`` picks the athlete; without it, the only one (none: the dry run says so, the real mode
refuses; more than one: both refuse). ``--number`` and ``--compare-number`` are the archives' numbers in the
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
from trailden_web.training import merge_entered
from trailden_web.training.importers import garmin, layout, strava
from trailden_web.training.importers.layout import ExportKind
from trailden_web.training.management.commands.import_strava import REAL_SWITCH, _whole_number

LOGGER = logging.getLogger("trailden_web.training")
NAME = "import_garmin"


class Command(BaseCommand):
    help = ("Import a Garmin archive unpacked by 'trailden-engine unpack'. --dry-run writes nothing and "
            "prints counts only (--compare: against Strava's unpacked export too); "
            f"{REAL_SWITCH} stores (held back until the merge exists).")

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("folder", type=Path, help="the unpacked Garmin export")
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--dry-run", action="store_true", help="write nothing; print counts and codes only")
        mode.add_argument(REAL_SWITCH, action="store_true", dest="real",
                          help="store the files, names and simple workouts (held back: see ops/README.md)")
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
        number = options["number"]
        compare_folder: Path | None = options["compare"]
        if compare_folder is not None and options["real"]:
            raise CommandError(f"{NAME}: refused: compare_is_for_the_dry_run")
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
        athlete = self._athlete(options["athlete_id"], required=bool(options["real"]))
        analysis = garmin.analyse(folder)
        if options["real"]:
            assert athlete is not None  # _athlete refuses none for the real mode
            counts = garmin.import_for_real(athlete, analysis)
            self.stdout.write(f"TRAILDEN GARMIN IMPORT, REAL: archive #{number}")
            for key, value in counts.items():
                self.stdout.write(f"  {key}: {value}")
            # The merge against the stored workouts, with what still waits for the worker (importer part 4a).
            self.stdout.write(merge_entered.audit_text(athlete.pk))
            return
        compared = None
        if compare_folder is not None:
            compared = garmin.compare(analysis, strava.analyse(compare_folder))
        matched = garmin.match_stored(athlete.pk, analysis) if athlete is not None else None
        report = garmin.dry_run_report(analysis, matched, number=number, compared=compared,
                                       compare_number=compare_number if compare_folder is not None else None)
        self.stdout.write(report.to_text())

    @staticmethod
    def _athlete(athlete_id: int | None, *, required: bool) -> Athlete | None:
        if athlete_id is not None:
            found = Athlete.objects.filter(pk=athlete_id).first()
            if found is None:
                raise CommandError(f"{NAME}: refused: no_such_athlete")
            return found
        athletes = list(Athlete.objects.order_by("pk")[:2])
        if len(athletes) > 1:
            raise CommandError(f"{NAME}: refused: athlete_ambiguous (give --athlete-id)")
        if not athletes and required:
            raise CommandError(f"{NAME}: refused: no_athlete")
        return athletes[0] if athletes else None
