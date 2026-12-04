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
