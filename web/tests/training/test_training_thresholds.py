"""Thresholds: typed in or accepted, each change recomputes exactly the activities from its valid_from on."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from django.db import transaction
from training_helpers import T0, days, queued, ride, run, run_jobs, store_and_process

from trailden_engine.errors import EngineError
from trailden_engine.load import Dismissal as EngineDismissal
from trailden_web.core.models import Athlete
from trailden_web.training import history, recompute, thresholds
from trailden_web.training.jobs import RECOMPUTE_LOAD_TASK
from trailden_web.training.models import (
    Activity,
    ActivityLoad,
    Dismissal,
    LoadRecomputeMark,
    ThresholdEntry,
)

EARLY = T0 - days(60)


def loads(athlete: Athlete) -> dict[datetime, ActivityLoad]:
    return {row.activity.start_time: row
            for row in ActivityLoad.objects.of(athlete).select_related("activity")}


@pytest.mark.django_db
def test_typing_a_value_recomputes_exactly_the_activities_from_its_valid_from_on(athlete: Athlete) -> None:
    thresholds.type_in(athlete, EARLY, {"ride.ftp": 250.0, "run.critical_speed": 3.5})
    d = T0 + days(1)
    store_and_process(athlete, ride(d - days(1)), ride(d), run(d + days(1)), ride(d + days(2)))
    before = loads(athlete)
    assert all(row.thresholds_valid_from == EARLY for row in before.values())

    thresholds.type_in(athlete, d, {"ride.ftp": 280.0})
    # One job, and no instant in its arguments (a job's arguments are logged).
    assert queued() == [(RECOMPUTE_LOAD_TASK, {"athlete_id": athlete.pk})]
    assert LoadRecomputeMark.objects.of(athlete).get().since == d
    assert run_jobs() == 1
    assert not LoadRecomputeMark.objects.of(athlete).exists()
    after = loads(athlete)
    recomputed = {start for start, row in after.items() if row.computed_at != before[start].computed_at}
    # Exactly from valid_from on (the activity starting at that very instant too), every sport.
    assert recomputed == {d, d + days(1), d + days(2)}
    assert after[d - days(1)].data == before[d - days(1)].data
    for start in (d, d + days(2)):  # a higher FTP: fewer points for the same ride
        assert after[start].thresholds_valid_from == d
        assert after[start].picked_points < before[start].picked_points
    # A run: recomputed too (the set in force changed), but FTP changes nothing of its points.
    assert after[d + days(1)].picked_points == before[d + days(1)].picked_points
    assert after[d + days(1)].data["methods"] == before[d + days(1)].data["methods"]


@pytest.mark.django_db
def test_accepting_a_suggestion_recomputes_from_its_monday_and_keeps_the_load_before(
        athlete: Athlete) -> None:
    thresholds.type_in(athlete, EARLY, {"ride.ftp": 250.0, "ride.max_hr": 188.0})
    monday = datetime(2026, 3, 9, tzinfo=UTC)  # the Monday after the two hard rides
    store_and_process(athlete, ride(T0 - days(7)), ride(T0, hard_watts=300),
                      ride(T0 + days(2), hard_watts=300), ride(monday + days(1)))
    open_now = thresholds.open_suggestions(athlete, monday + days(2))
    ftp = next(s for s in open_now if s.key == "ride.ftp")
    assert ftp.valid_from == monday
    assert ftp.value > 250.0
    before = loads(athlete)

    thresholds.accept(athlete, ftp)
    entry = ThresholdEntry.objects.of(athlete).get(key="ride.ftp", valid_from=monday)
    assert (entry.basis, entry.value, entry.suggestion_made_at) == ("accepted_suggestion", ftp.value, monday)
    run_jobs()
    after = loads(athlete)
    recomputed = {start for start, row in after.items() if row.computed_at != before[start].computed_at}
    assert recomputed == {monday + days(1)}
    assert after[monday + days(1)].thresholds_valid_from == monday
    for start in (T0 - days(7), T0, T0 + days(2)):
        assert after[start].data == before[start].data
    # Once accepted, it is no longer open.
    assert "ride.ftp" not in {s.key for s in thresholds.open_suggestions(athlete, monday + days(2))}


@pytest.mark.django_db
def test_the_same_input_gives_the_same_rows(athlete: Athlete) -> None:
    thresholds.type_in(athlete, EARLY, {"ride.ftp": 250.0, "run.critical_speed": 3.5, "run.max_hr": 190.0,
                                        "run.threshold_hr": 170.0})
    store_and_process(athlete, ride(T0), run(T0 + days(1)), run(T0 + days(2), fmt="gpx"))
    first = {start: (row.data, row.picked_points, row.thresholds_valid_from)
             for start, row in loads(athlete).items()}
    with transaction.atomic():
        assert recompute.recompute_load_since(athlete.pk, EARLY) == recompute.LoadRecompute(done=3)
    second = {start: (row.data, row.picked_points, row.thresholds_valid_from)
              for start, row in loads(athlete).items()}
    assert second == first


@pytest.mark.django_db
def test_a_change_the_engine_refuses_writes_nothing(athlete: Athlete) -> None:
    thresholds.type_in(athlete, EARLY, {"ride.max_hr": 188.0})
    store_and_process(athlete, ride(T0))
    rows = list(ThresholdEntry.objects.of(athlete).values())
    with pytest.raises(EngineError) as refused:  # a threshold heart rate over the max in force
        thresholds.type_in(athlete, T0, {"ride.threshold_hr": 200.0})
    assert refused.value.code.value == "invalid_input"
    assert list(ThresholdEntry.objects.of(athlete).values()) == rows
    assert queued() == []
    assert not LoadRecomputeMark.objects.of(athlete).exists()


@pytest.mark.django_db
def test_a_change_before_any_activity_saves_no_job(athlete: Athlete) -> None:
    thresholds.type_in(athlete, EARLY, {"ride.ftp": 250.0})
    assert queued() == []
    store_and_process(athlete, ride(T0))
    thresholds.type_in(athlete, T0 + days(1), {"ride.ftp": 260.0})  # after the only activity
    assert queued() == []


@pytest.mark.django_db
def test_a_dismissal_is_kept_and_leaves_the_suggestion_out(athlete: Athlete) -> None:
    thresholds.type_in(athlete, EARLY, {"ride.ftp": 250.0, "ride.max_hr": 188.0})
    store_and_process(athlete, ride(T0, hard_watts=300), ride(T0 + days(2), hard_watts=300))
    as_of = datetime(2026, 3, 11, tzinfo=UTC)
    ftp = next(s for s in thresholds.open_suggestions(athlete, as_of) if s.key == "ride.ftp")
    dismissed = thresholds.dismiss(athlete, ftp.key, ftp.value, as_of)
    assert history.dismissals_of(athlete) == (dismissed,)
    assert dismissed == EngineDismissal(ftp.key, ftp.value, as_of)
    assert Dismissal.objects.of(athlete).count() == 1
    assert "ride.ftp" not in {s.key for s in thresholds.open_suggestions(athlete, as_of)}
    assert Activity.objects.of(athlete).count() == 2  # and no load changed: nothing was queued
    assert queued() == []
