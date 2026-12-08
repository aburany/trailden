"""``GET heatmap`` (step 7c, phase C): one year's light lines, the reader's (``display_read.heatmap``),
outdoor training lines only, every parameter bounded, ``pending``/``missing``/``outdated`` said, capped, and
never a position in an error or a log.

**Positions.** The made-up boxes here are open sea (``test_training_display_read``'s ``planted``); every
assert names a local count or yes/no, never an answer (pytest prints what an assert names).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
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
from trailden_web.core.models import Athlete
from trailden_web.training import display_read, jobs
from trailden_web.training.models import Activity, ActivityRoute

WORLD = (-90.0, -180.0, 90.0, 180.0)
# Made-up boxes: open sea, far from any address. The numbers of the refused box are distinctive, so a test can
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


@pytest.mark.django_db
def test_a_year_is_the_readers_outdoor_training_lines(api: ApiClient, owner: Athlete,
                                                       season: dict[str, int]) -> None:
    for year in (2025, 2026):
        found = body(api.get("heatmap", year=year))
        reader = display_read.heatmap(owner, WORLD, first=date(year, 1, 1), last=date(year, 12, 31))
        same = found["lines"] == [
            {"workout_id": line.activity_id, "sport": line.family,
             "segments": [segment.coordinates() for segment in line.segments]} for line in reader.lines]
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
def test_one_sport_and_a_box(api: ApiClient, owner: Athlete, season: dict[str, int]) -> None:
    assert ids(body(api.get("heatmap", year=2025, sport="ride"))) == [season["ride_2025"]]
    assert body(api.get("heatmap", year=2025, sport="ride"))["sport"] == "ride"
    assert ids(body(api.get("heatmap", year=2025, sport="swim"))) == []
    near_sea = {"south": 9.0, "west": -31.0, "north": 11.0, "east": -29.0}
    at_sea = [season["run_2025"], season["new_year"]]  # not the ride, far from it
    assert ids(body(api.get("heatmap", year=2025, **near_sea))) == at_sea
    # A map that wraps: the same place a turn east.
    turned = {**near_sea, "west": 329.0, "east": 331.0}
    assert ids(body(api.get("heatmap", year=2025, **turned))) == at_sea


@pytest.mark.django_db
def test_every_parameter_is_bounded_and_no_number_of_a_box_comes_back(
        api: ApiClient, owner: Athlete, season: dict[str, int], caplog: pytest.LogCaptureFixture) -> None:
    """A refused request answers where and which rule, never what was sent: the answers and the log are
    searched for every value sent (made-up numbers), first, then where each was refused. A failure names
    counts and positions in this test's list, never an answer."""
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

    refused({}, ["year"], "missing")
    for year in (1899, 9999, "MARKER", "2025.5"):
        refused({"year": year}, ["year"])
    refused({"year": 2025, "sport": "flying"}, ["sport"], "enum")
    # Not all four sides: refused on the first missing one, with the sides sent nowhere in the answer.
    refused({"year": 2025, "south": MARKED["south"], "west": MARKED["west"]}, ["north"], "box_refused")
    # South above north (the marked box): refused.
    refused({"year": 2025, **MARKED}, ["south"], "box_refused")
    west_above_east = {**MARKED, "north": 13.0, "west": -30.0, "east": -31.5}
    refused({"year": 2025, **west_above_east}, ["south"], "box_refused")
    for side, value in (("south", 91.0), ("north", -90.5), ("west", -541.0), ("east", 540.5), ("east", "nan"),
                        ("west", "inf"), ("south", "1e999"), ("north", "MARKER")):
        refused({"year": 2025, **{**MARKED, "north": 13.0, side: value}}, [side])
    logged = "\n".join(record.getMessage() for record in caplog.records)
    sent = [str(value) for value in MARKED.values()] + [f"{value:.2f}" for value in MARKED.values()]
    sent += ["12.3", "31.2", "MARKER", "flying", "91.0", "-90.5", "541.0", "540.5", "nan", "inf", "1e999"]
    leaked = sum(1 for text in sent if any(text in answer for answer in answers) or text in logged)
    assert leaked == 0, leaked
    assert misplaced == [], misplaced


@pytest.mark.django_db
def test_pending_missing_and_outdated(api: ApiClient, owner: Athlete, season: dict[str, int]) -> None:
    def flags() -> tuple[bool, bool, bool]:
        found = body(api.get("heatmap", year=2026))
        return found["pending"], found["missing"], found["outdated"]

    assert flags() == (False, False, False)
    ActivityRoute.objects.of(owner).filter(activity_id=season["run_2026"]).delete()
    assert flags() == (False, True, False)  # no row, nothing waits: made at the next update
    jobs.recompute_stale.defer(athlete_id=owner.pk, everything=False)
    assert flags() == (True, False, False)  # a recompute waits: it comes
    ActivityRoute.objects.of(owner).filter(activity_id=season["car_2026"]).update(settings_version="older")
    assert flags() == (True, False, True)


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


def test_the_endpoint_is_in_the_contract() -> None:
    contract = json.loads((Path(__file__).parents[2] / "openapi.json").read_text())
    operation = contract["paths"][API + "heatmap"]["get"]
    assert operation["operationId"] == "heatmap"
    parameters = {p["name"]: p for p in operation["parameters"]}
    assert parameters["year"]["required"] is True
    for side in ("south", "west", "north", "east"):
        assert parameters[side]["required"] is False
