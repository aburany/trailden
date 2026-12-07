"""Metric rows: a model run as long, narrow rows that fit the web app's columns, their explanations as data
and as English, and how fast ten years are.

Every record is made up. The web app's ``MetricSnapshot`` has ``scope`` of at most 32 characters, ``key`` of
at most 64, ``model_version`` of at most 32, and a ``value`` that is never null.
"""

from __future__ import annotations

import json
import math
import random
import time
from dataclasses import fields, replace
from datetime import UTC, date

import pytest
from fitness_helpers import day, rec, ten_years

import trailden_engine.fitness as fitness_package
from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.fitness import (
    CODE_AVERAGE,
    CODE_DAILY_LOAD,
    CODE_FORM_PERCENT,
    CODE_FORM_POINTS,
    FORM_TODAY,
    GAIN_EXPONENTIAL,
    KEY_FATIGUE,
    KEY_FITNESS,
    KEY_FORM,
    KEY_LOAD,
    KEYS,
    REASON_NOT_ENOUGH_FITNESS,
    FitnessSettings,
    LoadRecord,
    MetricRow,
    daily_load,
    explain_en,
    rows_of,
    run_model,
)
from trailden_engine.version import ENGINE_VERSION

ALL, RUN, RIDE, STRENGTH = "all", "sport:run", "sport:ride", "sport:strength"
# What must never appear: an acute:chronic workload ratio, under any name, or a word of injury risk.
FORBIDDEN = ("acwr", "acute", "chronic", "ratio", "risk", "injur", "danger", "overtrain")


def mixed() -> list[LoadRecord]:
    """Day 0: a run of 100 and a ride of 80. Day 1: a strength session of 50. Then a run of 60 a day."""
    return [rec(0, "run", 100.0), rec(0, "ride", 80.0, hour=17), rec(1, "strength", 50.0),
            *(rec(d, "run", 60.0) for d in range(2, 140))]


def rows_by_key(rows: list[MetricRow]) -> dict[tuple[date, str, str], MetricRow]:
    return {(row.date, row.scope, row.key): row for row in rows}


def strings_in(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for k, v in value.items() for text in (k, *strings_in(v))]
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in strings_in(item)]
    return []


# ================================================================ the rows


def test_a_run_becomes_one_row_per_day_scope_and_key() -> None:
    run = run_model(daily_load(mixed(), UTC, day(139)))
    rows = rows_of(run)
    found = rows_by_key(rows)
    assert len(found) == len(rows)  # one row per day, scope and key: the table's unique rule
    assert {row.scope for row in rows} == {ALL, RIDE, RUN, STRENGTH}
    assert {row.key for row in rows} == set(KEYS) == {"load", "fitness", "fatigue", "form"}
    assert {(row.low, row.high) for row in rows} == {(None, None)}
    # Day 0, by hand (see test_fitness_model): loads, what the day counts as, and the first step.
    assert found[day(0), ALL, KEY_LOAD].value == 180.0
    assert found[day(0), ALL, KEY_LOAD].explanation == {"code": CODE_DAILY_LOAD, "activities": 2}
    assert found[day(0), RUN, KEY_LOAD].explanation == {
        "code": CODE_DAILY_LOAD, "activities": 1, "fitness_input": 120.0, "fatigue_input": 148.0}
    first = found[day(0), RUN, KEY_FITNESS]
    assert first.value == pytest.approx(120 / 42)
    assert first.explanation == {
        "code": CODE_AVERAGE, "time_constant_days": 42.0, "gain": pytest.approx(1 / 42), "previous": 0.0,
        "input": 120.0, "own": 100.0, "history_days": 1, "needs_days": 126.0, "settled": False,
        "cross_weight": 0.25, "form": REASON_NOT_ENOUGH_FITNESS, "min_fitness": 5.0}
    second = found[day(1), RUN, KEY_FATIGUE]
    assert second.explanation["previous"] == pytest.approx(148 / 7)  # the value of the day before
    assert (second.explanation["input"], second.explanation["cross_weight"]) == (30.0, 0.6)
    assert found[day(1), STRENGTH, KEY_FITNESS].explanation["cross_weight"] == 0.0  # strength stands alone
    # The classic form is in points and always has a row; day 1 is made from day 0: 180/42 - 180/7.
    form = found[day(1), ALL, KEY_FORM]
    assert form.value == pytest.approx(180 / 42 - 180 / 7)
    assert form.explanation == {
        "code": CODE_FORM_POINTS, "from": "yesterday", "fitness": pytest.approx(180 / 42),
        "fatigue": pytest.approx(180 / 7), "history_days": 1, "needs_days": 126.0, "settled": False}
    # Each day's rows come in the order of the scopes and the keys.
    assert [(row.scope, row.key) for row in rows[:5]] == [
        (ALL, KEY_LOAD), (ALL, KEY_FITNESS), (ALL, KEY_FATIGUE), (ALL, KEY_FORM), (RIDE, KEY_LOAD)]


