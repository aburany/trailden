from django.db import models
from django.db.models.functions import Lower


class Athlete(models.Model):
    """The person who trains. One row per email address, which Cloudflare Access has already checked."""

    email = models.EmailField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [  # noqa: RUF012 (Django reads this list; it is never changed)
            # Addresses are stored lower-cased, so "A@x" and "a@x" can never be two athletes.
            models.CheckConstraint(condition=models.Q(email=Lower("email")), name="athlete_email_lowercase"),
        ]

    def __str__(self) -> str:
        return f"Athlete {self.pk}"  # never the email: it would end up in logs


# The one row's name. The heartbeat job writes it, the status page reads it.
WORKER_HEARTBEAT = "worker"


class WorkerHeartbeat(models.Model):
    """When the background worker last ran its heartbeat job (see trailden_web.jobs).

    One row per name ("worker"). The status page reads it. Procrastinate's own worker table can't do
    this: a worker's row is deleted when it stops, and a stopped worker is exactly what we want to see.
    """

    name = models.CharField(max_length=32, unique=True)
    seen_at = models.DateTimeField()

    def __str__(self) -> str:
        return f"Heartbeat {self.name}"
