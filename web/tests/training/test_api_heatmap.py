"""``GET heatmap`` (step 7c, phase C): one year's light lines, the reader's (``display_read.heatmap``),
outdoor training lines only, sent to 5 decimals, every parameter bounded, no box taken (review of 7c, S1),
``pending``/``missing``/``outdated`` said of the year asked (S4), capped, and never a position in an error or
a log. Without a year, every year (heatmap round 2: the page's "All years").

**Positions.** The made-up boxes here are open sea (``test_training_display_read``'s ``planted``); every
assert names a local count or yes/no, never an answer (pytest prints what an assert names).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from api_helpers import API, ApiClient
from django.db import connection
from django.test.utils import CaptureQueriesContext
from test_training_display_read import planted

from trailden_engine.display import KIND_CUT, KIND_ROUTE
from trailden_web.api import heatmap as heatmap_api
from trailden_web.api.core import UNKNOWN_VALUE
from trailden_web.core.models import Athlete
from trailden_web.training import display_read, jobs
from trailden_web.training.models import Activity, ActivityRoute

WORLD = (-90.0, -180.0, 90.0, 180.0)
# Made-up boxes: open sea, far from any address. The numbers of the marked box are distinctive, so a test can
# look for them in an answer and a log.
SEA = (10.0, -30.0, 10.5, -29.5)
FAR = (-60.0, 100.0, -59.5, 100.6)
MARKED = {"south": 12.345678, "west": -31.234567, "north": 11.987654, "east": -30.876543}


def body(answer: Any, status: int = 200) -> Any:
    ok = answer.status_code == status
    assert ok, answer.status_code  # never the content: it may hold positions
    assert answer["Content-Type"] == "application/json; charset=utf-8"
    assert answer["Cache-Control"] == "no-store"
    return json.loads(answer.content)


def ids(found: Any) -> list[int]:
    return [line["workout_id"] for line in found["lines"]]


@pytest.fixture
def season(owner: Athlete) -> dict[str, int]:
    """Runs and a ride in 2025 and 2026, an indoor ride with a line, a workout that is a cut stretch only,
    and a run with a cut stretch between two training ones."""
    return {
        "run_2025": planted(owner, datetime(2025, 6, 1, 7, tzinfo=UTC), SEA).pk,
        "ride_2025": planted(owner, datetime(2025, 7, 1, 7, tzinfo=UTC), FAR, family="ride").pk,
        "run_2026": planted(owner, datetime(2026, 3, 2, 7, tzinfo=UTC), SEA).pk,
        "indoor_2026": planted(owner, datetime(2026, 3, 3, 7, tzinfo=UTC), SEA, family="ride",
                               indoor=True).pk,
        "cut_only_2026": planted(owner, datetime(2026, 3, 4, 7, tzinfo=UTC), SEA, kinds=(KIND_CUT,)).pk,
        "car_2026": planted(owner, datetime(2026, 3, 5, 7, tzinfo=UTC), FAR,
                            kinds=(KIND_ROUTE, KIND_CUT, KIND_ROUTE)).pk,
        # New Year's Eve on a trip to New York, already New Year's Day in UTC: a year is of local days.
        "new_year": planted(owner, datetime(2026, 1, 1, 0, 30, tzinfo=UTC), SEA, offset=-300).pk,
    }


def rounded(segment: display_read.HeatmapSegment) -> list[list[float]]:
    """A segment's points as the answer sends them: to 5 decimals of a degree."""
    return [[round(lon, 5) + 0.0, round(lat, 5) + 0.0] for lon, lat in segment.coordinates()]


@pytest.mark.django_db
def test_a_year_is_the_readers_outdoor_training_lines(api: ApiClient, owner: Athlete,
                                                       season: dict[str, int]) -> None:
    for year in (2025, 2026):
        found = body(api.get("heatmap", year=year))
        reader = display_read.heatmap(owner, WORLD, first=date(year, 1, 1), last=date(year, 12, 31))
        same = found["lines"] == [
            {"workout_id": line.activity_id, "sport": line.family,
             "segments": [rounded(segment) for segment in line.segments]} for line in reader.lines]
        assert same
        assert (found["year"], found["sport"], found["capped"]) == (year, None, False)
        assert found["points"] == reader.points
    assert ids(body(api.get("heatmap", year=2026))) == [season["run_2026"], season["car_2026"]]
    assert ids(body(api.get("heatmap", year=2025))) == [season["run_2025"], season["ride_2025"],
                                                        season["new_year"]]
    assert ids(body(api.get("heatmap", year=2024))) == []
    # The car drive's line: its two training segments, never the cut one; the indoor ride and the cut-only
    # workout are never on it.
    lines = body(api.get("heatmap", year=2026))["lines"]
    car = next(line for line in lines if line["workout_id"] == season["car_2026"])
    assert len(car["segments"]) == 2
    # Without the offset the watch recorded, the home zone decides (Budapest: 01:30 on 1 January): 2026.
    new_year = Activity.objects.of(owner).get(pk=season["new_year"])
    new_year.utc_offset_min = None
    new_year.save()
    assert ids(body(api.get("heatmap", year=2026)))[0] == season["new_year"]
    assert season["new_year"] not in ids(body(api.get("heatmap", year=2025)))