def test_no_value_gives_no_row_and_the_fitness_row_says_why() -> None:
    run = run_model(daily_load(mixed(), UTC, day(139)))
    found = rows_by_key(rows_of(run))
    for d in range(140):
        for scope in (RIDE, RUN, STRENGTH):
            has_form = run.value(day(d), scope, KEY_FORM) is not None
            assert ((day(d), scope, KEY_FORM) in found) == has_form
            told = found[day(d), scope, KEY_FITNESS].explanation
            # The page reads "not enough data" off the fitness row of the same day and scope.
            assert (told.get("form") == REASON_NOT_ENOUGH_FITNESS) == (not has_form)
            assert ("min_fitness" in told) == (not has_form)
    # Day 0 is made from "nothing": no form. Later the runs of 60 a day lift run fitness well over the floor.
    assert (day(0), RUN, KEY_FORM) not in found
    assert found[day(100), RUN, KEY_FORM].explanation["code"] == CODE_FORM_PERCENT
    # Strength: one session of 50. Its fitness is at most 50/42: never a form row, on any day.
    assert not [key for key in found if key[1] == STRENGTH and key[2] == KEY_FORM]
    assert all(found[day(d), STRENGTH, KEY_FITNESS].explanation["form"] == REASON_NOT_ENOUGH_FITNESS
               for d in range(140))


def test_every_row_is_strict_json_and_fits_the_columns() -> None:
    for settings in (FitnessSettings(), FitnessSettings(form_day=FORM_TODAY, gain=GAIN_EXPONENTIAL)):
        rows = rows_of(run_model(daily_load(mixed(), UTC, day(139)), settings))
        for row in rows:
            data = row.to_dict()
            text = json.dumps(data, allow_nan=False)  # raises on NaN or infinity
            assert MetricRow.from_dict(json.loads(text)) == row
            assert set(data) == {f.name for f in fields(MetricRow)} == {
                "date", "scope", "key", "value", "low", "high", "model_version", "explanation"}
            assert len(row.scope) <= 32
            assert len(row.key) <= 64
            assert len(row.model_version) <= 32
            assert isinstance(row.value, float)
            assert math.isfinite(row.value)
            assert isinstance(row.explanation["code"], str)
    # The longest scope there can be fits too.
    assert max(len(f"sport:{family}") for family in ("walk_hike", "multisport", "strength")) <= 32


def test_a_row_refuses_what_the_table_could_not_hold() -> None:
    good = MetricRow(day(0), ALL, KEY_LOAD, 1.0, None, None, "0.1.0+abc", {"code": CODE_DAILY_LOAD})
    for change in ({"value": math.nan}, {"value": math.inf}, {"value": None}, {"scope": "s" * 33},
                   {"key": "k" * 65}, {"model_version": "v" * 33}, {"scope": ""}, {"low": math.nan},
                   {"date": "2026-01-05"}, {"explanation": ["code"]}, {"explanation": {"when": day(0)}},
                   {"explanation": {1: "a"}}):
        with pytest.raises(EngineError) as refused:
            replace(good, **change)  # type: ignore[arg-type]
        assert refused.value.code is ErrorCode.INVALID_INPUT
    # NaN and infinity inside an explanation become null in the dict.
    odd = replace(good, explanation={"code": "x", "a": math.nan, "b": [math.inf, 1.5], "c": {"d": -math.inf}})
    assert odd.to_dict()["explanation"] == {"code": "x", "a": None, "b": [None, 1.5], "c": {"d": None}}
    json.dumps(odd.to_dict(), allow_nan=False)
    for bad in ({}, {**good.to_dict(), "value": None}, {**good.to_dict(), "date": "5 January"},
                {**good.to_dict(), "explanation": "code"}):
        with pytest.raises(EngineError) as refused:
            MetricRow.from_dict(bad)
        assert refused.value.code is ErrorCode.INVALID_INPUT


