"""The background jobs. Procrastinate runs them from a queue kept in PostgreSQL.

The worker imports this module by itself (settings: ``PROCRASTINATE_IMPORT_PATHS``). Start it with
``trailden-web procrastinate worker``. Until real jobs exist, the only one is a heartbeat, so the status
page can say when the worker last did something.
"""

from __future__ import annotations

from django.utils import timezone
from procrastinate.contrib.django import app

from trailden_web.core.models import WORKER_HEARTBEAT, WorkerHeartbeat

HEARTBEAT_TASK = "trailden.heartbeat"


@app.periodic(cron="* * * * *")
@app.task(name=HEARTBEAT_TASK)
def heartbeat(timestamp: int) -> None:
    """Every minute: note that the worker fetched and ran a job. ``timestamp`` is the scheduled time."""
    WorkerHeartbeat.objects.update_or_create(name=WORKER_HEARTBEAT, defaults={"seen_at": timezone.now()})
