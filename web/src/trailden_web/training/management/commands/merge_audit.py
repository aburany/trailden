"""``trailden-web merge_audit [--athlete-id N]``: the merge against the stored workouts, printed again
(importer part 4b). What the real import of both prints at its end (``import_both --import-for-real``), for
when its wait for the worker ran out and its check was provisional, or after the repair: the files the
engine refused and those whose job failed, the athlete's failed jobs (all the queue still holds), the
merge's check (every count 0 once no job waits; above 0 then a job stopped, and a plain recompute repairs
it; ``two_existing_workouts`` that stays after that: two workouts that are one each carry an edit of his),
the jobs left (running ones with no living worker apart), the stored totals, the repair's command when
something needs it, and whether it is final (no job of the athlete waiting or running) or still provisional
(``import_both.after_the_jobs``).

It reads only, and prints counts and fixed words: safe to paste. On the NAS: ``ops/manage.sh merge_audit``.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from trailden_web.core.models import Athlete
from trailden_web.training.management.commands.import_both import after_the_jobs
from trailden_web.training.management.commands.import_strava import _whole_number

NAME = "merge_audit"
TITLE = "TRAILDEN MERGE AUDIT"


class Command(BaseCommand):
    help = ("The merge against the stored workouts (what the real import of both prints at its end), again. "
            "Reads only; prints counts.")

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--athlete-id", type=_whole_number, default=None)

    def handle(self, *args: Any, **options: Any) -> None:
        athlete_id = options["athlete_id"]
        if athlete_id is not None:
            athlete = Athlete.objects.filter(pk=athlete_id).first()
            if athlete is None:
                raise CommandError(f"{NAME}: refused: no_such_athlete")
        else:
            athletes = list(Athlete.objects.order_by("pk")[:2])
            if len(athletes) > 1:
                raise CommandError(f"{NAME}: refused: athlete_ambiguous (give --athlete-id)")
            if not athletes:
                raise CommandError(f"{NAME}: refused: no_athlete")
            athlete = athletes[0]
        self.stdout.write(TITLE)
        self.stdout.write(after_the_jobs(athlete.pk, None))
