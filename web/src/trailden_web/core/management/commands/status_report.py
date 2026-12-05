"""``trailden-web status-report``: prints the report that the status page also shows, to paste in the chat.

Only counts, versions and fixed codes (see trailden_web/report.py). It prints every field even when the
database is down, so it works when the page can't.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from trailden_web.report import build_report
from trailden_web.status import collect_status


class Command(BaseCommand):
    help = "Print the status report (counts, versions and fixed codes only), to paste into the chat."

    def handle(self, *args: Any, **options: Any) -> None:
        self.stdout.write(build_report(collect_status()), ending="")
