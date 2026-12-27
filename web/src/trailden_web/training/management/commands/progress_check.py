"""``trailden-web progress_check [--athlete-id N]``: do the ranges of the page "Progress" fit the athlete's
own past, how many workouts of each sport can be compared, and why the others can't
(``training.progress_check``). On the NAS: ``ops/manage.sh progress_check``. It reads only, and prints counts,
shares and fixed words: safe to paste."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from trailden_web import clock
from trailden_web.core.models import Athlete
from trailden_web.training import progress_check
from trailden_web.training.management.commands.import_strava import _whole_number

NAME = "progress_check"


class Command(BaseCommand):
    help = "Do the ranges of the page Progress fit the athlete's own past? Reads only; prints counts."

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
        progress_check.check(athlete, clock.now(), self._line)

    def _line(self, text: str) -> None:
        self.stdout.write(text)
        self.stdout.flush()
