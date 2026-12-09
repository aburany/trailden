"""``trailden-web import_both --strava STRAVA-FOLDER --garmin GARMIN-FOLDER --dry-run``: the dry run of both
exports together (importer part 4a, ``training/importers/both.py``).

The folders are the two exports as ``trailden-engine unpack`` unpacked them (``ops/import.sh both`` does both
steps on the NAS); they are named, so the order can't be mixed up. It prints each export's own dry run (as
``import_strava`` and ``import_garmin --compare`` do), then the merge section: the merge's rule over both
exports' records as the import would store them, as if both went into an empty database. **It writes
nothing** (no row, no file) and prints counts and fixed codes only, so the output can be pasted.

Only the dry run: without ``--dry-run`` it is refused (``dry_run_only``): the real import of both comes with
part 4b. The kinds are checked first, before anything is read: the Strava folder must look like Strava's
export and the Garmin folder like Garmin's, else the importers' fixed refusal ("archive #N: this looks like
a Garmin export", ...). ``--strava-number`` and ``--garmin-number`` are the archives' numbers in the inbox
list, for the report; ``--athlete-id`` as for the other two (each export's own dry run matches it against
what is stored).

Nothing it prints names a folder, a file, a workout's name, date, id or type: errors are fixed words and a
class name.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from trailden_web.core.models import Athlete
from trailden_web.training.importers import both, garmin, layout, strava
from trailden_web.training.importers.layout import ExportKind
from trailden_web.training.management.commands.import_strava import _whole_number

LOGGER = logging.getLogger("trailden_web.training")
NAME = "import_both"


class Command(BaseCommand):
    help = ("The dry run of both exports together (Strava's and Garmin's, each unpacked by 'trailden-engine "
            "unpack'): each export's own dry run, then the merge. Writes nothing; prints counts only.")

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--strava", type=Path, required=True, help="the unpacked Strava export")
        parser.add_argument("--garmin", type=Path, required=True, help="the unpacked Garmin export")
        parser.add_argument("--dry-run", action="store_true",
                            help="write nothing; print counts and codes only (the only mode)")
        parser.add_argument("--athlete-id", type=_whole_number, default=None)
        parser.add_argument("--strava-number", type=_whole_number, default=1,
                            help="the Strava archive's number in the report")
        parser.add_argument("--garmin-number", type=_whole_number, default=2,
                            help="the Garmin archive's number in the report")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            self._handle(options)
        except CommandError:
            raise
        except strava.ImportRefused as refused:
            raise CommandError(f"{NAME}: refused: {refused.code}") from None
        except Exception as exc:  # noqa: BLE001 - the last line of defence: a fixed code and the class name
            # An exception's text can quote a path or a value from the files (a file name holds an e-mail).
            LOGGER.error("import of both failed: %s", type(exc).__name__)
            raise CommandError(f"{NAME}: internal_error ({type(exc).__name__})") from None

    def _handle(self, options: dict[str, Any]) -> None:
        if not options["dry_run"]:
            raise CommandError(f"{NAME}: refused: dry_run_only (the real import of both comes with part 4b)")
        strava_number, garmin_number = options["strava_number"], options["garmin_number"]
        # The kinds first: the inbox numbers shift when a ZIP is added, so a wrong number is refused before
        # the long reading.
        folders = ((Path(options["strava"]), strava_number, ExportKind.STRAVA, "strava_folder_missing"),
                   (Path(options["garmin"]), garmin_number, ExportKind.GARMIN, "garmin_folder_missing"))
        for folder, number, wanted, missing in folders:
            if folder.is_symlink() or not folder.is_dir():
                raise strava.ImportRefused(missing)
            found = layout.kind_of(folder)
            if found is not wanted:
                raise CommandError(f"{NAME}: refused: {layout.refusal(number, found)}")
        athlete = self._athlete(options["athlete_id"])
        strava_analysis = strava.analyse(folders[0][0])
        garmin_analysis = garmin.analyse(folders[1][0])
        self.stdout.write(both.dry_run_text(
            strava_analysis, garmin_analysis,
            strava_matched=strava.match_stored(athlete.pk, strava_analysis) if athlete is not None else None,
            garmin_matched=garmin.match_stored(athlete.pk, garmin_analysis) if athlete is not None else None,
            strava_number=strava_number, garmin_number=garmin_number))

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
