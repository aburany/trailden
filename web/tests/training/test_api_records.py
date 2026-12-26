"""The records page's calls (step 7c, phase B): ``GET records``, ``records/new``, ``streaks`` and
``totals``, each the reader's (``records_read``), every parameter bounded, ``pending`` and ``outdated`` said,
nothing sent in an error or a log, never another athlete's. The season is planted
(``training_helpers.plant_workouts``: the records worked out by the real pass). Every value is made up.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from api_helpers import API, ApiClient
from django.db import connection
from django.test.utils import CaptureQueriesContext
from test_training_records_page import D0, DAYS, NOW, season
from training_helpers import plant_workouts

from trailden_web.api.core import UNKNOWN_VALUE
from trailden_web.api.records import NEW_MAX, TOTALS_MAX, TOTALS_SKIP_MAX
from trailden_web.api.schemas import TotalsPeriod
from trailden_web.api.workout import unit_of
from trailden_web.core.models import Athlete
from trailden_web.training import records_read
from trailden_web.training.models import Achievement, Activity, BestEffort, RecordsRecomputeMark


def body(answer: Any, status: int = 200) -> Any:
    assert answer.status_code == status, (answer.status_code, answer.content[:300])
    assert answer["Content-Type"] == "application/json; charset=utf-8"
    assert answer["Cache-Control"] == "no-store"
    return json.loads(answer.content)


def refused(answer: Any, loc: list[str], kind: str | None = None) -> None:
    found = body(answer, 422)
    assert [item["loc"] for item in found["detail"]] == [["query", *loc]], found
    if kind is not None:
        assert found["detail"][0]["type"] == kind, found


@pytest.fixture
def planted(owner: Athlete, clock_at: Callable[[datetime], None]) -> dict[int, tuple[int, str]]:
    found = plant_workouts(owner, D0, season(), now=NOW)
    clock_at(NOW)
    return found


def rows_of(listed: records_read.FamilyRecords) -> list[dict[str, Any]]:
    return [{"effort": effort.effort, "entries": [
        {"rank_now": r.entry.rank_now, "rank_at_time": r.entry.rank_at_time, "value": r.entry.value,
         "unit": unit_of(r.entry.effort).value, "race_clock_s": r.entry.race_s,
         "day": r.entry.day.isoformat(), "workout_id": r.activity_id,
         "new": records_read.is_new(r, NOW)} for r in effort.records]} for effort in listed.efforts]


@pytest.mark.django_db
@pytest.mark.parametrize("year", [None, 2025, 2026])
def test_the_records_are_the_readers(api: ApiClient, owner: Athlete, planted: dict[int, tuple[int, str]],
                                     year: int | None) -> None:
    params = {} if year is None else {"year": year}
    found = body(api.get("records", **params))
    every, _ = records_read.records_by_family(owner, year)
    assert (found["sport"], found["year"]) == (None, year)
    assert [s["sport"] for s in found["sports"]] == ["ride", "run", "strength"]
    assert [s["efforts"] for s in found["sports"]] == [rows_of(one) for one in every]
    assert found["index"] == [{"sport": one, "years": [2026, 2025]} for one in ("ride", "run", "strength")]
    assert (found["pending"], found["outdated"]) == (False, False)
    run = body(api.get("records", sport="run", **params))
    assert run["sport"] == "run"
    assert [s["sport"] for s in run["sports"]] == ["run"]
    assert run["sports"][0]["efforts"] == rows_of(records_read.family_records(owner, "run", year))
    for effort in run["sports"][0]["efforts"]:
        assert [e["rank_now"] for e in effort["entries"]] == list(range(1, len(effort["entries"]) + 1))
        assert len(effort["entries"]) <= 3
        for entry in effort["entries"]:
            assert planted[entry["workout_id"]][1] == "run"
            assert D0 + timedelta(days=planted[entry["workout_id"]][0]) == date.fromisoformat(entry["day"])
    assert body(api.get("records", sport="swim", **params))["sports"] == []
    news = [e for s in found["sports"] for effort in s["efforts"] for e in effort["entries"] if e["new"]]
    if year != 2025:
        assert news  # the last week's workouts: new


@pytest.mark.django_db
def test_the_new_records_streaks_and_totals_are_the_readers(api: ApiClient, owner: Athlete,
                                                            planted: dict[int, tuple[int, str]]) -> None:
    new = body(api.get("records/new"))
    reader = records_read.new_entries(owner, now=NOW)
    assert new["since"] == (NOW - timedelta(days=7)).isoformat().replace("+00:00", "Z")
    said = [(r["sport"], r["effort"], r["workout_id"], r["value"], r["rank_now"]) for r in new["records"]]
    assert said == [(r.entry.family, r.entry.effort, r.activity_id, r.entry.value, r.entry.rank_now)
                    for r in reader.records]
    assert new["records"]
    assert len(body(api.get("records/new", limit=1))["records"]) == 1
    streaks = body(api.get("streaks"))
    s = records_read.streaks(owner, now=NOW).streaks
    assert streaks["today"] == s.today.isoformat()
    longest = s.days_longest
    assert streaks["days_longest"] == {
        "length": longest.length, "first_day": longest.first_day and longest.first_day.isoformat(),
        "last_day": longest.last_day and longest.last_day.isoformat()}
    assert streaks["weeks_current"]["length"] == s.weeks_current.length >= 14  # every week has a workout
    assert (streaks["today_counts"], streaks["this_week_counts"]) == (s.today_counts, s.this_week_counts)
    for period, count in (("week", 12), ("month", 5), ("year", 3)):
        for scope in ("all", "sport:run"):
            found = body(api.get("totals", period=period, count=count, scope=scope))
            starts = records_read.last_periods(period, s.today, count)
            assert (found["period"], found["scope"], found["today"]) == (period, scope, s.today.isoformat())
            assert [t["first_day"] for t in found["totals"]] == [d.isoformat() for d in starts]
            read = records_read.totals(owner, period, starts[0], starts[-1], scope)
            reader = {t.first_day: t for t in read.totals}
            for t in found["totals"]:
                one = reader.get(date.fromisoformat(t["first_day"]))
                said = (t["workouts"], t["distance_m"], t["moving_s"], t["climb_m"], t["load_points"],
                        t["without_points"])
                assert said == ((0, 0.0, 0, 0.0, 0.0, 0) if one is None else (
                    one.count, one.distance_m, one.moving_s, one.climb_m, one.points, one.without_points))
    # Every planted workout is in the year totals, once (the season is under three years).
    years = body(api.get("totals", period="year", count=3))["totals"]
    assert sum(t["workouts"] for t in years) == len(planted)
    assert years[0]["workouts"] == 0  # 2024: a year with no workout is listed, with zeros


@pytest.mark.django_db
def test_the_totals_can_be_paged_back(api: ApiClient, owner: Athlete,
                                      planted: dict[int, tuple[int, str]]) -> None:
    """Page fixes, S5: 12 weeks or months at a time, each page the periods before the last one's."""
    for period in ("week", "month"):
        for scope in ("all", "sport:run"):
            long = body(api.get("totals", period=period, count=36, scope=scope))["totals"]
            pages = [body(api.get("totals", period=period, scope=scope, skip=skip))["totals"]
                     for skip in (24, 12, 0)]
            assert [len(page) for page in pages] == [12, 12, 12]
            assert [t for page in pages for t in page] == long
    for period in ("week", "month", "year"):  # as far as it goes: an answer, never a 500
        far = body(api.get("totals", period=period, skip=TOTALS_SKIP_MAX))["totals"]
        assert sum(t["workouts"] for t in far) == 0


