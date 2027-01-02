"""Stage B of the records: milestones, the Eddington number, and the best month and year.

The histories are plain stage-A results written by hand (``records_helpers.made``); expected numbers are
worked out by hand, and every sum is held to ``totals_of``, the numbers the pages show. Everything is made up.
"""

from __future__ import annotations

import json
import math
import random
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import accumulate
from zoneinfo import ZoneInfo

import pytest
from records_helpers import item, made, refused, stored

from trailden_engine.records import (
    HistoryItem,
    MilestoneLadder,
    Milestones,
    MilestoneStep,
    SportMilestones,
    milestones_of,
    totals_of,
)
from trailden_engine.records.milestones import (
    EVEREST,
    LADDERS,
    MEASURE_SQUARES,
    SQUARE_GOALS,
    goal_name,
    ladders_of,
    squares_ladder,
    steps_before,
)
from trailden_engine.version import ENGINE_VERSION

BUDAPEST = ZoneInfo("Europe/Budapest")
NOW = datetime(2026, 6, 20, 18, tzinfo=UTC)


def at(year: int, month: int, day: int, hour: int = 8, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def of(found: Milestones, scope: str) -> SportMilestones:
    (one,) = [s for s in found.sports if s.scope == scope]
    return one


def ladder(found: Milestones, scope: str, measure: str) -> MilestoneLadder:
    (one,) = [found_ladder for found_ladder in of(found, scope).ladders if found_ladder.measure == measure]
    return one


def steps(one: MilestoneLadder) -> list[tuple[int, date, int]]:
    return [(s.goal, s.day, s.ref) for s in one.steps]


def daily(family: str, distances: Iterable[float | None], *, ref: int = 1, climb_m: float | None = 100.0,
          moving_s: int = 3600) -> list[HistoryItem]:
    """One workout a day of these distances, from Monday 5 January 2026 on."""
    return [item(ref + n, made(at(2026, 1, 5) + timedelta(days=n), family, distance_m=distance,
                               climb_m=climb_m, moving_s=moving_s)) for n, distance in enumerate(distances)]


# ================================================================ milestones


def test_a_step_is_reached_by_the_workout_that_brings_the_sum_to_it() -> None:
    rides = daily("ride", [40_000.0, 59_999.0, 1.0, 160_000.0, 20_000.0], climb_m=500.0)
    found = milestones_of(rides, UTC, NOW)
    distance = ladder(found, "sport:ride", "distance")
    # 99,999 m after two rides; the third brings exactly the last metre. The fourth passes 250 km.
    assert steps(distance) == [(100_000, date(2026, 1, 7), 3), (250_000, date(2026, 1, 8), 4)]
    assert (distance.total, distance.next_goal, distance.missing) == (280_000.0, 500_000, 220_000.0)
    climb = ladder(found, "sport:ride", "climb")
    assert steps(climb) == [(1000, date(2026, 1, 6), 2), (2500, date(2026, 1, 9), 5)]
    assert (climb.next_goal, climb.missing) == (5000, 2500.0)
    count = ladder(found, "sport:ride", "workouts")
    assert (steps(count), count.total, count.next_goal, count.missing) == ([], 5.0, 10, 5.0)
    # One workout can pass several steps at once.
    far = ladder(milestones_of(daily("run", [260_000.0]), UTC, NOW), "sport:run", "distance")
    assert steps(far) == [(goal, date(2026, 1, 5), 1) for goal in (50_000, 100_000, 250_000)]
    assert found.engine_version == ENGINE_VERSION


def test_the_ladders_of_each_sport() -> None:
    assert LADDERS["all"]["workouts"][:9] == (10, 25, 50, 100, 250, 500, 1000, 2500, 5000)
    assert LADDERS["all"]["moving_time"][:3] == (36_000, 90_000, 180_000)
    first = {scope: {m: goals[0] for m, goals in found.items()} for scope, found in LADDERS.items()}
    assert first == {
        "all": {"workouts": 10, "moving_time": 36_000},  # no distance: swim and ride kilometres don't add up
        "sport:ride": {"workouts": 10, "distance": 100_000, "climb": 1000},
        "sport:run": {"workouts": 10, "distance": 50_000, "climb": 1000},
        "sport:walk_hike": {"workouts": 10, "distance": 50_000, "climb": 1000},
        "sport:swim": {"workouts": 10, "distance": 10_000},
        "sport:row": {"workouts": 10, "distance": 50_000},
    }
    for scope in ("sport:strength", "sport:ski", "sport:other", "sport:multisport"):
        assert list(ladders_of(scope)) == ["workouts"]
    for found in LADDERS.values():
        for goals in found.values():
            assert list(goals) == sorted(set(goals))
    refused(lambda: ladders_of("sport:jogging"))
    # Everest is a named step between 5,000 and 10,000 m, of climbing only.
    climb = LADDERS["sport:walk_hike"]["climb"]
    assert climb[:6] == (1000, 2500, 5000, 8849, 10_000, 25_000)
    assert goal_name("climb", 8849) == EVEREST == "everest"
    assert goal_name("climb", 5000) is None
    assert goal_name("distance", 8849) is None
    hikes = daily("walk_hike", [12_000.0] * 9, climb_m=1000.0)
    assert steps(ladder(milestones_of(hikes, UTC, NOW), "sport:walk_hike", "climb"))[-1] == (
        8849, date(2026, 1, 13), 9)


def test_two_workouts_on_one_day_and_any_order_given() -> None:
    """The one that started first reaches the step; two that start together: the lower ``ref``."""
    morning, evening = made(at(2026, 3, 1, 7), "swim", distance_m=6000.0), made(
        at(2026, 3, 1, 18), "swim", distance_m=5000.0)
    for given in ([item(9, morning), item(2, evening)], [item(2, evening), item(9, morning)]):
        assert steps(ladder(milestones_of(given, UTC, NOW), "sport:swim", "distance")) == [
            (10_000, date(2026, 3, 1), 2)]
    twins = [item(ref, made(at(2026, 3, 1), "swim", distance_m=10_000.0)) for ref in (5, 3)]
    assert steps(ladder(milestones_of(twins, UTC, NOW), "sport:swim", "distance"))[0][2] == 3
    assert milestones_of(twins, UTC, NOW) == milestones_of(twins[::-1], UTC, NOW)


def test_the_day_is_the_workouts_own_local_day() -> None:
    late = [item(1, made(at(2026, 3, 1, 23, 30), "run", distance_m=60_000.0)),  # 2 March 00:30 in Budapest
            item(2, made(at(2026, 3, 9, 3, 30), "run", offset_min=-240, distance_m=50_000.0))]  # 8 March
    assert steps(ladder(milestones_of(late, BUDAPEST, NOW), "sport:run", "distance")) == [
        (50_000, date(2026, 3, 2), 1), (100_000, date(2026, 3, 8), 2)]


def test_a_workout_added_or_taken_out_later_moves_the_day() -> None:
    runs = daily("run", [20_000.0] * 5)
    assert steps(ladder(milestones_of(runs, UTC, NOW), "sport:run", "distance")) == [
        (50_000, date(2026, 1, 7), 3), (100_000, date(2026, 1, 9), 5)]
    older = item(50, made(at(2025, 7, 1), "run", distance_m=20_000.0))
    assert steps(ladder(milestones_of([*runs, older], UTC, NOW), "sport:run", "distance")) == [
        (50_000, date(2026, 1, 6), 2), (100_000, date(2026, 1, 8), 4)]
    assert steps(ladder(milestones_of(runs[1:], UTC, NOW), "sport:run", "distance")) == [
        (50_000, date(2026, 1, 8), 4)]


def test_a_step_is_reached_when_the_shown_total_reaches_it() -> None:
    """Added one by one seven swims end a rounding short of 10 km, and the other seven a rounding over.
    The step follows the total the pages show (``fsum``), and so does the workout that reached it."""
    short = [1388.6, 1314.1, 1704.6, 2501.1, 196.9, 1637.8, 1256.9]
    over = [204.4, 286.1, 1287.3, 1280.3, 663.2, 917.5, 5361.199999999999]
    assert list(accumulate(short))[-1] < 10_000.0 == math.fsum(short)
    assert list(accumulate(over))[-1] == 10_000.0 > math.fsum(over)
    exact = ladder(milestones_of(daily("swim", [*short, 50.0]), UTC, NOW), "sport:swim", "distance")
    assert steps(exact) == [(10_000, date(2026, 1, 11), 7)]
    assert steps(ladder(milestones_of(daily("swim", over), UTC, NOW), "sport:swim", "distance")) == []
    later = ladder(milestones_of(daily("swim", [*over, 50.0]), UTC, NOW), "sport:swim", "distance")
    assert steps(later) == [(10_000, date(2026, 1, 12), 8)]


def test_the_last_step_of_a_ladder_has_no_next() -> None:
    last = LADDERS["sport:swim"]["distance"][-1]
    found = ladder(milestones_of(daily("swim", [float(last)]), UTC, NOW), "sport:swim", "distance")
    assert (found.next_goal, found.missing, found.steps[-1].goal) == (None, None, last)


# ================================================================ the Eddington number


def eddington(found: Milestones, scope: str) -> tuple[int, int, int] | None:
    one = of(found, scope).eddington
    return None if one is None else (one.number, one.unit_m, one.days_missing)


def test_the_eddington_number_by_hand() -> None:
    # Days of 3, 4, 4.9, 5 and 20 km: four days with at least 4 km (4, 4.9, 5, 20). For 5: two days have it.
    runs = daily("run", [3000.0, 4000.0, 4900.0, 5000.0, 20_000.0])
    assert eddington(milestones_of(runs, UTC, NOW), "sport:run") == (4, 1000, 3)
    # Swims in units of 100 m: 24, 25, 30 -> three days with at least 300 m.
    swims = daily("swim", [2400.0, 2500.0, 3000.0])
    assert eddington(milestones_of(swims, UTC, NOW), "sport:swim") == (3, 100, 1)
    assert eddington(milestones_of(daily("run", [900.0]), UTC, NOW), "sport:run") == (0, 1000, 1)
    assert eddington(milestones_of(daily("ride", [None]), UTC, NOW), "sport:ride") == (0, 1000, 1)
    for family in ("strength", "ski", "row", "other", "multisport"):
        assert eddington(milestones_of(daily(family, [9000.0]), UTC, NOW), f"sport:{family}") is None
    assert eddington(milestones_of(runs, UTC, NOW), "all") is None


def test_the_eddington_number_is_of_days_not_of_workouts() -> None:
    """Two rides to work of 1.5 km make a day of 3 km; a day is the local one."""
    there_and_back = [item(n * 2 + k, made(at(2026, 2, 2 + n, 7 + 10 * k), "ride", distance_m=1500.0))
                      for n in range(3) for k in range(2)]
    assert eddington(milestones_of(there_and_back, UTC, NOW), "sport:ride") == (3, 1000, 4)
    # At UTC+10 the ride of 17:00 UTC is on the next day: 1.5, 3, 3 and 1.5 km.
    apart = [replace(i, efforts=replace(i.efforts, utc_offset_min=600)) for i in there_and_back]
    assert eddington(milestones_of(apart, UTC, NOW), "sport:ride") == (2, 1000, 1)


def test_the_eddington_number_against_its_definition() -> None:
    rng = random.Random(4)  # noqa: S311 (made-up test data, not a secret)
    for family, unit in (("ride", 1000), ("swim", 100)):
        history = [item(ref, made(at(2025, 1, 1) + timedelta(hours=rng.randrange(400 * 24)), family,
                                  distance_m=rng.uniform(0.0, 90.0) * unit)) for ref in range(300)]
        days: dict[date, list[float]] = {}
        for one in history:
            days.setdefault(one.efforts.start.date(), []).append(one.efforts.distance_m or 0.0)

        def with_at_least(units: int, sums: dict[date, list[float]] = days, metres: int = unit) -> int:
            return sum(1 for parts in sums.values() if math.fsum(parts) >= units * metres)

        number = max(n for n in range(200) if with_at_least(n) >= n)
        assert number > 20
        assert eddington(milestones_of(history, UTC, NOW), f"sport:{family}") == (
            number, unit, number + 1 - with_at_least(number + 1))


# ================================================================ the best month and year


def test_the_best_month_and_year_with_this_one_next_to_them() -> None:
    history = [
        item(1, made(at(2024, 5, 3), "ride", distance_m=80_000.0)),
        item(2, made(at(2024, 5, 9), "ride", distance_m=70_000.0)),
        item(3, made(at(2025, 5, 9), "ride", distance_m=150_000.0)),  # as much: the earlier month stays
        item(4, made(at(2025, 7, 9), "ride", distance_m=90_000.0)),
        item(5, made(at(2026, 6, 2), "ride", distance_m=30_000.0)),
        item(6, made(at(2026, 2, 2), "ride", distance_m=20_000.0)),
        item(7, made(at(2026, 6, 3), "strength", distance_m=None, climb_m=None, moving_s=2400)),
        item(8, made(at(2026, 4, 3), "strength", distance_m=None, climb_m=None, moving_s=3000)),
    ]
    found = milestones_of(history, UTC, NOW)
    assert found.today == date(2026, 6, 20)
    ride = of(found, "sport:ride").bests
    assert ride is not None
    assert ride.to_dict() == {
        "measure": "distance",
        "month": {"first_day": "2024-05-01", "value": 150_000.0},
        "year": {"first_day": "2025-01-01", "value": 240_000.0},
        "this_month": {"first_day": "2026-06-01", "value": 30_000.0},
        "this_year": {"first_day": "2026-01-01", "value": 50_000.0},
    }
    strength = of(found, "sport:strength").bests
    assert strength is not None  # no distances: by moving time
    assert (strength.measure, strength.month.first_day, strength.month.value) == (
        "moving_time", date(2026, 4, 1), 3000.0)
    assert strength.this_month.value == 2400.0
    assert of(found, "all").bests is None
    # Next month nothing is in it yet: zero, not the last one that holds something.
    july = of(milestones_of(history, UTC, at(2026, 7, 1)), "sport:ride").bests
    assert july is not None
    assert (july.this_month.first_day, july.this_month.value) == (date(2026, 7, 1), 0.0)
    assert july.this_year.value == 50_000.0
    # Treadmills without a distance: a run's best is by time then; ``other`` is a mixture: always by time.
    for family, distance in (("run", None), ("other", 9000.0), ("multisport", 9000.0)):
        one = of(milestones_of(daily(family, [distance]), UTC, NOW), f"sport:{family}").bests
        assert one is not None
        assert one.measure == "moving_time"
    assert of(milestones_of(daily("strength", [None], moving_s=0), UTC, NOW), "sport:strength").bests is None


def test_today_is_the_streaks_today() -> None:
    tokyo = [item(1, made(at(2026, 6, 30, 16), "run", offset_min=540, distance_m=8000.0))]  # 1 July there
    found = milestones_of(tokyo, BUDAPEST, at(2026, 6, 30, 17))
    assert found.today == date(2026, 7, 1)
    bests = of(found, "sport:run").bests
    assert bests is not None
    assert bests.this_month == bests.month


# ================================================================ the whole answer


def test_every_number_is_one_of_the_totals() -> None:
    rng = random.Random(9)  # noqa: S311 (made-up test data, not a secret)
    families = ("run", "ride", "swim", "walk_hike", "strength", "row", "ski", "other")
    history = []
    for ref in range(1200):
        family = rng.choice(families)
        history.append(item(ref, made(
            at(2022, 1, 1) + timedelta(minutes=rng.randrange(4 * 365 * 24 * 60)), family,
            offset_min=rng.choice([None, None, 60, -300, 540]),
            distance_m=None if family == "strength" else rng.uniform(500.0, 90_000.0) + 0.1,
            moving_s=rng.randrange(600, 20_000), climb_m=rng.choice([None, rng.uniform(0.0, 1500.0)]))))
    found = milestones_of(history, BUDAPEST, NOW)
    totals = totals_of(history, BUDAPEST)
    assert [s.scope for s in found.sports] == ["all", *(f"sport:{f}" for f in (
        "ride", "run", "swim", "walk_hike", "ski", "row", "other", "strength"))]
    for one in found.sports:
        periods = {(t.period, t.first_day): t for t in totals if t.scope == one.scope}
        years = [t for t in periods.values() if t.period == "year"]
        for measured in one.ladders:
            value = {"workouts": "count", "distance": "distance_m", "climb": "climb_m",
                     "moving_time": "moving_s"}[measured.measure]
            assert measured.total == pytest.approx(math.fsum(getattr(t, value) for t in years), rel=1e-12)
            assert [s.goal for s in measured.steps] == [
                goal for goal in ladders_of(one.scope)[measured.measure] if goal <= measured.total]
            for step in measured.steps:  # with the workout the sum has reached it, without it it hasn't
                own = [i for i in history if one.scope in ("all", f"sport:{i.efforts.family}")]
                own.sort(key=lambda i: (i.efforts.start, i.ref))
                upto = [i.ref for i in own].index(step.ref)
                for end, reached in ((upto + 1, True), (upto, False)):
                    before = sum(getattr(t, value) for t in totals_of(own[:end], BUDAPEST)
                                 if t.period == "year" and t.scope == one.scope)
                    assert (before >= step.goal) is reached
        if one.bests is not None:
            value = "distance_m" if one.bests.measure == "distance" else "moving_s"
            for period, best in (("month", one.bests.month), ("year", one.bests.year)):
                sums = [getattr(t, value) for t in periods.values() if t.period == period]
                assert best.value == max(sums) == getattr(periods[(period, best.first_day)], value)
    shuffled = history[:]
    rng.shuffle(shuffled)
    assert milestones_of(shuffled, BUDAPEST, NOW) == found
    assert milestones_of([item(i.ref, stored(i.efforts)) for i in history], BUDAPEST, NOW) == found


def test_nothing_without_workouts_strict_json_and_no_value_in_a_repr() -> None:
    assert milestones_of([], UTC, NOW).sports == ()
    history = [*daily("ride", [123_456.7] * 3), *daily("strength", [None], ref=70)]
    found = milestones_of(history, UTC, NOW)
    assert [s.scope for s in found.sports] == ["all", "sport:ride", "sport:strength"]
    assert Milestones.from_dict(json.loads(json.dumps(found.to_dict(), allow_nan=False))) == found
    ride = of(found, "sport:ride")
    assert ride.eddington is not None
    assert ride.bests is not None
    said = [repr(one) for one in (found, *found.sports, *ride.ladders, ride.ladders[1].steps[0],
                                  ride.eddington, ride.bests, ride.bests.month)]
    assert not [text for text in said if any(char.isdigit() for char in text)]


def test_what_is_not_a_history_is_refused() -> None:
    history = daily("ride", [120_000.0] * 3)
    refused(lambda: milestones_of(history, "UTC", NOW))  # type: ignore[arg-type]
    refused(lambda: milestones_of(history, UTC, datetime(2026, 6, 20)))
    refused(lambda: milestones_of([history[0], history[0]], UTC, NOW))
    found = milestones_of(history, UTC, NOW)
    distance = ladder(found, "sport:ride", "distance")
    refused(lambda: replace(distance, measure="steps"))
    refused(lambda: replace(distance, total=math.nan))
    refused(lambda: replace(distance, missing=None))
    refused(lambda: replace(distance, missing=0.0))
    refused(lambda: replace(distance, steps=distance.steps[::-1]))
    refused(lambda: MilestoneStep(0, date(2026, 1, 1), 1))
    refused(lambda: MilestoneStep(10, at(2026, 1, 1), 1))
    refused(lambda: replace(found, sports=(found.sports[0], found.sports[0])))
    refused(lambda: replace(found.sports[0], scope="sport:jogging"))
    ride = of(found, "sport:ride")
    assert ride.eddington is not None
    assert ride.bests is not None
    refused(lambda: replace(ride.eddington, days_missing=0))  # type: ignore[type-var]
    refused(lambda: replace(ride.bests, measure="climb"))  # type: ignore[type-var]
    refused(lambda: Milestones.from_dict({}))
    refused(lambda: Milestones.from_dict({**found.to_dict(), "today": "20 June"}))


# ================================================================ explored squares


def test_the_squares_steps_are_reached_by_the_workout_that_was_first_in_the_last_one() -> None:
    days = [date(2026, 1, 5) + timedelta(days=n) for n in range(5)]
    found = squares_ladder([(60, days[0], 11), (0, days[1], 12), (40, days[2], 13), (899, days[3], 14),
                            (1, days[4], 15)])
    assert steps(found) == [(100, days[2], 13), (250, days[3], 14), (500, days[3], 14), (1000, days[4], 15)]
    assert (found.measure, found.total) == (MEASURE_SQUARES, 1000.0)
    assert (found.next_goal, found.missing) == (None, None)  # never "so many to go"
    assert MilestoneLadder.from_dict(json.loads(json.dumps(found.to_dict(), allow_nan=False))) == found
    for few in ([], [(99, days[0], 1)]):
        assert squares_ladder(few).steps == ()
    refused(lambda: squares_ladder([(-1, days[0], 1)]))


def test_how_far_up_a_ladder_a_step_is() -> None:
    """Only the squares are measured by another ladder (the workouts'): 100 squares as far up as 100
    workouts."""
    for scope, ladders in LADDERS.items():
        for measure, goals in ladders.items():
            assert [steps_before(scope, measure, goal) for goal in goals] == list(range(len(goals)))
    assert [steps_before("all", MEASURE_SQUARES, goal) for goal in SQUARE_GOALS] == [3, 4, 5, 6, 7, 8]
