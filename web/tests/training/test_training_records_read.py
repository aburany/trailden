"""What the pages read of records, streaks and totals (step 5c): ``records_read``.

Records are read from the stored entries; streaks and totals are worked out on read from the columns of the
stored best efforts. Each read is held to the engine's own result over the full stored rows (their jsonb),
made here independently.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from training_helpers import (
    ORIGIN,
    T0,
    days,
    fresh_records,
    ride,
    run_jobs,
    stage_a_items,
    store_all,
    store_and_process,
)

from trailden_engine.records import RecordEntry, RecordSettings, streaks_of, totals_of
from trailden_engine.testing.synth import Leg, Scenario, to_fit, to_gpx
from trailden_web.core.models import Athlete
from trailden_web.training import recompute, records, records_read, thresholds
from trailden_web.training.days import home_zone_of, set_home_zone
from trailden_web.training.models import Achievement, Activity, ActivityLoad, BestEffort

H = 3600
ONE_K = "distance:1k"


def fast_run(start: datetime, speed: float, *, minutes: int = 20, fmt: str = "fit", **extra: Any) -> bytes:
    scenario = Scenario((Leg(minutes * 60, speed, 150, cadence=84),), "running", start=start, origin=ORIGIN,
                        **extra)
    return {"fit": to_fit, "gpx": to_gpx}[fmt](scenario)


def tables(athlete: Athlete) -> tuple[object, ...]:
    """Everything a read could write."""
    return (list(Achievement.objects.of(athlete).order_by("id").values()),
            list(BestEffort.objects.of(athlete).order_by("id").values()))


def top_of(found: list[RecordEntry], family: str, period: str, effort: str) -> list[RecordEntry]:
    """The fresh entries a records page shows for one effort: rank now 3 or better, best first."""
    rows = [e for e in found
            if (e.family, e.period, e.effort) == (family, period, effort) and e.rank_now <= 3]
    return sorted(rows, key=lambda e: (e.rank_now, e.start, e.key))


# ------------------------------------------------------------------ records


@pytest.mark.django_db
def test_a_familys_records_are_todays_best_three_of_every_effort_all_time_and_in_a_year(
        athlete: Athlete) -> None:
    speeds = (3.2, 3.6, 3.4, 3.0, 3.5)
    store_and_process(athlete, *(fast_run(T0 + days(n), s) for n, s in enumerate(speeds)),
                      fast_run(datetime(2025, 12, 2, 7, tzinfo=UTC), 3.8), ride(T0, minutes=30))
    before = tables(athlete)
    fresh = fresh_records(athlete)
    found = records_read.family_records(athlete, "run")
    assert (found.family, found.period, found.freshness.up_to_date) == ("run", "all", True)
    efforts = [e.effort for e in found.efforts]
    assert efforts[:3] == ["distance:400m", ONE_K, "distance:1mile"]  # shortest first, as the settings
    assert efforts[-2:] == ["longest:distance", "longest:moving_time"]  # flat runs: no climbing
    seconds = [int(e.rsplit(":", 1)[1]) for e in efforts if e.startswith("duration:")]
    assert seconds == sorted(seconds)
    assert len(seconds) > 1
    for listed in found.efforts:
        assert [r.entry for r in listed.records] == top_of(fresh, "run", "all", listed.effort)
    by_start = {a.pk: a.start_time for a in Activity.objects.of(athlete)}
    one_k = next(e for e in found.efforts if e.effort == ONE_K).records
    assert [round(1000 / (r.entry.value), 1) for r in one_k] == [3.8, 3.6, 3.5]
    assert [r.entry.rank_now for r in one_k] == [1, 2, 3]
    assert all(r.activity_id in by_start and r.found_at and not r.announced for r in one_k)

    in_2026 = records_read.family_records(athlete, "run", 2026)
    assert in_2026.period == "year:2026"
    assert [round(1000 / r.entry.value, 1) for r in next(e for e in in_2026.efforts
                                                          if e.effort == ONE_K).records] == [3.6, 3.5, 3.4]
    for listed in in_2026.efforts:
        assert [r.entry for r in listed.records] == top_of(fresh, "run", "year:2026", listed.effort)
    in_2025 = records_read.family_records(athlete, "run", 2025)
    assert {r.entry.ref for e in in_2025.efforts for r in e.records} == {
        a for a, start in by_start.items() if start.year == 2025}
    assert records_read.family_records(athlete, "swim").efforts == ()
    assert records_read.family_records(athlete, "ride").efforts != ()
    with pytest.raises(ValueError, match="family"):
        records_read.family_records(athlete, "yoga")
    with pytest.raises(ValueError, match="year"):
        records_read.family_records(athlete, "run", 0)
    assert tables(athlete) == before  # reading writes nothing


@pytest.mark.django_db
def test_an_activitys_entries_are_its_badges(athlete: Athlete, other_athlete: Athlete) -> None:
    store_and_process(athlete, fast_run(T0, 3.0), fast_run(T0 + days(1), 3.4), fast_run(T0 + days(2), 3.2))
    third = Activity.objects.of(athlete).get(start_time=T0 + days(2))
    found = records_read.activity_entries(athlete, third.pk)
    assert found.activity_id == third.pk
    one_k = [r.entry for r in found.records if r.entry.effort == ONE_K]
    assert [(e.period, e.rank_at_time, e.rank_now) for e in one_k] == [("all", 2, 2), ("year:2026", 2, 2)]
    assert {r.entry for r in found.records} == {e for e in fresh_records(athlete) if e.ref == third.pk}
    periods = [r.entry.period for r in found.records]
    assert periods == sorted(periods, key=lambda p: (p != "all", p))  # all-time first
    store_and_process(other_athlete, fast_run(T0, 3.0))
    theirs = Activity.objects.of(other_athlete).get()
    assert records_read.activity_entries(athlete, theirs.pk).records == ()  # never another athlete's
    with pytest.raises(TypeError):
        records_read.activity_entries(athlete, str(third.pk))  # type: ignore[arg-type]


@pytest.mark.django_db
def test_new_entries_are_the_announced_ones_newest_first(athlete: Athlete,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    now = T0 + days(30)
    monkeypatch.setattr(records, "clock", lambda: now - days(1))
    store_and_process(athlete, fast_run(T0, 3.0), fast_run(now - days(3), 3.2))  # old, and a fresh one
    first = Activity.objects.of(athlete).get(start_time=now - days(3))
    monkeypatch.setattr(records, "clock", lambda: now)
    store_and_process(athlete, fast_run(now - days(1), 3.4))
    second = Activity.objects.of(athlete).get(start_time=now - days(1))

    listed = records_read.new_entries(athlete, now=now)
    assert listed.since == now - records.FRESH_WITHIN
    refs = [r.activity_id for r in listed.records]
    assert set(refs) == {first.pk, second.pk}
    assert refs == sorted(refs, key=lambda ref: ref != second.pk)  # found last, listed first
    assert all(r.announced for r in listed.records)
    expected = {e.key for e in fresh_records(athlete) if e.ref in (first.pk, second.pk)}
    assert {r.entry.key for r in listed.records} == expected
    assert {r.activity_id for r in records_read.new_entries(athlete, now, now=now).records} == {second.pk}
    assert len(records_read.new_entries(athlete, now=now, limit=2).records) == 2
    assert records_read.new_entries(athlete, now + days(1), now=now).records == ()
    with pytest.raises(ValueError, match="aware"):
        records_read.new_entries(athlete, datetime(2026, 1, 1))  # a naive time
    with pytest.raises(ValueError, match="limit"):
        records_read.new_entries(athlete, limit=0)


# ------------------------------------------------------------------ streaks


@pytest.mark.django_db
def test_streaks_are_the_engines_over_the_stored_rows_for_the_local_today(athlete: Athlete) -> None:
    """Days T0 to T0+2 (three in a row), then T0+4 and T0+5 (two). 23:30 UTC is the next day in Budapest."""
    store_and_process(athlete, *(fast_run(T0 + days(n), 3.2) for n in (0, 1, 2, 4)),
                      fast_run(T0 + days(5), 3.2, minutes=5),  # five minutes: not a workout day
                      fast_run(T0 + days(5) + timedelta(hours=2), 3.2, minutes=10))  # with it: one
    before = tables(athlete)
    now = T0 + days(5) + timedelta(hours=16, minutes=30)  # 23:30 UTC: 00:30 on T0+6 in Budapest
    found = records_read.streaks(athlete, now=now)
    expected = streaks_of(stage_a_items(athlete), home_zone_of(athlete), now, records.STREAK_SETTINGS)
    assert found.streaks == expected
    assert found.streaks.today == (T0 + days(6)).date()
    assert (found.streaks.days_current.length, found.streaks.days_longest.length) == (2, 3)
    assert not found.streaks.today_counts  # today has not begun with a workout: the streak is not broken
    assert found.freshness.up_to_date
    # In New York it is still T0+5 at that instant (18:30): today counts.
    set_home_zone(athlete, "America/New_York")
    run_jobs()
    assert records_read.streaks(athlete, now=now).streaks.today_counts
    assert records_read.streaks(athlete, now=now + days(2)).streaks.days_current.length == 0
    assert tables(athlete) == before


# ------------------------------------------------------------------ totals


@pytest.mark.django_db
def test_totals_are_the_engines_for_the_range_with_the_stored_points(athlete: Athlete) -> None:
    """Workouts at the ends of weeks, months and years, in the home zone and on a trip."""
    thresholds.type_in(athlete, datetime(2025, 11, 1, tzinfo=UTC), {
        "ride.ftp": 250.0, "run.critical_speed": 3.5, "run.max_hr": 190.0, "run.threshold_hr": 170.0})
    starts = [
        datetime(2025, 12, 28, 22, 30, tzinfo=UTC),  # Sunday 23:30 in Budapest: the week of 22 December
        datetime(2025, 12, 31, 23, 30, tzinfo=UTC),  # 00:30 on 1 January 2026 in Budapest (GPX: no offset)
        datetime(2026, 1, 31, 12, tzinfo=UTC),
        datetime(2026, 2, 1, 3, tzinfo=UTC),  # 22:00 on 31 January on a trip west (UTC-5, recorded)
        datetime(2026, 3, 1, 22, 30, tzinfo=UTC),  # Sunday 23:30 in Budapest
        datetime(2026, 3, 2, 7, tzinfo=UTC),
    ]
    files_ = [fast_run(starts[0], 3.2), fast_run(starts[1], 3.3, fmt="gpx"), ride(starts[2], minutes=30),
              fast_run(starts[3], 3.1, utc_offset_s=-5 * H), fast_run(starts[4], 3.4),
              ride(starts[5], minutes=40)]
    store_and_process(athlete, *files_)
    before = tables(athlete)
    engine = totals_of(stage_a_items(athlete), home_zone_of(athlete))

    def expected(period: str, first: date, last: date, scope: str) -> tuple[object, ...]:
        low, high = records_read.period_start(period, first), records_read.period_start(period, last)
        return tuple(t for t in engine
                     if t.period == period and t.scope == scope and low <= t.first_day <= high)

    ranges = [(date(2025, 12, 28), date(2025, 12, 28)), (date(2025, 12, 29), date(2026, 1, 1)),
              (date(2026, 1, 31), date(2026, 2, 1)), (date(2026, 2, 2), date(2026, 3, 1)),
              (date(2026, 3, 2), date(2026, 3, 2)), (date(2025, 1, 1), date(2026, 12, 31))]
    for period in ("week", "month", "year"):
        for scope in ("all", "sport:run", "sport:ride", "sport:swim"):
            for first, last in ranges:
                found = records_read.totals(athlete, period, first, last, scope)
                assert found.totals == expected(period, first, last, scope), (period, scope, first, last)
                assert found.first == records_read.period_start(period, first)
    weeks = records_read.totals(athlete, "week", date(2025, 12, 22), date(2026, 1, 4)).totals
    assert [(t.first_day, t.count) for t in weeks] == [(date(2025, 12, 22), 1), (date(2025, 12, 29), 1)]
    january = records_read.totals(athlete, "month", date(2026, 1, 1), date(2026, 1, 1)).totals
    assert [(t.count, t.without_points) for t in january] == [(3, 0)]  # 1 January, the ride, the trip's run
    points = dict(ActivityLoad.objects.of(athlete).values_list("activity__start_time", "picked_points"))
    assert january[0].points == math.fsum(points[s] for s in starts[1:4])
    years = records_read.totals(athlete, "year", date(2025, 1, 1), date(2026, 1, 1)).totals
    assert sum(t.count for t in years) == len(starts)
    # A workout without a load row adds no points and says so.
    ActivityLoad.objects.of(athlete).filter(activity__start_time=starts[2]).delete()
    january = records_read.totals(athlete, "month", date(2026, 1, 1), date(2026, 1, 1)).totals
    assert [(t.count, t.without_points) for t in january] == [(3, 1)]
    assert january[0].points == math.fsum(points[s] for s in (starts[1], starts[3]))
    for wrong in (("day", date(2026, 1, 1), date(2026, 1, 1), "all"),
                  ("week", date(2026, 1, 1), date(2026, 1, 1), "sport:yoga"),
                  ("week", date(2026, 1, 2), date(2026, 1, 1), "all")):
        with pytest.raises(ValueError):  # noqa: PT011 (each refusal has its own words)
            records_read.totals(athlete, *wrong)
    assert tables(athlete)[0] == before[0]


# ------------------------------------------------------------------ up to date


@pytest.mark.django_db
def test_freshness_says_whether_something_waits_or_rows_are_outdated(athlete: Athlete,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    store_and_process(athlete, fast_run(T0, 3.2), ride(T0 + days(1), minutes=30))
    assert records_read.freshness(athlete) == records_read.Freshness(pending=False, outdated=False)
    store_all(athlete, fast_run(T0 + days(2), 3.4))  # not processed yet
    assert records_read.family_records(athlete, "run").freshness.pending
    run_jobs()
    assert records_read.freshness(athlete).up_to_date
    thresholds.type_in(athlete, T0, {"ride.ftp": 280.0})  # the points of the totals will change
    assert records_read.totals(athlete, "week", T0.date(), T0.date()).freshness.pending
    run_jobs()
    BestEffort.objects.of(athlete).filter(family="ride").update(engine_version="0.0.0-old")
    assert records_read.streaks(athlete).freshness == records_read.Freshness(pending=False, outdated=True)
    BestEffort.objects.of(athlete).filter(family="ride").delete()  # an activity without them
    run_jobs()
    assert records_read.freshness(athlete).outdated
    recompute.recompute_stale(athlete.pk)  # what the next update does
    run_jobs()
    assert records_read.freshness(athlete).up_to_date
    monkeypatch.setattr(records, "RECORD_SETTINGS", RecordSettings(max_rank=4))  # entries of other settings
    activity = Activity.objects.of(athlete).first()
    assert activity is not None
    assert records_read.activity_entries(athlete, activity.pk).freshness == records_read.Freshness(
        pending=False, outdated=True)