@pytest.mark.django_db
def test_no_year_is_every_year(api: ApiClient, owner: Athlete, season: dict[str, int]) -> None:
    """Heatmap round 2: no year asks for every year (the page's "All years"): the reader's whole history, as a
    year's answer is made, with the flags of the whole history."""
    found = body(api.get("heatmap"))
    reader = display_read.heatmap(owner, WORLD)
    same = found["lines"] == [
        {"workout_id": line.activity_id, "sport": line.family,
         "segments": [rounded(segment) for segment in line.segments]} for line in reader.lines]
    assert same
    assert (found["year"], found["sport"], found["capped"]) == (None, None, False)
    assert found["points"] == reader.points
    assert ids(found) == [season["run_2025"], season["ride_2025"], season["new_year"], season["run_2026"],
                          season["car_2026"]]
    assert ids(body(api.get("heatmap", sport="ride"))) == [season["ride_2025"]]
    assert (found["pending"], found["missing"], found["outdated"]) == (False, False, False)
    ActivityRoute.objects.of(owner).filter(activity_id=season["new_year"]).delete()
    every = body(api.get("heatmap"))
    assert (every["pending"], every["missing"], every["outdated"]) == (False, True, False)


@pytest.mark.django_db
def test_one_sport(api: ApiClient, owner: Athlete, season: dict[str, int]) -> None:
    assert ids(body(api.get("heatmap", year=2025, sport="ride"))) == [season["ride_2025"]]
    assert body(api.get("heatmap", year=2025, sport="ride"))["sport"] == "ride"
    assert ids(body(api.get("heatmap", year=2025, sport="swim"))) == []


@pytest.mark.django_db
def test_a_box_is_no_parameter_and_one_sent_anyway_is_ignored(
        api: ApiClient, owner: Athlete, season: dict[str, int], caplog: pytest.LogCaptureFixture) -> None:
    """No position goes into a URL (review of 7c, S1): the call takes no box. A query parameter it doesn't
    name is **ignored**, as by every call of the API (Ninja's way, held here): a box sent anyway (the marked
    numbers, which would leave the far ride out) answers exactly the whole world's year, a 200, and none of
    its numbers comes back in the answer or a log."""
    caplog.set_level(logging.DEBUG)
    whole = api.get("heatmap", year=2025)
    boxed = api.get("heatmap", year=2025, **MARKED)
    same = body(boxed) == body(whole)
    assert same
    assert season["ride_2025"] in ids(body(boxed))  # far from the marked box: the box changed nothing
    near_sea = {"south": 9.0, "west": -31.0, "north": 11.0, "east": -29.0}
    assert ids(body(api.get("heatmap", year=2025, **near_sea))) == ids(body(whole))
    logged = "\n".join(record.getMessage() for record in caplog.records)
    sent = [str(value) for value in MARKED.values()] + [f"{value:.2f}" for value in MARKED.values()]
    leaked = sum(1 for text in sent if text in boxed.content.decode() or text in logged)
    assert leaked == 0, leaked


@pytest.mark.django_db
def test_every_parameter_is_bounded_and_no_value_sent_comes_back(
        api: ApiClient, owner: Athlete, season: dict[str, int], caplog: pytest.LogCaptureFixture) -> None:
    """A refused request answers where and which rule, never what was sent: the answers and the log are
    searched for every value sent, first, then where each was refused. A failure names counts and positions
    in this test's list, never an answer."""
    caplog.set_level(logging.DEBUG)
    answers: list[str] = []
    misplaced: list[int] = []  # the requests (by their place below) refused at another field or rule

    def refused(params: dict[str, Any], loc: list[str], kind: str | None = None) -> None:
        answer = api.get("heatmap", **params)
        found = body(answer, 422)
        answers.append(answer.content.decode())
        where = [item["loc"] for item in found["detail"]]
        rule = found["detail"][0]["type"] if found["detail"] else None
        if where != [["query", *loc]] or (kind is not None and rule != kind):
            misplaced.append(len(answers) - 1)

    for year in (1899, 9999, "MARKER", "2025.5"):
        refused({"year": year}, ["year"])
    refused({"year": 2025, "sport": "flying"}, ["sport"], "enum")
    logged = "\n".join(record.getMessage() for record in caplog.records)
    sent = ["MARKER", "flying", "1899", "9999", "2025.5"]
    leaked = sum(1 for text in sent if any(text in answer for answer in answers) or text in logged)
    assert leaked == 0, leaked
    assert misplaced == [], misplaced


