from __future__ import annotations

import pytest
from django.core.management import call_command
from django.db import IntegrityError, transaction

from trailden_web.core.models import Athlete


@pytest.mark.django_db
def test_the_migrations_are_committed() -> None:
    # Fails (SystemExit) when a model changed and its migration is missing.
    call_command("makemigrations", check_changes=True, dry_run=True, verbosity=0)


@pytest.mark.django_db
def test_an_email_is_unique() -> None:
    Athlete.objects.create(email="one@example.invalid")
    with pytest.raises(IntegrityError), transaction.atomic():
        Athlete.objects.create(email="one@example.invalid")


@pytest.mark.django_db
def test_the_database_refuses_an_email_that_is_not_lower_case() -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        Athlete.objects.create(email="One@example.invalid")


@pytest.mark.django_db
def test_an_athlete_has_a_creation_time_and_does_not_print_its_email() -> None:
    athlete = Athlete.objects.create(email="one@example.invalid")
    assert athlete.created_at is not None
    assert "one@example.invalid" not in str(athlete)
