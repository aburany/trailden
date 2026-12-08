"""A sport's usual level of form as the pages read it (step 7c): rule C, ``slow``, worked out by the lean
chart reader from the stored rows of the same days, rest days included. It must be exactly what the engine's
own ``usual_slow`` gives from those rows (bit for bit, every code of no value too), whatever day a chart
starts on; and the explanation of one day must add up. Every value is made up.

The season (``training_helpers.fitness_season``): a run of 50 and a ride of 50 every day for 160 days,
strength of 10 on Mondays from day 30 (strength's fitness counts no other sport: it never reaches the floor of
5, so it has no form and no level; it still counts for every sport's fatigue), one swim of 15 on day 100 (a
sport done once: its fitness is mostly the other endurance sports', at 0.25).
The stored rows end on day 159; the days up to today (day 200) are rest days, worked out when read. A form is
settled from history day 126 on.
"""

from __future__ import annotations

import logging
import math
from datetime import date, timedelta

import pytest
from django.db import transaction
from pytest_django import DjangoAssertNumQueries
from training_helpers import FITNESS_SEASON_LAST, FITNESS_SEASON_START, fitness_season, plant_loads

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.fitness import (
    KEY_FATIGUE,
    KEY_FITNESS,
    REASON_NOT_ENOUGH_FITNESS,
    SCOPE_ALL,
    FitnessSettings,
)
from trailden_engine.fitness.usual import REASON_NOT_SETTLED, series_of_rows, slow_fatigue, usual_slow
from trailden_web.core.models import Athlete
from trailden_web.training import fitness, fitness_read
from trailden_web.training.models import Activity, ActivityLoad, MetricSnapshot

D0 = FITNESS_SEASON_START  # a Monday
LAST_WORKOUT = FITNESS_SEASON_LAST
TODAY = 200
SPORTS = ("sport:ride", "sport:run", "sport:strength", "sport:swim")


def day(n: int) -> date:
    return D0 + timedelta(days=n)


@pytest.fixture
def planted(athlete: Athlete) -> dict[int, tuple[str, float]]:
    return plant_loads(athlete, D0, fitness_season())


def engine_line(athlete: Athlete, scope: str, first: date, last: date) -> tuple[tuple[float | None, ...],
                                                                                tuple[str | None, ...]]:
    """The oracle: the engine's ``usual_slow`` over the rows ``series`` reads (stored and rest days) of the
    scope, of ``all`` and of strength, from the history's first day; then the days ``first`` to ``last``."""
    rows = [row for of in dict.fromkeys((scope, SCOPE_ALL, "sport:strength"))
            for row in fitness_read.series(athlete, day(0), day(TODAY), of, today=day(TODAY)).rows]
    line = usual_slow(series_of_rows(rows, scope, fitness.FITNESS_SETTINGS))
    assert line.first_day == day(0)
    lo, hi = (first - day(0)).days, (last - day(0)).days + 1
    return line.values[lo:hi], line.reasons[lo:hi]


@pytest.mark.django_db
def test_the_usual_level_is_the_engines_slow_rule_bit_for_bit(athlete: Athlete,
                                                               planted: dict[int, tuple[str, float]]) -> None:
    chart = fitness_read.chart(athlete, day(0), day(TODAY), today=day(TODAY))
    assert chart.days == tuple(day(n) for n in range(TODAY + 1))
    assert chart.stored_scopes == (SCOPE_ALL, *SPORTS)
    by_scope = {line.scope: line for line in chart.lines}
    assert by_scope[SCOPE_ALL].usual is None  # the classic number: always 0, the zero line
    assert by_scope[SCOPE_ALL].usual_reason is None
    checked = 0
    for scope in SPORTS:
        line = by_scope[scope]
        values, reasons = engine_line(athlete, scope, day(0), day(TODAY))
        assert line.usual == values, scope  # ==: the very same floats
        assert line.usual_reason == reasons, scope
        checked += sum(value is not None for value in values)
    assert checked == 3 * (TODAY + 1 - 126)  # ride, run and swim from the first settled day; never strength
    # The run, as the season makes it: below zero for good (the ride's fatigue counts at 0.6, its fitness at
    # 0.25, strength's fatigue at 0.6 too), the same on stored days and on rest days.
    run = by_scope["sport:run"]
    assert run.usual is not None
    assert run.usual[150] is not None
    assert run.usual[190] is not None
    assert -40.0 < run.usual[150] < -25.0
    assert -40.0 < run.usual[190] < -25.0
    strength = by_scope["sport:strength"].usual_reason
    assert strength is not None
    assert set(strength[:126]) == {REASON_NOT_SETTLED}
    assert set(strength[126:]) == {REASON_NOT_ENOUGH_FITNESS}


