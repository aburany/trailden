"""``trailden-web route_check [--athlete-id N]``: how many outdoor routes were done again, and how often
(``training.route_check``). On the NAS: ``ops/manage.sh route_check``. It reads only, and prints counts and
fixed words: safe to paste. Whatever goes wrong leaves as a fixed code and a class name: an error's own words
could hold a position."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from trailden_web.core.models import Athlete
from trailden_web.training import route_check
from trailden_web.training.management.commands.import_strava import _whole_number

NAME = "route_check"


class Command(BaseCommand):
    help = "How many outdoor routes were done again, and how often. Reads only; prints counts."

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
        try:
            route_check.check(athlete, self._line)
        except Exception as exc:  # noqa: BLE001 (never its words or its traceback)
            raise CommandError(f"{NAME}: failed: internal_error (cause {type(exc).__name__})") from None

    def _line(self, text: str) -> None:
        self.stdout.write(text)
        self.stdout.flush()