@pytest.mark.django_db
def test_points_go_out_to_five_decimals(api: ApiClient, owner: Athlete, season: dict[str, int]) -> None:
    """About a metre (review of 7c, C6): within half the last decimal of the stored line's points, never
    more decimals than five. Counts only."""
    found = body(api.get("heatmap", year=2026))
    reader = display_read.heatmap(owner, WORLD, first=date(2026, 1, 1), last=date(2026, 12, 31))
    sent = [value for line in found["lines"] for segment in line["segments"] for point in segment
            for value in point]
    stored = [value for line in reader.lines for segment in line.segments for point in segment.coordinates()
              for value in point]
    assert len(sent) == len(stored) > 0
    too_far = sum(1 for a, b in zip(sent, stored, strict=True) if abs(a - b) > 0.5e-5 + 1e-12)
    too_long = sum(1 for value in sent if len(repr(value).split(".")[-1]) > 5)
    assert (too_far, too_long) == (0, 0)


@pytest.mark.django_db
def test_pending_missing_and_outdated_are_of_the_year_asked(api: ApiClient, owner: Athlete,
                                                            season: dict[str, int]) -> None:
    """Review of 7c, S4: a line missing (or outdated) in one year says nothing about another. The year is of
    local days, as the lines are chosen: New Year's Eve in New York (New Year's Day in UTC) is 2025's."""
    def flags(year: int) -> tuple[bool, bool, bool]:
        found = body(api.get("heatmap", year=year))
        return found["pending"], found["missing"], found["outdated"]

    clean = (False, False, False)
    assert (flags(2025), flags(2026)) == (clean, clean)
    ActivityRoute.objects.of(owner).filter(activity_id=season["new_year"]).delete()
    assert (flags(2025), flags(2026)) == ((False, True, False), clean)  # nothing waits: the next update
    jobs.recompute_stale.defer(athlete_id=owner.pk, everything=False)
    assert (flags(2024), flags(2025), flags(2026)) == (clean, (True, False, False), clean)  # one waits
    ActivityRoute.objects.of(owner).filter(activity_id=season["car_2026"]).update(settings_version="older")
    assert (flags(2025), flags(2026)) == ((True, False, False), (False, False, True))
    ActivityRoute.objects.of(owner).filter(activity_id=season["run_2026"]).delete()
    assert (flags(2025), flags(2026)) == ((True, False, False), (True, False, True))


@pytest.mark.django_db
def test_a_line_of_a_sport_no_longer_known_is_left_out_and_logged(
        api: ApiClient, owner: Athlete, season: dict[str, int], caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch) -> None:
    """The route table holds known sports only (a check), so the reader's answer is made to hold one: the
    line is left out, never a 500, and one log line counts it by the fixed code (review of 7c, C3)."""
    real = display_read.heatmap

    def renamed(*args: Any, **kwargs: Any) -> display_read.Heatmap:
        found = real(*args, **kwargs)
        first, *others = found.lines
        return replace(found, lines=(replace(first, family="old_sport"), *others))

    monkeypatch.setattr(display_read, "heatmap", renamed)
    caplog.set_level(logging.DEBUG)
    found = body(api.get("heatmap", year=2026))
    assert ids(found) == [season["car_2026"]]
    assert found["points"] == sum(len(segment) for line in found["lines"] for segment in line["segments"])
    logged = [r.getMessage() for r in caplog.records if r.name == "trailden_web.api"]
    assert logged == [f"api: heatmap: 1 stored sport value(s) no longer known, left out ({UNKNOWN_VALUE})"]


