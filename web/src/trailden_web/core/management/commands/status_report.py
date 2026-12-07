"""``trailden-web status-report``: prints the report that the status page also shows, to paste in the chat.

Only counts, versions and fixed codes (see trailden_web/report.py). It prints every field even when the
database is down, so it works when the page can't.

It runs **without Django's system checks** (review of 7.0, S1): one of them (``serving.check_frontend``,
``trailden_web.E001``) refuses a missing or broken build of the pages, and that is exactly when the report is
wanted (after a failed rollback, an interrupted install, a hand change). The report says it itself, as the
problem ``build_incomplete``. ``migrate``, ``check`` and the worker keep running the checks and stop on it.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from trailden_web.report import build_report
from trailden_web.status import collect_status


class Command(BaseCommand):
    help = "Print the status report (counts, versions and fixed codes only), to paste into the chat."
    requires_system_checks: list[str] = []  # noqa: RUF012 (Django's own attribute: the report must run anyway)

    def handle(self, *args: Any, **options: Any) -> None:
        self.stdout.write(build_report(collect_status()), ending="")
