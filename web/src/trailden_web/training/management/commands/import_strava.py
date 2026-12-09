"""``trailden-web import_strava FOLDER --dry-run``: the Strava archive importer
(``training/importers/strava.py``).

``FOLDER`` is the export as ``trailden-engine unpack`` unpacked it (``ops/import.sh`` does both steps on the
NAS). One of two modes, always named:

- ``--dry-run``: reads the folder and, for the matching, the athlete's stored files; **writes nothing** (no
  row, no file) and prints counts and fixed codes only, so the output can be pasted;
- ``--real-import-before-the-merge``: stores the files and the names (one ``ImportBatch`` of kind
  ``strava_archive``). Ákos' decision (8 Dec): nothing is imported for real until the Garmin importer and
  the merge exist, so this mode is held back by its own long name, and ``ops/import.sh`` refuses it unless
  given the same switch. After its counts it prints the merge against the stored workouts
  (``merge_entered.audit_text``: the audit's counts, and what still waits for the worker).

``--athlete-id`` picks the athlete; without it, the only one (none: the dry run says so, the real mode
refuses; more than one: both refuse). ``--number`` is the archive's number in the inbox list, for the report.

Nothing it prints names the folder, a file, a workout's name, date, id or type: errors are fixed words and a
class name.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from trailden_web.core.models import Athlete
from trailden_web.training import merge_entered
from trailden_web.training.importers import strava

LOGGER = logging.getLogger("trailden_web.training")
REAL_SWITCH = "--real-import-before-the-merge"


def _whole_number(text: str) -> int:
    if not text.isascii() or not text.isdigit() or len(text) > 9 or int(text) < 1:
        raise ValueError
    return int(text)


class Command(BaseCommand):
    help = ("Import a Strava archive unpacked by 'trailden-engine unpack'. --dry-run writes nothing and "
            f"prints counts only; {REAL_SWITCH} stores (held back until the Garmin importer and the merge "
            "exist).")

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("folder", type=Path, help="the unpacked export")
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--dry-run", action="store_true", help="write nothing; print counts and codes only")
        mode.add_argument(REAL_SWITCH, action="store_true", dest="real",
                          help="store the files and the names (held back: see ops/README.md)")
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
        athlete = self._athlete(options["athlete_id"], required=bool(options["real"]))
        analysis = strava.analyse(Path(options["folder"]))
        if options["real"]:
            assert athlete is not None  # _athlete refuses none for the real mode
            counts = strava.import_for_real(athlete, analysis)
            self.stdout.write(f"TRAILDEN STRAVA IMPORT, REAL: archive #{options['number']}")
            for key, value in counts.items():
                self.stdout.write(f"  {key}: {value}")
            # The merge against the stored workouts, with what still waits for the worker (importer part 4a).
            self.stdout.write(merge_entered.audit_text(athlete.pk))
            return
        matched = strava.match_stored(athlete.pk, analysis) if athlete is not None else None
        self.stdout.write(strava.dry_run_report(analysis, matched, number=options["number"]).to_text())

    @staticmethod
    def _athlete(athlete_id: int | None, *, required: bool) -> Athlete | None:
        if athlete_id is not None:
            found = Athlete.objects.filter(pk=athlete_id).first()
            if found is None:
                raise CommandError("import_strava: refused: no_such_athlete")
            return found
        athletes = list(Athlete.objects.order_by("pk")[:2])
        if len(athletes) > 1:
            raise CommandError("import_strava: refused: athlete_ambiguous (give --athlete-id)")
        if not athletes and required:
            raise CommandError("import_strava: refused: no_athlete")
        return athletes[0] if athletes else None