@pytest.mark.django_db
def test_a_year_holds_at_most_its_cap_keeping_the_newest_lines(
        api: ApiClient, owner: Athlete, season: dict[str, int], monkeypatch: pytest.MonkeyPatch) -> None:
    whole = body(api.get("heatmap", year=2026))
    last = whole["lines"][-1]
    newest = sum(len(segment) for segment in last["segments"])
    monkeypatch.setattr(heatmap_api, "POINTS_MAX", newest)
    capped = body(api.get("heatmap", year=2026))
    assert (capped["capped"], ids(capped), capped["points"]) == (True, [last["workout_id"]], newest)
    monkeypatch.setattr(heatmap_api, "POINTS_MAX", whole["points"])
    assert body(api.get("heatmap", year=2026))["capped"] is False


@pytest.mark.django_db
def test_another_athletes_lines_never_show(api: ApiClient, owner: Athlete, other_athlete: Athlete) -> None:
    theirs = planted(other_athlete, datetime(2026, 3, 2, 7, tzinfo=UTC), SEA)
    assert ids(body(api.get("heatmap", year=2026))) == []
    mine = planted(owner, datetime(2026, 3, 3, 7, tzinfo=UTC), SEA)
    shown = ids(body(api.get("heatmap", year=2026)))
    assert shown == [mine.pk]
    assert theirs.pk not in shown


@pytest.mark.django_db
def test_the_queries(api: ApiClient, owner: Athlete, season: dict[str, int],
                     clock_at: Callable[[datetime], None]) -> None:
    """The login's, the lines (never a detail line), the home zone (the year's days), the flags."""
    api.token()
    with CaptureQueriesContext(connection) as context:
        assert api.get("heatmap", year=2026, sport="run").status_code == 200
    count = len(context.captured_queries)
    assert count <= 4, count
    assert not any('"detail"' in query["sql"] for query in context.captured_queries)
    with CaptureQueriesContext(connection) as context:
        assert api.get("heatmap").status_code == 200  # every year: no home zone
    count = len(context.captured_queries)
    assert count <= 3, count
    assert not any('"detail"' in query["sql"] for query in context.captured_queries)


def test_the_endpoint_is_in_the_contract_with_a_year_and_a_sport_only() -> None:
    contract = json.loads((Path(__file__).parents[2] / "openapi.json").read_text())
    operation = contract["paths"][API + "heatmap"]["get"]
    assert operation["operationId"] == "heatmap"
    parameters = {p["name"]: p for p in operation["parameters"]}
    assert sorted(parameters) == ["sport", "year"]  # no box: a position never goes into a URL
    assert parameters["year"]["required"] is False  # none: every year
    assert parameters["sport"]["required"] is False


# --- the year the page opens on ----------------------------------------------------------------------------


@pytest.mark.django_db
def test_me_says_the_day_of_the_last_workout_with_a_line(api: ApiClient, owner: Athlete,
                                                         season: dict[str, int]) -> None:
    assert body(api.get("me"))["last_line_day"] == "2026-03-05"


@pytest.mark.django_db
def test_an_indoor_workout_or_a_cut_line_of_a_new_year_is_not_it(api: ApiClient, owner: Athlete,
                                                                 other_athlete: Athlete) -> None:
    planted(owner, datetime(2026, 12, 28, 7, tzinfo=UTC), SEA)
    # More of them than one batch: the search goes on until it finds a line.
    for day in range(1, display_read.LAST_LINE_BATCH + 3):
        planted(owner, datetime(2027, 1, day, 7, tzinfo=UTC), SEA, family="ride", indoor=True)
        planted(owner, datetime(2027, 1, day, 9, tzinfo=UTC), SEA, kinds=(KIND_CUT,))
    planted(other_athlete, datetime(2027, 1, 20, 7, tzinfo=UTC), SEA)
    found = body(api.get("me"))
    assert found["last_line_day"] == "2026-12-28"
    assert found["last_workout_day"] > "2027-01-01"
    planted(owner, datetime(2027, 1, 9, 7, tzinfo=UTC), SEA)
    assert body(api.get("me"))["last_line_day"] == "2027-01-09"


@pytest.mark.django_db
def test_the_day_is_the_local_one(api: ApiClient, owner: Athlete) -> None:
    planted(owner, datetime(2027, 1, 1, 0, 30, tzinfo=UTC), SEA, offset=-300)  # still New Year's Eve there
    assert body(api.get("me"))["last_line_day"] == "2026-12-31"


@pytest.mark.django_db
def test_without_a_line_there_is_no_day(api: ApiClient, owner: Athlete) -> None:
    planted(owner, datetime(2027, 1, 1, 7, tzinfo=UTC), SEA, indoor=True)
    found = body(api.get("me"))
    assert (found["last_line_day"], found["last_workout_day"]) == (None, "2027-01-01")