@pytest.mark.django_db
def test_a_workout_dated_after_home_today_lists_its_period_too(api: ApiClient, owner: Athlete,
                                                               clock_at: Callable[[datetime], None]) -> None:
    """A trip east (review of 7c, C2): 21:00 UTC on a Sunday is still that Sunday at home (Budapest), but a
    run started at 20:00 UTC with the watch's +10:00 is on Monday there: the next week's. The totals list that
    week too, after today's, so no workout is left out until home's midnight; without such a workout the
    weeks end on today's, as before."""
    sunday = date(2026, 2, 8)
    planted = plant_workouts(owner, sunday - timedelta(days=6), [(0, "run", 50.0, 8000.0, 2400, 10.0),
                                                                (6, "run", 40.0, 6000.0, 1800, 5.0)])
    late = max(planted)
    started = datetime.combine(sunday, datetime.min.time(), UTC).replace(hour=20)
    BestEffort.objects.of(owner).filter(activity_id=late).update(start=started, utc_offset_min=600)
    Activity.objects.of(owner).filter(pk=late).update(start_time=started, utc_offset_min=600)
    clock_at(started + timedelta(hours=1))
    weeks = body(api.get("totals", period="week", count=2))
    assert weeks["today"] == sunday.isoformat()
    assert [t["first_day"] for t in weeks["totals"]] == ["2026-01-26", "2026-02-02", "2026-02-09"]
    assert [t["workouts"] for t in weeks["totals"]] == [0, 1, 1]
    # The ride's totals: nothing in the week after today's, so they end on today's.
    rides = body(api.get("totals", period="week", count=2, scope="sport:ride"))
    assert [t["first_day"] for t in rides["totals"]] == ["2026-01-26", "2026-02-02"]
    # Back home by the evening of the same day: the run's local day is Sunday's, the weeks end on today's.
    BestEffort.objects.of(owner).filter(activity_id=late).update(utc_offset_min=60)
    assert [t["workouts"] for t in body(api.get("totals", period="week", count=2))["totals"]] == [0, 2]