def test_the_model_version_names_the_engine_and_the_settings() -> None:
    base = FitnessSettings()
    version = base.model_version()
    assert version.startswith(f"{ENGINE_VERSION}+")
    assert len(version) <= 32
    assert version == FitnessSettings().model_version()  # the same settings, the same text
    changed = [
        FitnessSettings(fitness_days=43.0), FitnessSettings(fatigue_days=8.0),
        FitnessSettings(cross_fitness=0.3), FitnessSettings(cross_fatigue=0.5),
        FitnessSettings(gain=GAIN_EXPONENTIAL), FitnessSettings(form_day=FORM_TODAY),
        FitnessSettings(min_fitness_for_form=4.0), FitnessSettings(settle_time_constants=2.0),
    ]
    versions = {s.model_version() for s in changed}
    assert len(versions) == len(changed)  # every setting is in it
    assert version not in versions
    assert FitnessSettings(fitness_days=42).model_version() == version  # 42 and 42.0 are one setting
    rows = rows_of(run_model(daily_load(mixed(), UTC, day(5)), changed[0]))
    assert {row.model_version for row in rows} == {changed[0].model_version()}


def test_the_same_input_gives_the_same_rows_in_any_order() -> None:
    records = ten_years(days=120)
    first = rows_of(run_model(daily_load(records, UTC, day(119))))
    assert rows_of(run_model(daily_load(records, UTC, day(119)))) == first
    mixed_up = records[:]
    random.Random(5).shuffle(mixed_up)  # noqa: S311 (a test's shuffle, not a secret)
    assert rows_of(run_model(daily_load(mixed_up, UTC, day(119)))) == first
    # A part of the days: the rows of those days, unchanged.
    run = run_model(daily_load(records, UTC, day(119)))
    assert rows_of(run, since=day(100)) == [row for row in first if row.date >= day(100)]
    assert rows_of(run, since=day(10), until=day(12)) \
        == [row for row in first if day(10) <= row.date <= day(12)]
    assert rows_of(run, since=day(500)) == []
    assert rows_of(run_model(daily_load([], UTC, day(3)))) == []


# ================================================================ the explanations, in English


def test_the_sentences_say_what_the_number_is_made_of() -> None:
    found = rows_by_key(rows_of(run_model(daily_load(mixed(), UTC, day(139)))))
    assert explain_en(found[day(0), ALL, KEY_LOAD]) == "Load 180.0 from 2 workouts, all sports together."
    assert explain_en(found[day(5), RIDE, KEY_LOAD]) == (
        "No cycling on this day: load 0. With the other sports counted in part, the day counts as 15.0 for"
        " cycling fitness and 36.0 for cycling fatigue.")
    assert explain_en(found[day(0), RUN, KEY_LOAD]) == (
        "Load 100.0 from 1 workout (running). With the other sports counted in part, the day counts as"
        " 120.0 for running fitness and 148.0 for running fatigue.")
    assert explain_en(found[day(1), ALL, KEY_LOAD]) == "Load 50.0 from 1 workout, all sports together."
    rest = rows_by_key(rows_of(run_model(daily_load([rec(0, "run", 10.0)], UTC, day(1)))))
    assert explain_en(rest[day(1), ALL, KEY_LOAD]) == "No workout on this day: load 0."
    # Fitness of all sports on day 0: 180/42 = 4.3. Thin: one day of history, 126 needed.
    assert explain_en(found[day(0), ALL, KEY_FITNESS]) == (
        "Fitness 4.3: the average daily load of about the last 42 days, in which recent days count more."
        " It was 0.0 the day before, and this day's load counts as 180.0 (all sports together)."
        " Not enough data yet: the history behind it is 1 day long and it needs about 126; until then it"
        " reads too low.")
    # Run fatigue on day 1: 148/7 = 21.1 the day before; the day counts as 0.6 x 50 = 30.
    assert explain_en(found[day(1), RUN, KEY_FATIGUE]) == (
        "Running fatigue 22.4: the average daily load of about the last 7 days, in which recent days count"
        " more. It was 21.1 the day before, and this day's load counts as 30.0 (0.0 of running, plus 0.6 x"
        " all other sports). Not enough data yet: the history behind it is 2 days long and it needs about"
        " 21; until then it reads too low.")
    strength = explain_en(found[day(1), STRENGTH, KEY_FITNESS])
    assert "this day's load counts as 50.0 (strength only: other sports add nothing to it)." in strength
    assert strength.endswith("No form is shown for this day: not enough data (it needs a strength fitness"
                             " of at least 5.0).")
    run_fitness = explain_en(found[day(0), RUN, KEY_FITNESS])
    assert "(100.0 of running, plus 0.25 x the other endurance sports)." in run_fitness
    # Form. The classic one, in points; a sport's in percent.
    assert explain_en(found[day(1), ALL, KEY_FORM]) == (
        "Form -21.4: the day before's fitness 4.3 minus the day before's fatigue 25.7: how fresh the day"
        " starts. Not enough data yet: the history behind it is 1 day long and it needs about 126; until"
        " then it reads too low.")
    late = found[day(139), RUN, KEY_FORM]
    assert explain_en(late) == (
        f"Running form {late.value:.1f} %: the day before's fitness {late.explanation['fitness']:.1f} minus"
        f" the day before's fatigue {late.explanation['fatigue']:.1f}, as a percentage of that fitness:"
        " how fresh the day starts.")
    same_day = FitnessSettings(form_day=FORM_TODAY)
    today = rows_by_key(rows_of(run_model(daily_load(mixed(), UTC, day(139)), same_day)))
    assert explain_en(today[day(139), ALL, KEY_FORM]).endswith("of the same day: how fresh the day ends.")


