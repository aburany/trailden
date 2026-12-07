"""The lean reader of the fitness rows, for charts (step 7.0): several scopes in one call, the values per day
and the flags a chart needs. It must say exactly what ``series`` says, day by day, without the
explanations."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from pytest_django import DjangoAssertNumQueries
from training_helpers import T0, days, ride, run, store_and_process

from trailden_engine.fitness import KEY_FATIGUE, KEY_FITNESS, KEY_FORM, KEY_LOAD, REASON_NOT_ENOUGH_FITNESS
from trailden_web.core.models import Athlete
from trailden_web.training import fitness_read
from trailden_web.training.models import MetricSnapshot

D0 = T0.date()  # 2 March 2026
KEYS = (KEY_LOAD, KEY_FITNESS, KEY_FATIGUE, KEY_FORM)


def day(n: int) -> date:
    return D0 + timedelta(days=n)


def assert_same_as_series(athlete: Athlete, chart: fitness_read.FitnessChart) -> None:
    """Every scope of ``chart`` against ``series`` of that scope, over the chart's range."""
    for line in chart.lines:
        series = fitness_read.series(athlete, chart.first, chart.last, line.scope, today=chart.today)
        assert (series.pending, series.outdated) == (chart.pending, chart.outdated)
        by_day = {d.date: d for d in series.days}
        assert set(by_day) <= set(chart.days)
        for i, on in enumerate(chart.days):
            found = by_day.get(on)
            for key in KEYS:
                expected = None if found is None else found.value(key)
                assert getattr(line, key)[i] == expected, (line.scope, on, key)
            assert line.form_reason[i] == (None if found is None else found.form_reason), (line.scope, on)
            for key, since in line.settled_from.items():
                settled = None if found is None else found.settled(key)
                if settled is not None:
                    assert settled == (since is not None and on >= since), (line.scope, on, key)


@pytest.mark.django_db
def test_the_chart_says_what_series_says_for_every_scope(athlete: Athlete) -> None:
    store_and_process(athlete, ride(T0), run(T0 + days(2)), ride(T0 + days(5), hard_watts=280))
    chart = fitness_read.chart(athlete, day(-3), day(40), today=day(30))
    assert [line.scope for line in chart.lines] == ["all", "sport:ride", "sport:run"]
    assert chart.days == tuple(day(n) for n in range(31))  # from the first workout to today, rest days too
    assert chart.days[-1] == chart.today
    assert_same_as_series(athlete, chart)
    assert not chart.pending
    assert not chart.outdated


@pytest.mark.django_db
def test_the_flags_a_chart_needs(athlete: Athlete) -> None:
    """One short run: the run never has enough fitness for a form (it says why), and fitness is settled after
    126 days of history (``test_training_fitness_read``)."""
    store_and_process(athlete, run(T0))
    chart = fitness_read.chart(athlete, day(0), day(130), ["sport:run", "all"], today=day(130))
    run_line, all_line = chart.lines
    assert run_line.scope == "sport:run"
    assert all_line.scope == "all"
    assert set(run_line.form) == {None}
    assert set(run_line.form_reason) == {REASON_NOT_ENOUGH_FITNESS}
    assert run_line.settled_from[KEY_FITNESS] == day(125)
    assert run_line.settled_from[KEY_FORM] is None  # no form at all
    assert all_line.form_reason[5] is None
    assert all_line.form[5] is not None
    assert_same_as_series(athlete, chart)
    short = fitness_read.chart(athlete, day(0), day(20), ["sport:run"], today=day(130))
    assert short.lines[0].settled_from[KEY_FITNESS] is None  # not settled within the range


@pytest.mark.django_db
def test_an_outdated_history_gets_no_rest_days(athlete: Athlete) -> None:
    store_and_process(athlete, ride(T0))
    MetricSnapshot.objects.of(athlete).update(model_version="older")
    chart = fitness_read.chart(athlete, day(0), day(10), today=day(10))
    assert chart.outdated
    assert chart.days == (day(0),)
    assert_same_as_series(athlete, chart)


@pytest.mark.django_db
def test_no_rows_no_lines(athlete: Athlete) -> None:
    chart = fitness_read.chart(athlete, day(0), day(10), today=day(10))
    assert (chart.days, chart.lines) == ((), ())
    asked = fitness_read.chart(athlete, day(0), day(10), ["all"], today=day(10))
    assert asked.days == ()
    assert asked.lines[0].scope == "all"
    assert asked.lines[0].load == ()


@pytest.mark.django_db
def test_wrong_questions_are_refused(athlete: Athlete) -> None:
    with pytest.raises(ValueError, match="scope"):
        fitness_read.chart(athlete, day(0), day(1), ["sport:flying"])
    with pytest.raises(ValueError, match="first day"):
        fitness_read.chart(athlete, day(1), day(0))


@pytest.mark.django_db
def test_every_scope_costs_the_same_few_queries(
        athlete: Athlete, django_assert_max_num_queries: DjangoAssertNumQueries) -> None:
    """``series`` reads every row with its explanation, one scope per call; the chart reads the bare values of
    every scope at once (review M5b: six scopes of ten years were 48 queries and 1.8 s with ``series``). The
    other queries: the home zone, whether it is pending or outdated (as ``series``), the last stored day and
    its state (the rest days up to today)."""
    store_and_process(athlete, ride(T0), run(T0 + days(1)))
    counts = []
    for scopes in (["all"], None):
        with django_assert_max_num_queries(8) as context:
            fitness_read.chart(athlete, day(0), day(20), scopes, today=day(20))
        counts.append(len(context.captured_queries))
        # One query reads the values, the two flags read from the explanation in the database (->>).
        values = [q["sql"] for q in context.captured_queries if "->>" in q["sql"]]
        assert len(values) == 1
        assert '"explanation" AS' not in values[0]  # never the whole explanation
    assert counts[0] == counts[1]
