"""What the pages read of the fitness rows: a series with the rest days up to today, and each workout's part.

The rest days after the last stored day are worked out when read: they must be exactly the rows a full run up
to today would store, and reading writes nothing.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from django.db import transaction
from training_helpers import T0, days, ride, run, run_jobs, scratch, store_all, store_and_process

from trailden_engine.fitness import KEY_FITNESS, KEY_FORM, REASON_NOT_ENOUGH_FITNESS
from trailden_web.core.models import Athlete
from trailden_web.training import fitness, fitness_read, thresholds
from trailden_web.training.days import set_home_zone
from trailden_web.training.models import Activity, FitnessRecomputeMark, MetricSnapshot

D0 = T0.date()  # 2 March 2026


def day(n: int) -> date:
    return D0 + timedelta(days=n)


def snapshot(athlete: Athlete) -> list[tuple[object, ...]]:
    return list(MetricSnapshot.objects.of(athlete).order_by("id").values_list())


@pytest.mark.django_db
@pytest.mark.parametrize("scope", ["all", "sport:ride", "sport:run"])
def test_a_series_holds_the_stored_days_and_the_rest_days_up_to_today(athlete: Athlete, scope: str) -> None:
    store_and_process(athlete, ride(T0), run(T0 + days(2)))
    before = snapshot(athlete)
    today = day(8)
    found = fitness_read.series(athlete, day(-3), day(12), scope, today=today)
    assert snapshot(athlete) == before  # reading writes nothing

    assert [d.date for d in found.days] == [day(n) for n in range(9)]  # from the first workout to today
    assert [d.stored for d in found.days] == [True] * 3 + [False] * 6
    expected = [r for r in scratch(athlete, until=today) if r.scope == scope]
    assert list(found.rows) == sorted(expected, key=lambda r: (r.date, ("load", "fitness", "fatigue",
                                                                         "form").index(r.key)))
    assert found.up_to_date
    assert (found.today, found.first, found.last, found.scope) == (today, day(-3), day(12), scope)
    # A range inside the stored days, and one that is all rest days.
    assert [d.date for d in fitness_read.series(athlete, day(1), day(1), scope, today=today).days] == [day(1)]
    later = fitness_read.series(athlete, day(5), day(6), scope, today=today)
    assert [(d.date, d.stored) for d in later.days] == [(day(5), False), (day(6), False)]
    assert later.rows == tuple(r for r in found.rows if day(5) <= r.date <= day(6))


@pytest.mark.django_db
def test_no_day_after_today_is_made_up_but_a_stored_one_is_kept(athlete: Athlete) -> None:
    """On a trip east a workout's local day can be ahead of today at home: it is stored, and shown."""
    store_and_process(athlete, ride(T0), ride(T0 + days(4)))
    found = fitness_read.series(athlete, day(0), day(9), today=day(2))
    assert [d.date for d in found.days] == [day(n) for n in range(5)]
    assert all(d.stored for d in found.days)
    assert fitness_read.series(athlete, day(0), day(9), today=day(6)).days[-1].date == day(6)


@pytest.mark.django_db
def test_settled_and_not_enough_fitness_are_read_from_the_rows(athlete: Athlete) -> None:
    """One short run: the run's fitness never reaches the 5 points a sport's form needs, so the run has no
    form on any day, and says why. A number is settled once 126 days of history are behind it (fitness)."""
    store_and_process(athlete, run(T0))
    read = fitness_read.series(athlete, day(0), day(130), "sport:run", today=day(130))
    found = {d.date: d for d in read.days}
    first, early, almost, settled = found[day(0)], found[day(10)], found[day(124)], found[day(125)]
    assert first.value(KEY_FORM) is None
    assert first.form_reason == REASON_NOT_ENOUGH_FITNESS
    assert first.row(KEY_FORM) is None
    assert first.settled(KEY_FORM) is None  # no number, nothing to settle
    assert early.form_reason == REASON_NOT_ENOUGH_FITNESS
    assert first.settled("load") is True  # a day's load is a fact
    assert (early.settled(KEY_FITNESS), almost.settled(KEY_FITNESS), settled.settled(KEY_FITNESS)) == (
        False, False, True)
    assert settled.stored is False
    assert first.value(KEY_FITNESS) == first.row(KEY_FITNESS).value > 0  # type: ignore[union-attr]
    # The classic number always has a form (fitness minus fatigue), unsettled for a long time.
    classic = fitness_read.series(athlete, day(10), day(10), today=day(130)).days[0]
    assert classic.form_reason is None
    assert classic.value(KEY_FORM) is not None
    assert classic.settled(KEY_FORM) is False


