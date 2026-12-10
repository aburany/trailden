"""``trailden-web import_strava FOLDER --dry-run``: the Strava archive importer
(``training/importers/strava.py``).

``FOLDER`` is the export as ``trailden-engine unpack`` unpacked it (``ops/import.sh`` does both steps on the
NAS). **Only the dry run** (``--dry-run``, always named): it reads the folder and, for the matching, the
athlete's stored files; **writes nothing** (no row, no file) and prints counts and fixed codes only, so the
output can be pasted.

The real import is of both exports at once (``trailden-web import_both --import-for-real``, importer part
4b; Ákos: both archives go in together). This command's old real switch
(``--real-import-before-the-merge``) is refused in fixed words (``both_exports_go_in_together``); the
importer's real path itself (``strava.import_for_real``) is what the import of both calls.

``--athlete-id`` picks the athlete; without it, the only one (none: the dry run says so; more than one: it
refuses). ``--number`` is the archive's number in the inbox list, for the report.

Nothing it prints names the folder, a file, a workout's name, date, id or type: errors are fixed words and a
class name.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from trailden_web.core.models import Athlete
from trailden_web.training.importers import strava

LOGGER = logging.getLogger("trailden_web.training")

# The single-export real mode is gone (importer part 4b; Ákos: both archives go in together): the switch is
# still known, so that giving it is answered in fixed words and not as an unknown argument.
REAL_SWITCH = "--real-import-before-the-merge"
BOTH_TOGETHER = ("refused: both_exports_go_in_together (one export alone is never imported for real: "
                 "ops/import.sh both --strava N --garmin M --import-for-real)")


def _whole_number(text: str) -> int:
    if not text.isascii() or not text.isdigit() or len(text) > 9 or int(text) < 1:
        raise ValueError
    return int(text)


class Command(BaseCommand):
    help = ("The dry run of a Strava archive unpacked by 'trailden-engine unpack': writes nothing and prints "
            "counts only. (The real import is of both exports: import_both --import-for-real.)")

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("folder", type=Path, help="the unpacked export")
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--dry-run", action="store_true", help="write nothing; print counts and codes only")
        mode.add_argument(REAL_SWITCH, action="store_true", dest="real",
                          help="refused: the real import is of both exports (import_both)")
        parser.add_argument("--athlete-id", type=_whole_number, default=None)
        parser.add_argument("--number", type=_whole_number, default=1,
                            help="the archive's number in the report")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            self._handle(options)
        except CommandError:
            raise
        except strava.ImportRefused as refused:
            raise CommandError(f"import_strava: refused: {refused.code}") from None
        except Exception as exc:  # noqa: BLE001 - the last line of defence: a fixed code and the class name
            # The last line of defence: an exception's text can quote a path or a value from the files.
            LOGGER.error("strava import failed: %s", type(exc).__name__)
            raise CommandError(f"import_strava: internal_error ({type(exc).__name__})") from None

    def _handle(self, options: dict[str, Any]) -> None:
        if options["real"]:
            raise CommandError(f"import_strava: {BOTH_TOGETHER}")
        athlete = self._athlete(options["athlete_id"])
        analysis = strava.analyse(Path(options["folder"]))
        matched = strava.match_stored(athlete.pk, analysis) if athlete is not None else None
        self.stdout.write(strava.dry_run_report(analysis, matched, number=options["number"]).to_text())

    @staticmethod
    def _athlete(athlete_id: int | None) -> Athlete | None:
        if athlete_id is not None:
            found = Athlete.objects.filter(pk=athlete_id).first()
            if found is None:
                raise CommandError("import_strava: refused: no_such_athlete")
            return found
        athletes = list(Athlete.objects.order_by("pk")[:2])
        if len(athletes) > 1:
            raise CommandError("import_strava: refused: athlete_ambiguous (give --athlete-id)")
        return athletes[0] if athletes else None
