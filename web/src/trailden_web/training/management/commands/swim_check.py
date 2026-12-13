"""``trailden-web swim_check [--athlete-id N]``: what the stored files of the athlete's swims hold, in counts,
before the swim records are fixed. On the NAS: ``ops/manage.sh swim_check``.

His swim records look wrong (100, 200 and 400 m tops no one swims; his recent pool 1500 m swims missing),
and the code suggests three causes: the FIT reader takes a pool swim's distance from the ``record`` messages
only, never from the ``length`` messages where a pool watch keeps it; the distance efforts run on the race
clock and spread a pool swim's distance jumps; and indoor and GPS swims set the same records. This command
tells which holds, without seeing a file: for his swims (the family the records use), by kind (pool: lap
swimming; with GPS; other: no file, or neither), by year and by the primary file's source and format, it
counts the workouts, the files read and not read (by fixed code), the FIT files whose records carry a
distance and those that carry none, the FIT files with ``length`` messages and their active and idle
lengths, the pool length the session names (25 m, 50 m, 25 yd, other) and the workouts with a stored best
effort for 100, 400 and 1500 m; then it compares the pool swims' times from their lengths with their stored
efforts (faster, the same within 1 s, slower; on swim time and on the race clock), says which kind of swim
holds each stored record and whether the best time from the lengths would beat it. The rules:
``training.swim_check``.

It reads only: no row is written, no job queued, no lock taken (the rows are read in a read-only transaction),
and each workout's primary file is read again from its stored copy, one at a time, at most
``swim_check.MAX_FILES`` (newest first), with a progress line every ``swim_check.PROGRESS_EVERY``. It prints
fixed words and counts only (never a time, a pace, a distance, a date finer than the year, a name or an id):
safe to paste.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from trailden_web.core.models import Athlete
from trailden_web.training import swim_check
from trailden_web.training.management.commands.import_strava import _whole_number

NAME = "swim_check"


class Command(BaseCommand):
    help = ("What the stored files of the athlete's swims hold, in counts (before the swim records are "
            "fixed). Reads only; prints counts.")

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
        swim_check.check(athlete.pk, self._line)

    def _line(self, text: str) -> None:
        """One line, at once: a progress line shows while the files are read."""
        self.stdout.write(text)
        self.stdout.flush()