@pytest.mark.django_db
def test_a_series_says_when_a_recompute_waits_or_its_rows_are_outdated(athlete: Athlete) -> None:
    assert fitness_read.series(athlete, day(0), day(5), today=day(5)).days == ()  # nothing yet
    store_and_process(athlete, ride(T0), ride(T0 + days(2)))
    assert fitness_read.series(athlete, day(0), day(5), today=day(5)).up_to_date
    with transaction.atomic():
        fitness.mark_from(athlete.pk, day(1))
    waiting = fitness_read.series(athlete, day(0), day(5), today=day(5))
    assert (waiting.pending, waiting.outdated, waiting.up_to_date) == (True, False, False)
    assert len(waiting.days) == 6  # still shown, rest days too

    MetricSnapshot.objects.of(athlete).update(model_version="0.0.0+0123456789abcdef")
    old = fitness_read.series(athlete, day(0), day(5), today=day(5))
    assert (old.pending, old.outdated) == (True, True)
    assert [d.date for d in old.days] == [day(0), day(1), day(2)]  # no rest day from rows of another model
    run_jobs()
    assert fitness_read.series(athlete, day(0), day(5), today=day(5)).up_to_date

    # A threshold change: its load recompute will change the rows, before any fitness mark exists.
    thresholds.type_in(athlete, T0 - days(1), {"ride.ftp": 280.0})
    assert not FitnessRecomputeMark.objects.of(athlete).exists()
    assert fitness_read.series(athlete, day(0), day(5), today=day(5)).pending
    run_jobs()
    assert fitness_read.series(athlete, day(0), day(5), today=day(5)).up_to_date
    # A file stored and not processed yet (an import that runs).
    store_all(athlete, run(T0 + days(4)))
    assert fitness_read.series(athlete, day(0), day(5), today=day(5)).pending
    run_jobs()
    assert fitness_read.series(athlete, day(0), day(5), today=day(5)).up_to_date


@pytest.mark.django_db
def test_today_is_the_athletes_local_today(athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    store_and_process(athlete, ride(T0))
    # 23:30 UTC on 10 March: already the 11th in Budapest, still the 10th in New York.
    monkeypatch.setattr(fitness_read.timezone, "now", lambda: datetime(2026, 3, 10, 23, 30, tzinfo=UTC))
    assert fitness_read.series(athlete, day(0), day(20)).today == date(2026, 3, 11)
    assert fitness_read.series(athlete, day(0), day(20)).days[-1].date == date(2026, 3, 11)
    set_home_zone(athlete, "America/New_York")
    assert fitness_read.series(athlete, day(0), day(20)).today == date(2026, 3, 10)


@pytest.mark.django_db
def test_a_bad_scope_key_or_range_is_refused(athlete: Athlete) -> None:
    for scope in ("ride", "sport:yoga", "sport:", "All"):
        with pytest.raises(ValueError, match="scope"):
            fitness_read.series(athlete, day(0), day(1), scope)
        with pytest.raises(ValueError, match="scope"):
            fitness_read.contributions_of(athlete, day(0), scope, KEY_FITNESS)
    with pytest.raises(ValueError, match="after the last"):
        fitness_read.series(athlete, day(2), day(1))
    with pytest.raises(ValueError, match="fitness or fatigue"):
        fitness_read.contributions_of(athlete, day(0), "all", KEY_FORM)
    with pytest.raises(TypeError):
        fitness_read.series("1", day(0), day(1))  # type: ignore[arg-type]


# ------------------------------------------------------------------ contributions


@pytest.mark.django_db
@pytest.mark.parametrize(("scope", "key"), [("all", "fitness"), ("sport:run", "fitness"),
                                            ("sport:run", "fatigue"), ("sport:ride", "fatigue")])
def test_the_contributions_add_up_to_the_value_and_name_the_activities(
        athlete: Athlete, other_athlete: Athlete, scope: str, key: str) -> None:
    store_and_process(athlete, ride(T0), run(T0 + days(1)), ride(T0 + days(3)), run(T0 + days(3)))
    store_and_process(other_athlete, run(T0 + days(2)))
    ids = set(Activity.objects.of(athlete).values_list("pk", flat=True))
    same_day = set(Activity.objects.of(athlete).filter(start_time=T0 + days(3)).values_list("pk", flat=True))
    today = day(9)
    for n in (0, 3, 9):  # the first day, a stored day, a rest day after the last workout
        parts = fitness_read.contributions_of(athlete, day(n), scope, key)
        assert parts is not None
        row = next(r for r in fitness_read.series(athlete, day(n), day(n), scope, today=today).rows
                   if r.key == key)
        assert parts.value == pytest.approx(row.value, rel=1e-12, abs=1e-12)
        assert parts.carried == 0.0
        assert sum(w.share for w in parts.workouts) == pytest.approx(row.value, rel=1e-12, abs=1e-12)
        assert {w.activity_id for w in parts.workouts} <= ids
        assert [w.share for w in parts.workouts] == sorted((w.share for w in parts.workouts), reverse=True)
        assert all(w.day <= day(n) and w.days_ago == (day(n) - w.day).days for w in parts.workouts)
    # On day 3 every workout so far adds to "all", with weight 1; the two of that day are 0 days ago.
    shares = fitness_read.contributions_of(athlete, day(3), "all", "fitness")
    assert shares is not None
    assert {w.activity_id for w in shares.workouts} == ids
    assert {w.activity_id for w in shares.workouts if w.days_ago == 0} == same_day
    assert all(w.weight == 1.0 for w in shares.workouts)
    # A ride's part in run fitness carries the cross weight.
    run_parts = fitness_read.contributions_of(athlete, day(3), "sport:run", "fitness")
    assert run_parts is not None
    assert {w.weight for w in run_parts.workouts} == {1.0, fitness.FITNESS_SETTINGS.cross_fitness}


@pytest.mark.django_db
def test_no_contributions_before_the_history_or_for_a_sport_without_load(athlete: Athlete) -> None:
    assert fitness_read.contributions_of(athlete, day(0), "all", KEY_FITNESS) is None  # no workout at all
    store_and_process(athlete, ride(T0 + days(2)))
    assert fitness_read.contributions_of(athlete, day(1), "all", KEY_FITNESS) is None
    assert fitness_read.contributions_of(athlete, day(2), "sport:run", KEY_FITNESS) is None
    assert fitness_read.contributions_of(athlete, day(2), "sport:ride", KEY_FITNESS) is not None
