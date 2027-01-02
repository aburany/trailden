"""The word that says something he sees has changed (``changes_read``): it moves with every kind of write to
what the pages show, never for another athlete's, and the lists of tables cover every table there is."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime

import pytest
from api_helpers import History, history_plan, load_history
from django.apps import apps
from django.db import connection
from pytest_django import DjangoAssertNumQueries

from trailden_web.core.models import Athlete
from trailden_web.training import changes_read, days
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityEdit,
    ActivityLoad,
    ActivityRoute,
    AthleteProfile,
    BestEffort,
    BodyMeasurement,
    Dismissal,
    GarminSync,
    HealthEntry,
    HomeCard,
    HomeSnooze,
    RawFile,
    SourceConnection,
    SourceRecord,
    ThresholdEntry,
)

TODAY = date(2026, 4, 2)
NOW = datetime(2026, 4, 2, 12, 0, tzinfo=UTC)


def word(athlete: Athlete, today: date = TODAY, outdated: bool = False) -> str:
    return changes_read.changed(athlete, today=today, outdated=outdated)


def test_every_table_is_either_asked_or_left_out_for_a_reason() -> None:
    """A new table must be put in one of the two lists: else a change of it would never reach an open page."""
    ours = set(apps.get_app_config("training").get_models())
    seen = {rows.model for rows in changes_read.seen(1)}
    assert seen | set(changes_read.NOT_SEEN) == ours
    assert not seen & set(changes_read.NOT_SEEN)


def _threshold(athlete: Athlete) -> None:
    ThresholdEntry.objects.create(athlete=athlete, key="ride.ftp", value=250.0, valid_from=NOW,
                                  basis="manual", confidence="high")


def _record(athlete: Athlete) -> None:
    Achievement.objects.create(
        athlete=athlete, activity=Activity.objects.of(athlete).first(), key="0" * 32, family="run",
        effort="distance:5k", period="all", start=NOW, day=TODAY, value=1500.0, score=1, rank_at_time=1,
        rank_now=1, engine_version="1", settings_version="1", found_at=NOW, announced=False, updated_at=NOW)


def _source(athlete: Athlete) -> None:
    source = SourceConnection.objects.create(athlete=athlete, kind="strava_archive")
    SourceRecord.objects.create(athlete=athlete, connection=source, source_id="1", name="A name",
                                activity=Activity.objects.of(athlete).first())


def _sql(table: str, change: str) -> Callable[[Athlete], None]:
    def write(athlete: Athlete) -> None:
        with connection.cursor() as cursor:  # behind the models' back, and no ``updated_at`` is touched
            cursor.execute(
                f"UPDATE {table} SET {change} WHERE id = (SELECT min(id) FROM {table} "  # noqa: S608 (ours)
                "WHERE athlete_id = %s)", [athlete.pk])
            assert cursor.rowcount == 1

    return write


CHANGES: dict[str, Callable[[Athlete], object]] = {
    "a workout's name": lambda a: ActivityEdit.objects.create(
        athlete=a, activity=Activity.objects.of(a).filter(edit=None).first(), name="Evening loop"),
    "the name again": _sql("training_activityedit", "name = 'Another'"),
    "a workout gone": lambda a: Activity.objects.of(a).filter(best_efforts=None).delete(),
    "a workout's own row": _sql("training_activity", "indoor = NOT indoor"),
    "a load": lambda a: ActivityLoad.objects.of(a).filter(
        pk=ActivityLoad.objects.of(a).first().pk).update(picked_points=1),  # type: ignore[union-attr]
    "best efforts": _sql("training_besteffort", "moving_s = moving_s + 1"),
    "a route": lambda a: ActivityRoute.objects.of(a).delete(),
    "a file": lambda a: RawFile.objects.of(a).filter(status="failed").delete(),
    "a record": _record,
    "a source's title": _source,
    "a threshold": _threshold,
    "a suggestion put away": lambda a: Dismissal.objects.create(athlete=a, key="ride.ftp", value=1.0, at=NOW),
    "a weight": lambda a: BodyMeasurement.objects.create(athlete=a, source="typed", day=TODAY, kilograms=70),
    "a value typed in on Health": lambda a: HealthEntry.objects.create(
        athlete=a, kind="height", day=TODAY, number=1, sealed=b"made up"),
    "a card on Home": lambda a: HomeCard.objects.create(athlete=a, key="swim"),
    "a word on a card": lambda a: HomeSnooze.objects.create(athlete=a, key="swim", at=NOW),
    "the home zone": lambda a: AthleteProfile.objects.create(athlete=a, home_time_zone="Asia/Tokyo"),
}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("change", CHANGES)
def test_every_change_moves_it_for_him_alone(owner: Athlete, change: str) -> None:
    """Each write is a transaction of its own, as in the app: the word is made of their numbers."""
    other = Athlete.objects.create(email="two@example.invalid")
    load_history(owner, history_plan())
    load_history(other, history_plan())
    mine, theirs = word(owner), word(other)
    assert word(owner) == mine  # nothing happened
    assert mine != theirs
    CHANGES[change](owner)
    assert word(owner) != mine
    assert word(other) == theirs


@pytest.mark.django_db
def test_midnight_and_out_of_date_numbers_move_it_and_a_sync_does_not(history: History) -> None:
    before = word(history.athlete)
    assert word(history.athlete, today=date(2026, 4, 3)) != before
    assert word(history.athlete, outdated=True) != before
    GarminSync.objects.create(athlete=history.athlete, last_run_at=NOW)  # every hour, with nothing new
    assert word(history.athlete) == before


@pytest.mark.django_db
def test_one_query_and_the_same_length_without_anything(
        history: History, django_assert_num_queries: DjangoAssertNumQueries) -> None:
    with django_assert_num_queries(1):
        found = word(history.athlete)
    empty = Athlete.objects.create(email="three@example.invalid")
    assert len(found) == len(word(empty)) == 16
    assert days.home_zone_of(empty)  # an athlete without a profile
    assert BestEffort.objects.of(history.athlete).exists()