@pytest.mark.django_db
@pytest.mark.parametrize("start", [0, 140, LAST_WORKOUT + 1, 180], ids=[
    "the-first-day-of-the-history", "a-settled-stored-day", "the-first-rest-day", "a-rest-day"])
def test_a_chart_may_start_on_any_day_the_day_before_is_read_never_shown(
        athlete: Athlete, planted: dict[int, tuple[str, float]], start: int) -> None:
    """A day's level is made from the day before's fitness: the reader reads that day too (stored, or a rest
    day worked out), and shows nothing of it. Asked alone, a sport still reads ``all`` and strength."""
    for scopes in (["sport:run"], ["sport:strength", "sport:ride"], None):
        chart = fitness_read.chart(athlete, day(start), day(TODAY), scopes, today=day(TODAY))
        assert chart.days[0] == day(start)
        assert chart.days[-1] == day(TODAY)
        if scopes is not None:
            assert [line.scope for line in chart.lines] == scopes  # all and strength read, never shown
        for line in chart.lines:
            assert len(line.form) == len(chart.days)
            if line.scope == SCOPE_ALL:
                continue
            values, reasons = engine_line(athlete, line.scope, day(start), day(TODAY))
            assert line.usual == values, (line.scope, scopes)
            assert line.usual_reason == reasons, (line.scope, scopes)


@pytest.mark.django_db
def test_a_range_past_today_or_before_the_history(athlete: Athlete,
                                                  planted: dict[int, tuple[str, float]]) -> None:
    chart = fitness_read.chart(athlete, day(-30), day(TODAY + 30), ["sport:run"], today=day(TODAY))
    assert (chart.days[0], chart.days[-1]) == (day(0), day(TODAY))
    values, reasons = engine_line(athlete, "sport:run", day(0), day(TODAY))
    assert (chart.lines[0].usual, chart.lines[0].usual_reason) == (values, reasons)
    after = fitness_read.chart(athlete, day(TODAY + 1), day(TODAY + 9), ["sport:run"], today=day(TODAY))
    assert after.days == ()
    assert after.lines[0].usual == ()
    # The day before the earliest a date can be: nothing to read before it, and no error.
    assert fitness_read.chart(athlete, date.min, day(-1), ["sport:run"], today=day(TODAY)).days == ()


@pytest.mark.django_db
def test_rows_of_other_settings_give_no_level_and_say_why(athlete: Athlete,
                                                         planted: dict[int, tuple[str, float]]) -> None:
    """Today's weights on rows of other settings would be a guess: no level, the code ``outdated``. The
    chart itself still answers (its numbers as stored, said to be outdated)."""
    MetricSnapshot.objects.of(athlete).update(model_version="older")
    chart = fitness_read.chart(athlete, day(100), day(TODAY), ["all", "sport:run"], today=day(TODAY))
    assert chart.outdated
    assert chart.days[-1] == day(LAST_WORKOUT)  # no rest day is worked out from outdated rows
    run = chart.lines[1]
    assert run.usual is not None
    assert set(run.usual) == {None}
    assert set(run.usual_reason or ()) == {fitness_read.USUAL_OUTDATED}
    assert run.fitness[-1] is not None


@pytest.mark.django_db
def test_a_fitness_the_level_is_made_from_missing_gives_no_level_that_day(
        athlete: Athlete, planted: dict[int, tuple[str, float]]) -> None:
    """Never in a whole history: planted. Day 141's level is made from day 140's fitness of all."""
    MetricSnapshot.objects.of(athlete).filter(date=day(140), scope=SCOPE_ALL, key=KEY_FITNESS).delete()
    chart = fitness_read.chart(athlete, day(139), day(142), ["sport:run"], today=day(TODAY))
    usual, reasons = chart.lines[0].usual, chart.lines[0].usual_reason
    assert usual is not None
    assert reasons is not None
    assert reasons == (None, None, fitness_read.USUAL_NO_ROWS, None)
    assert usual[2] is None
    assert all(value is not None for i, value in enumerate(usual) if i != 2)
    # A sport the athlete has no rows of: nothing to make a level from on any day.
    swim_free = fitness_read.chart(athlete, day(139), day(142), ["all", "sport:row"], today=day(TODAY))
    assert swim_free.lines[1].usual_reason == (fitness_read.USUAL_NO_ROWS,) * 4


