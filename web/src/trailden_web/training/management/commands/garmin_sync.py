"""``trailden-web garmin_sync --look``: what would the Garmin sync fetch? Asks Garmin for the list of recent
workouts only, downloads nothing and writes nothing, and prints counts: safe to paste. Run on the NAS as
``ops/manage.sh garmin_sync --look``, before the sync is turned on.

There is no other mode: the sync itself runs in the worker (the page "Settings" turns it on), so that no two
ever run at once.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from trailden_connectors.errors import ConnectorError, ErrorCode
from trailden_web.core.models import Athlete
from trailden_web.training import garmin_sync

HINTS = {
    ErrorCode.NO_KEY: "There is no key. Put one in with: ops/set-secret.sh garmin",
    ErrorCode.KEY_REJECTED: ("Garmin refused the key: it is wrong or has expired. Make a new one in Garmin "
                             "and put it in with: ops/set-secret.sh garmin"),
    ErrorCode.RATE_LIMITED: "Garmin says too many requests. Wait an hour before you try again.",
}


class Command(BaseCommand):
    help = "Count what the Garmin sync would fetch (--look): the list only, nothing is downloaded or written."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--look", action="store_true", required=True,
                            help="ask for the list of workouts and count (the only mode)")
        parser.add_argument("--athlete-id", type=int, default=None)

    def handle(self, *args: Any, **options: Any) -> None:
        athletes = Athlete.objects.order_by("pk")
        if options["athlete_id"] is not None:
            athletes = athletes.filter(pk=options["athlete_id"])
        found = list(athletes.values_list("pk", flat=True)[:2])
        if len(found) != 1:
            raise CommandError("no athlete" if not found else "more than one athlete: give --athlete-id")
        if garmin_sync.held(found[0]):
            raise CommandError("Garmin told the sync to wait, and the wait is not over (the page Settings "
                               "says until when). Nothing was asked.")
        try:
            counts = garmin_sync.look(found[0])
        except ConnectorError as error:
            hint = HINTS.get(error.code, "Paste these lines to Claude.")
            raise CommandError(f"FAILED: {error}\n{hint}") from None
        except Exception as exc:  # noqa: BLE001 (any other failure is ours: only its class name is shown)
            raise CommandError(f"FAILED: unexpected {type(exc).__name__}. Paste this to Claude.") from None
        self.stdout.write("Garmin sync, look first: only the list was asked for. Nothing was downloaded or "
                          "written.")
        for label in garmin_sync.LOOK_LINES:
            self.stdout.write(f"{label}: {counts.get(label, 0)}")