@pytest.mark.django_db
def test_a_sport_no_longer_known_is_left_out_and_logged(api: ApiClient, owner: Athlete,
                                                        planted: dict[int, tuple[int, str]],
                                                        caplog: pytest.LogCaptureFixture,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of 7c, C3. The record table holds known sports only (a check) and the engine's entry refuses any
    other, so the readers' answers are made to hold one: left out, never a 500, one log line each by the
    fixed code, never the string."""
    every = records_read.records_by_family
    years = records_read.record_years
    new = records_read.new_entries

    def renamed_every(*args: Any, **kwargs: Any) -> Any:
        found, fresh = every(*args, **kwargs)
        return (replace(found[0], family="old_sport"), *found[1:]), fresh

    def renamed_years(*args: Any, **kwargs: Any) -> Any:
        found = years(*args, **kwargs)
        return (replace(found[0], family="old_sport"), *found[1:])

    def renamed_new(*args: Any, **kwargs: Any) -> Any:
        found = new(*args, **kwargs)
        first, *others = found.records
        stand_in = SimpleNamespace(entry=SimpleNamespace(**{**asdict(first.entry), "family": "old_sport"}),
                                   activity_id=first.activity_id, found_at=first.found_at)
        return replace(found, records=(stand_in, *others))

    monkeypatch.setattr(records_read, "records_by_family", renamed_every)
    monkeypatch.setattr(records_read, "record_years", renamed_years)
    monkeypatch.setattr(records_read, "new_entries", renamed_new)
    caplog.set_level(logging.DEBUG)
    found = body(api.get("records"))
    assert [s["sport"] for s in found["sports"]] == ["run", "strength"]  # the ride's renamed: left out
    assert [s["sport"] for s in found["index"]] == ["run", "strength"]
    fresh = body(api.get("records/new"))
    assert len(fresh["records"]) == len(new(owner, now=NOW).records) - 1
    logged = [r.getMessage() for r in caplog.records if r.name == "trailden_web.api"]
    said = f"value(s) no longer known, left out ({UNKNOWN_VALUE})"
    assert logged == [f"api: records: 1 stored sport {said}", f"api: records_new: 1 stored sport {said}"]


@pytest.mark.django_db
def test_every_parameter_is_bounded_and_no_value_comes_back(api: ApiClient, owner: Athlete,
                                                           caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    for year in ("1899", "9999", "MARKER", "2025.5", "1e3"):
        refused(api.get("records", year=year), ["year"])
    refused(api.get("records", sport="yoga"), ["sport"], "enum")
    refused(api.get("records", sport="sport:run"), ["sport"], "enum")
    for limit in (0, NEW_MAX + 1, "MARKER"):
        refused(api.get("records/new", limit=limit), ["limit"])
    refused(api.get("totals"), ["period"], "missing")
    refused(api.get("totals", period="decade"), ["period"], "enum")
    for count in (0, TOTALS_MAX + 1, "MARKER"):
        refused(api.get("totals", period="week", count=count), ["count"])
    for skip in (-1, TOTALS_SKIP_MAX + 1, "MARKER", "1.5", 10**30):
        refused(api.get("totals", period="week", skip=skip), ["skip"])
    refused(api.get("totals", period="week", scope="run"), ["scope"], "enum")
    assert len(body(api.get("totals", period="week", count=TOTALS_MAX))["totals"]) == TOTALS_MAX
    for answer in (api.get("records", year="1899"), api.get("totals", period="MARKER")):
        assert "MARKER" not in answer.content.decode()
        assert "1899" not in answer.content.decode()
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for sent in ("MARKER", "1899", "9999", "yoga", "decade"):
        assert sent not in logged


@pytest.mark.django_db
def test_pending_and_outdated_are_said_by_every_call(api: ApiClient, owner: Athlete,
                                                     planted: dict[int, tuple[int, str]]) -> None:
    calls = (("records", {}), ("records/new", {}), ("streaks", {}), ("totals", {"period": "week"}))
    RecordsRecomputeMark.objects.create(athlete=owner)
    for path, params in calls:
        assert (body(api.get(path, **params))["pending"], path) == (True, path)
    RecordsRecomputeMark.objects.of(owner).delete()
    Achievement.objects.of(owner).update(settings_version="older")
    for path, params in calls:
        found = body(api.get(path, **params))
        assert ((found["pending"], found["outdated"]), path) == ((False, True), path)


@pytest.mark.django_db
def test_another_athletes_rows_never_show(api: ApiClient, owner: Athlete, other_athlete: Athlete,
                                          clock_at: Callable[[datetime], None]) -> None:
    theirs = plant_workouts(other_athlete, D0, season(), now=NOW)
    clock_at(NOW)
    found = body(api.get("records"))
    assert (found["sports"], found["index"]) == ([], [])
    assert body(api.get("records/new"))["records"] == []
    assert body(api.get("streaks"))["days_longest"]["length"] == 0
    assert {t["workouts"] for t in body(api.get("totals", period="year", count=3))["totals"]} == {0}
    mine = plant_workouts(owner, D0, [(DAYS - 2, "run", 60.0, 9000.0, 2700, 20.0)], now=NOW)
    sports = body(api.get("records"))["sports"]
    ids = {e["workout_id"] for s in sports for f in s["efforts"] for e in f["entries"]}
    assert ids == set(mine)
    assert not ids & set(theirs)


@pytest.mark.django_db
def test_the_queries_of_each(api: ApiClient, owner: Athlete, planted: dict[int, tuple[int, str]]) -> None:
    """With the login's: the entries (or the rows), the freshness (one query), the index, the home zone."""
    api.token()
    for path, params, most in (("records", {}, 4), ("records", {"sport": "run", "year": 2026}, 4),
                               ("records/new", {}, 3), ("streaks", {}, 4),
                               ("totals", {"period": "month", "count": 120}, 5),
                               ("totals", {"period": "week", "count": 12, "skip": 12}, 5)):
        with CaptureQueriesContext(connection) as context:
            assert api.get(path, **params).status_code == 200
        assert len(context.captured_queries) <= most, (path, params, len(context.captured_queries))


def test_the_endpoints_are_in_the_contract() -> None:
    contract = json.loads((Path(__file__).parents[2] / "openapi.json").read_text())
    for path, operation in (("records", "records"), ("records/new", "records_new"), ("streaks", "streaks"),
                            ("totals", "totals")):
        assert contract["paths"][API + path]["get"]["operationId"] == operation
    assert contract["components"]["schemas"]["TotalsPeriod"]["enum"] == [p.value for p in TotalsPeriod]
    assert [p.value for p in TotalsPeriod] == list(records_read.TOTAL_PERIODS)