@pytest.mark.django_db
def test_a_level_the_engine_refuses_costs_the_level_never_the_chart(
        athlete: Athlete, planted: dict[int, tuple[str, float]], monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    def refuse(*args: object, **kwargs: object) -> object:
        raise EngineError(ErrorCode.INVALID_INPUT, Stage.FITNESS)

    monkeypatch.setattr(fitness_read, "slow_fatigue", refuse)
    caplog.set_level(logging.DEBUG)
    chart = fitness_read.chart(athlete, day(120), day(130), ["all", "sport:run"], today=day(TODAY))
    run = chart.lines[1]
    assert run.fitness[-1] is not None
    assert run.usual_reason == (REASON_NOT_SETTLED,) * 6 + (fitness_read.USUAL_REFUSED,) * 5
    assert [r.getMessage() for r in caplog.records if r.name == "trailden_web.training"] == [
        f"athlete {athlete.pk}: no usual level of form: the engine refused it (invalid_input)"]


@pytest.mark.django_db
def test_the_usual_level_costs_no_more_queries(athlete: Athlete, planted: dict[int, tuple[str, float]],
                                               django_assert_max_num_queries: DjangoAssertNumQueries) -> None:
    """The extra scopes and the day before are read by the same one query as the values."""
    for scopes in (["all"], ["sport:run"], None):
        with django_assert_max_num_queries(8) as context:
            fitness_read.chart(athlete, day(0), day(TODAY), scopes, today=day(TODAY))
        values = [q["sql"] for q in context.captured_queries if "->>" in q["sql"]]
        assert len(values) == 1, scopes


# --- one day explained --------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_day_explained_adds_up_and_names_its_workouts(athlete: Athlete,
                                                        planted: dict[int, tuple[str, float]]) -> None:
    for at in (150, 190):  # a stored day, a rest day
        found = fitness_read.explain_day(athlete, day(at), "sport:run", today=day(TODAY))
        assert found.found is not None
        assert found.found.stored is (at <= LAST_WORKOUT)
        for key, by in ((KEY_FITNESS, found.fitness_by), (KEY_FATIGUE, found.fatigue_by)):
            assert by is not None
            assert by.value == pytest.approx(found.found.value(key), abs=1e-9)
            assert by.carried + math.fsum(w.share for w in by.workouts) == pytest.approx(by.value, abs=1e-9)
            shares = [w.share for w in by.workouts]
            assert shares == sorted(shares, reverse=True)
            for w in by.workouts:
                assert planted[w.activity_id] == (w.family, w.points)
                assert w.day == day(at) - timedelta(days=w.days_ago)
                assert w.weight == (1.0 if w.family == "run" else (0.6 if key == KEY_FATIGUE else
                                                                   0.0 if w.family == "strength" else 0.25))
        # The usual level and what it is made from: the day before's run fitness and the slow fatigue.
        usual = found.usual
        assert usual is not None
        assert usual.value is not None
        chart = fitness_read.chart(athlete, day(at), day(at), ["sport:run"], today=day(TODAY))
        assert chart.lines[0].usual == (usual.value,)
        before = fitness_read.series(athlete, day(at - 1), day(at - 1), "sport:run", today=day(TODAY)).days[0]
        assert usual.fitness == before.value(KEY_FITNESS)
        assert usual.slow_fatigue is not None
        assert usual.value == (usual.fitness - usual.slow_fatigue) / usual.fitness * 100.0
        everything = fitness_read.series(athlete, day(at - 1), day(at - 1), SCOPE_ALL, today=day(TODAY))
        strength = fitness_read.series(athlete, day(at - 1), day(at - 1), "sport:strength", today=day(TODAY))
        assert usual.slow_fatigue == float(slow_fatigue(
            "run", usual.fitness, everything.days[0].value(KEY_FITNESS), strength.days[0].value(KEY_FITNESS),
            fitness.FITNESS_SETTINGS))


