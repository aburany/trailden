"""The background jobs. Procrastinate runs them from a queue kept in PostgreSQL.

The worker imports this module by itself (settings: ``PROCRASTINATE_IMPORT_PATHS``). Start it with
``trailden-web procrastinate worker``. The one job here is a heartbeat, so the status page can say when the
worker last did something. It also takes up the jobs of a worker that is gone (``lost_jobs``). The jobs of the
training app are in ``training/jobs.py``.
"""

from __future__ import annotations

import logging

from django.utils import timezone
from procrastinate.contrib.django import app

from trailden_web import lost_jobs
from trailden_web.core.models import WORKER_HEARTBEAT, WorkerHeartbeat

LOGGER = logging.getLogger("trailden_web.jobs")

HEARTBEAT_TASK = "trailden.heartbeat"
# Before everything that waits: after an import thousands of files may wait, and a lost job must not wait for
# them, nor the status page call a busy worker silent.
HEARTBEAT_PRIORITY = 100

# Every job holds its lock while it runs. The worker reads these defaults right after it imported this module.
app.worker_defaults["task_middleware"] = [*(app.worker_defaults.get("task_middleware") or ()),
                                          lost_jobs.holding]


@app.periodic(cron="* * * * *")
@app.task(name=HEARTBEAT_TASK, priority=HEARTBEAT_PRIORITY, retry=lost_jobs.AGAIN)
def heartbeat(timestamp: int) -> None:
    """Every minute: note that the worker fetched and ran a job, and take up the jobs of a worker that is
    gone. ``timestamp`` is the scheduled time."""
    WorkerHeartbeat.objects.update_or_create(name=WORKER_HEARTBEAT, defaults={"seen_at": timezone.now()})
    try:
        lost_jobs.take_up()
    except Exception as exc:  # noqa: BLE001 (the next minute tries again; a failed job each minute helps no one)
        LOGGER.error("the lost jobs could not be taken up: %s", type(exc).__name__)
