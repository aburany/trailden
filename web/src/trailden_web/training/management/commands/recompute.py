"""``trailden-web recompute``: work derived rows out again after an engine version bump.

Without options: for every athlete with workouts, every activity whose rows were made by another engine
version (or are missing) is read again from its raw file, failed files of another version are tried again,
and files still waiting are processed. ``--all`` does every activity, whatever its version. ``--athlete-id``
limits it to one athlete. ``--defer`` saves a job per athlete instead of working here. Idempotent: run twice,
the second run does nothing. Prints counts only.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from trailden_web.core.models import Athlete
from trailden_web.training import jobs, recompute


class Command(BaseCommand):
    help = "Work out again the rows made by another engine version (or all, --all). Prints counts only."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--athlete-id", type=int, default=None)
        parser.add_argument("--all", action="store_true", dest="everything",
                            help="every activity, not only those of another engine version")
        parser.add_argument("--defer", action="store_true", help="save a job per athlete instead")

    def handle(self, *args: Any, **options: Any) -> None:
        everything = bool(options["everything"])
        if options["athlete_id"] is not None:
            if not Athlete.objects.filter(pk=options["athlete_id"]).exists():
                raise CommandError("no athlete with that id")
            athlete_ids = [int(options["athlete_id"])]
        else:
            athlete_ids = recompute.athletes_with_data()
        for athlete_id in athlete_ids:
            if options["defer"]:
                jobs.recompute_stale.defer(athlete_id=athlete_id, everything=everything)
                self.stdout.write(f"athlete {athlete_id}: job saved")
            else:
                counts = recompute.recompute_stale(athlete_id, everything=everything)
                self.stdout.write(f"athlete {athlete_id}: {counts.line()}")