@pytest.mark.django_db
def test_a_day_without_numbers_and_the_classic_number(athlete: Athlete,
                                                      planted: dict[int, tuple[str, float]]) -> None:
    before = fitness_read.explain_day(athlete, day(-1), "sport:run", today=day(TODAY))
    assert (before.found, before.fitness_by, before.fatigue_by, before.usual) == (None, None, None, None)
    after = fitness_read.explain_day(athlete, day(TODAY + 1), "sport:run", today=day(TODAY))
    assert after.found is None
    classic = fitness_read.explain_day(athlete, day(150), SCOPE_ALL, today=day(TODAY))
    assert classic.usual is None
    assert classic.fitness_by is not None
    assert {w.weight for w in classic.fitness_by.workouts} == {1.0}
    early = fitness_read.explain_day(athlete, day(20), "sport:run", today=day(TODAY))
    assert early.usual is not None
    assert (early.usual.value, early.usual.reason) == (None, REASON_NOT_SETTLED)
    strength = fitness_read.explain_day(athlete, day(150), "sport:strength", today=day(TODAY))
    assert strength.usual is not None
    assert strength.usual.reason == REASON_NOT_ENOUGH_FITNESS
    with pytest.raises(ValueError, match="scope"):
        fitness_read.explain_day(athlete, day(150), "sport:flying", today=day(TODAY))


@pytest.mark.django_db
def test_a_new_load_before_the_worker_runs_does_not_add_up_and_says_so(
        athlete: Athlete, planted: dict[int, tuple[str, float]]) -> None:
    """The workouts are the loads as they are now; the numbers, the stored rows. A load written before the
    worker has worked the rows out again (an RPE edit: ``save_edit`` writes the load at once; a new workout)
    makes the two differ: the reader says so (``adds_up`` False) and that it is pending, on a stored day and
    on a rest day. Once the worker has run, they add up again (review of 7c, S2)."""
    for at in (150, 190):
        found = fitness_read.explain_day(athlete, day(at), "sport:run", today=day(TODAY))
        assert (found.fitness_adds_up, found.fatigue_adds_up, found.pending) == (True, True, False), at
    # An RPE edit of day 148's run: its load doubled, the fitness mark it leaves, no worker.
    edited = next(pk for pk, (family, _) in planted.items() if family == "run"
                  and Activity.objects.get(pk=pk).start_time.date() == day(148))
    with transaction.atomic():
        ActivityLoad.objects.filter(activity_id=edited).update(picked_points=100.0)
        fitness.mark_from(athlete.pk, day(148))
    for at in (150, 190):
        found = fitness_read.explain_day(athlete, day(at), "sport:run", today=day(TODAY))
        assert found.pending
        assert (found.fitness_adds_up, found.fatigue_adds_up) == (False, False), at
        assert found.fitness_by is not None
        share = next(w for w in found.fitness_by.workouts if w.activity_id == edited)
        assert share.points == 100.0  # the load as it is now
    # A new workout: a ride on day 149, its load stored, the rows not worked out yet.
    with transaction.atomic():
        new = plant_loads(athlete, D0, [(149, "ride", 80.0)], recompute=False)
        fitness.mark_from(athlete.pk, day(149))
    found = fitness_read.explain_day(athlete, day(150), "sport:ride", today=day(TODAY))
    assert found.fitness_by is not None
    assert set(new) <= {w.activity_id for w in found.fitness_by.workouts}
    assert (found.fitness_adds_up, found.fatigue_adds_up, found.pending) == (False, False, True)
    # The worker's work: the rows again. They add up.
    fitness.recompute_marked(athlete.pk)
    for scope in ("sport:run", "sport:ride", SCOPE_ALL):
        found = fitness_read.explain_day(athlete, day(150), scope, today=day(TODAY))
        assert (found.fitness_adds_up, found.fatigue_adds_up, found.pending) == (True, True, False), scope