def test_not_enough_data_is_said_while_the_history_is_short_and_only_then() -> None:
    run = run_model(daily_load(mixed(), UTC, day(139)))
    found = rows_by_key(rows_of(run))
    for (when, scope, key), row in found.items():
        assert row.explanation.get("settled", True) == run.settled(when, key)  # as the run itself says
        text = explain_en(row)
        d = (when - day(0)).days
        if key == KEY_LOAD:
            assert "Not enough data" not in text
        elif key == KEY_FATIGUE:
            assert ("Not enough data yet" in text) == (d < 20), (d, scope)  # settled on the 21st day
        elif key == KEY_FITNESS:
            assert ("Not enough data yet" in text) == (d < 125), (d, scope)  # on the 126th
        else:
            assert ("Not enough data yet" in text) == (d < 126), (d, scope)  # a day later: from yesterday
        assert row.explanation.get("settled", True) == ("Not enough data yet" not in text)
    # A row whose explanation is not the code's is refused, not guessed at.
    row = found[day(0), ALL, KEY_FITNESS]
    for broken in (replace(row, explanation={"code": CODE_AVERAGE}), replace(row, explanation={}),
                   replace(row, key="speed"), replace(row, scope="everything")):
        with pytest.raises(EngineError) as refused:
            explain_en(broken)
        assert refused.value.code is ErrorCode.INVALID_INPUT


# ================================================================ no injury-risk score, under any name


def test_nothing_names_an_acute_chronic_ratio_or_a_risk() -> None:
    for settings in (FitnessSettings(), FitnessSettings(form_day=FORM_TODAY)):
        rows = rows_of(run_model(daily_load(ten_years(days=200), UTC, day(199)), settings))
        seen: set[str] = set()
        for row in rows:
            seen.update((row.scope, row.key, *strings_in(row.explanation)))
        seen.update(explain_en(row) for row in rows if row.date in (day(0), day(1), day(150), day(199)))
        for text in seen:
            assert not [word for word in FORBIDDEN if word in text.lower()], text
    assert {row.key for row in rows} == {"load", "fitness", "fatigue", "form"}
    # Nor does anything the package offers.
    for name in dir(fitness_package):
        assert not [word for word in FORBIDDEN if word in name.lower()], name
    for name in (*FitnessSettings().to_dict(), *(f.name for f in fields(MetricRow))):
        assert not [word for word in FORBIDDEN if word in name.lower()], name


# ================================================================ speed


def test_ten_years_of_daily_workouts_in_five_sports_are_quick() -> None:
    records = ten_years()  # 3650 days x 5 families = 18 250 workouts
    assert len(records) == 18_250
    best = math.inf
    for _ in range(3):
        started = time.perf_counter()
        daily = daily_load(records, UTC, day(3649))
        run = run_model(daily)
        rows = rows_of(run)
        best = min(best, time.perf_counter() - started)
    assert run.scopes == (ALL, "sport:ride", "sport:run", "sport:swim", "sport:walk_hike", STRENGTH)
    # 3650 days x 6 scopes x (load, fitness, fatigue) + a form row wherever there is a value.
    assert 3650 * 6 * 3 < len(rows) <= 3650 * 6 * 4
    assert best < 10.0  # measured: see the README, "Speed"