@pytest.mark.django_db
def test_rows_of_other_settings_do_not_add_up_and_say_so(athlete: Athlete,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """Rows made by other settings (time constants of 40 and 6 days, the real recompute under them): the
    workouts are worked out with today's settings, so they add up to other numbers. The reader says so, and
    that the rows are outdated. Not a relabelled version: the numbers really differ."""
    with monkeypatch.context() as patched:
        patched.setattr(fitness, "FITNESS_SETTINGS", FitnessSettings(fitness_days=40.0, fatigue_days=6.0))
        plant_loads(athlete, D0, fitness_season())
    for scope in ("sport:run", SCOPE_ALL):
        found = fitness_read.explain_day(athlete, day(150), scope, today=day(TODAY))
        assert found.outdated
        assert found.found is not None
        assert (found.fitness_adds_up, found.fatigue_adds_up) == (False, False), scope
        assert found.fitness_by is not None
        stored = found.found.value(KEY_FITNESS)
        assert stored is not None
        assert abs(found.fitness_by.value - stored) > 1e-6  # really other numbers


@pytest.mark.django_db
def test_a_load_of_a_sport_no_longer_known_is_left_out_and_logged(
        athlete: Athlete, planted: dict[int, tuple[str, float]], caplog: pytest.LogCaptureFixture) -> None:
    """A load row of a family the engine no longer names (rows of an older engine; the load table has no
    check on it): the day's workouts leave it out instead of refusing the explanation (the engine refuses
    such a record), one log line counts it by the fixed code, and the list says it doesn't add up (review of
    7c, C3)."""
    gone = next(pk for pk, (family, _) in planted.items() if family == "ride"
                and Activity.objects.get(pk=pk).start_time.date() == day(149))
    ActivityLoad.objects.filter(activity_id=gone).update(family="old_sport")
    caplog.set_level(logging.DEBUG)
    found = fitness_read.explain_day(athlete, day(150), "sport:run", today=day(TODAY))
    assert found.fitness_by is not None
    assert gone not in {w.activity_id for w in found.fitness_by.workouts}
    assert (found.fitness_adds_up, found.fatigue_adds_up) == (False, False)
    logged = [r.getMessage() for r in caplog.records if r.name == "trailden_web.training"]
    assert logged == [f"athlete {athlete.pk}: 1 load row(s) of a sport no longer known left out of an "
                      f"explanation ({fitness_read.UNKNOWN_VALUE})"]
    assert not any("old_sport" in message for message in logged)


@pytest.mark.django_db
@pytest.mark.parametrize("start", [0, 140], ids=["the-first-day-of-the-history", "a-settled-stored-day"])
def test_without_strength_the_level_is_the_engines_bit_for_bit(athlete: Athlete, start: int) -> None:
    """A history without strength: the reader counts strength's fitness as 0 (its ``has_strength`` False
    path), as the engine's ``series_of_rows`` does without strength rows. The two agree bit for bit, every
    code of no value too, from any start (review of 7c, C4)."""
    plant_loads(athlete, D0, [load for load in fitness_season() if load[1] != "strength"])
    chart = fitness_read.chart(athlete, day(start), day(TODAY), today=day(TODAY))
    assert chart.stored_scopes == (SCOPE_ALL, "sport:ride", "sport:run", "sport:swim")
    checked = 0
    for line in chart.lines:
        if line.scope == SCOPE_ALL:
            continue
        values, reasons = engine_line(athlete, line.scope, day(start), day(TODAY))
        assert line.usual == values, line.scope  # ==: the very same floats
        assert line.usual_reason == reasons, line.scope
        checked += sum(value is not None for value in values)
    assert checked == 3 * (TODAY + 1 - max(start, 126))  # ride, run and swim from the first settled day
    run = next(line for line in chart.lines if line.scope == "sport:run")
    assert run.usual is not None
    assert run.usual[-1] is not None


# The engine's list of words of risk (engine/tests/test_fitness_rows.py), and Ákos' two of step 7c: no
# "optimal" anything, no "overreaching".
RISK_WORDS = ("acwr", "acute", "chronic", "ratio", "risk", "injur", "danger", "overtrain", "overreach",
              "optimal")


def test_no_code_of_the_usual_level_is_a_word_of_risk() -> None:
    for text in (*fitness_read.USUAL_REASONS, *dir(fitness_read)):
        assert not [word for word in RISK_WORDS if word in text.lower()], text
