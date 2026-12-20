"""``POST heatmap/detail`` (heatmap round 2): the detailed lines of a zoomed-in map's box, the reader's
(``display_read.heatmap_detail``) for the box grown by a margin, sent to 5 decimals. The box goes in the body,
never a URL; the call needs the CSRF token, as every unsafe call; a box larger than the limit is refused; the
answer is capped; a refusal answers codes only, never a value sent; nothing logs a position.

**Positions.** Made-up lines at sea; every assert names a local count or yes/no, never an answer.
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
from test_training_heatmap_detail import lined

from trailden_engine.display import KIND_CUT, KIND_ROUTE
from trailden_web.api import heatmap as heatmap_api
from trailden_web.api.core import UNKNOWN_VALUE
from trailden_web.core.models import Athlete
from trailden_web.training import display_read

CALL = "heatmap/detail"
# The box a zoomed-in map asks for (made-up, at sea), and the same box grown by the margin on every side.
ASKED = {"south": 10.0, "west": -30.0, "north": 10.04, "east": -29.92}
THROUGH = [(10.02, -30.5), (10.02, -29.95), (10.03, -29.93), (10.02, -29.5)]  # in, two points inside, out


def body(answer: Any, status: int = 200) -> Any:
    ok = answer.status_code == status
    assert ok, answer.status_code  # never the content: it may hold positions
    assert answer["Content-Type"] == "application/json; charset=utf-8"
    assert answer["Cache-Control"] == "no-store"
    return json.loads(answer.content)


def post(api: ApiClient, **sent: Any) -> Any:
    return api.call("post", CALL, {**ASKED, **sent})


def grown(box: dict[str, float]) -> tuple[float, float, float, float]:
    """The asked box grown by the margin's share of its size on every side (latitudes within -90 to 90)."""
    share = heatmap_api.DETAIL_MARGIN
    dlat, dlon = (box["north"] - box["south"]) * share, (box["east"] - box["west"]) * share
    return (max(-90.0, box["south"] - dlat), box["west"] - dlon, min(90.0, box["north"] + dlat),
            box["east"] + dlon)


def ids(found: Any) -> list[int]:
    return [line["workout_id"] for line in found["lines"]]


def rounded(segment: display_read.HeatmapSegment) -> list[list[float]]:
    return [[round(lon, 5) + 0.0, round(lat, 5) + 0.0] for lon, lat in segment.coordinates()]


@pytest.fixture
def season(owner: Athlete) -> dict[str, int]:
    """Runs in 2025 and 2026 through the box, a ride through it, a virtual ride through it (indoor), a car
    drive through it (its training segments elsewhere), and a run far away."""
    far = [(40.0, 50.0), (40.1, 50.1)]
    return {
        "run_2025": lined(owner, datetime(2025, 6, 1, 7, tzinfo=UTC), THROUGH).pk,
        "run_2026": lined(owner, datetime(2026, 3, 2, 7, tzinfo=UTC), THROUGH).pk,
        "ride_2026": lined(owner, datetime(2026, 3, 3, 7, tzinfo=UTC), THROUGH, family="ride").pk,
        "virtual_2026": lined(owner, datetime(2026, 3, 4, 7, tzinfo=UTC), THROUGH, family="ride",
                              indoor=True).pk,
        "car_2026": lined(owner, datetime(2026, 3, 5, 7, tzinfo=UTC), far, THROUGH, far,
                          kinds=[KIND_ROUTE, KIND_CUT, KIND_ROUTE]).pk,
        "far_2026": lined(owner, datetime(2026, 3, 6, 7, tzinfo=UTC), far).pk,
    }


@pytest.mark.django_db
def test_the_answer_is_the_readers_detail_for_the_grown_box(api: ApiClient, owner: Athlete,
                                                            season: dict[str, int]) -> None:
    for year in (2025, 2026, None):
        found = body(post(api, year=year))
        first, last = (None, None) if year is None else (date(year, 1, 1), date(year, 12, 31))
        reader = display_read.heatmap_detail(owner, grown(ASKED), first=first, last=last)
        same = found["lines"] == [
            {"workout_id": line.activity_id, "sport": line.family,
             "segments": [rounded(segment) for segment in line.segments]} for line in reader.lines]
        assert same
        assert (found["year"], found["sport"], found["capped"]) == (year, None, False)
        assert found["points"] == reader.points
        box = found["box"]
        same_box = (box["south"], box["west"], box["north"], box["east"]) == grown(ASKED)
        assert same_box
    assert ids(body(post(api, year=2026))) == [season["run_2026"], season["ride_2026"]]
    assert ids(body(post(api))) == [season["run_2025"], season["run_2026"], season["ride_2026"]]
    assert ids(body(post(api, year=2026, sport="ride"))) == [season["ride_2026"]]
    assert body(post(api, year=2026, sport="ride"))["sport"] == "ride"
    assert ids(body(post(api, year=2024))) == []
    # Clipped: the run's two points inside and the ends of their pieces, never the whole stored line.
    one = body(post(api, year=2025))["lines"][0]
    assert [len(segment) for segment in one["segments"]] == [4]


@pytest.mark.django_db
def test_a_box_near_the_pole_grows_within_90(api: ApiClient, owner: Athlete) -> None:
    found = body(api.call("post", CALL, {"south": 89.95, "west": 10.0, "north": 90.0, "east": 10.1}))
    assert (found["box"]["north"], found["box"]["south"] < 89.95) == (90.0, True)


@pytest.mark.django_db
def test_the_box_is_never_in_the_url_and_a_get_is_no_call(api: ApiClient, owner: Athlete,
                                                          season: dict[str, int]) -> None:
    """The call takes its box in the body only: a GET is a 405, and a box in the query string changes nothing
    (an operation ignores what it doesn't name)."""
    assert api.call("get", CALL).status_code == 405
    query = {"south": 40.0, "west": 50.0, "north": 40.1, "east": 50.1}
    url = CALL + "?" + "&".join(f"{key}={value}" for key, value in query.items())
    with_query = api.call("post", url, {**ASKED, "year": 2026})
    same = body(with_query) == body(post(api, year=2026))
    assert same


@pytest.mark.django_db
def test_a_box_larger_than_the_limit_or_not_a_box_is_refused_with_codes_only(
        api: ApiClient, owner: Athlete, season: dict[str, int], caplog: pytest.LogCaptureFixture) -> None:
    """A refused box answers where and which rule, never what was sent: the answers and the log are searched
    for every value sent (made-up, distinctive numbers), then where each was refused. Counts only on a
    failure."""
    caplog.set_level(logging.DEBUG)
    span = heatmap_api.DETAIL_SPAN_MAX
    answers: list[str] = []
    misplaced: list[int] = []

    def refused(sent: dict[str, Any], loc: list[str], kind: str | None = None,
                raw: str | None = None) -> None:
        answer = api.call("post", CALL, sent, raw=raw)
        found = body(answer, 422)
        answers.append(answer.content.decode())
        where = [item["loc"] for item in found["detail"]]
        rule = found["detail"][0]["type"] if found["detail"] else None
        if where != [["body", *loc]] or (kind is not None and rule != kind):
            misplaced.append(len(answers) - 1)

    base = {"south": 12.345678, "west": -31.234567, "north": 12.387654, "east": -31.176543}
    refused({**base, "north": 12.301234}, ["north"], "box_refused")  # south above north
    refused({**base, "east": -31.298765}, ["east"], "box_refused")  # west above east
    refused({**base, "north": 12.345678 + span + 0.000123}, ["north"], "box_too_large")
    refused({**base, "east": -31.234567 + span + 0.000123}, ["east"], "box_too_large")
    refused({**base, "south": -90.123456}, ["south"])
    refused({**base, "north": 90.123456}, ["north"])
    refused({**base, "west": -361.234567}, ["west"])
    refused({**base, "east": 361.234567}, ["east"])
    refused({**base, "south": "12.345678"}, ["south"])  # a string is not a number
    refused({**base, "south": True}, ["south"])
    refused({**base, "west": None}, ["west"])
    refused({k: v for k, v in base.items() if k != "east"}, ["east"], "missing")
    refused({**base, "year": 1899}, ["year"])
    refused({**base, "year": "2026"}, ["year"])
    refused({**base, "sport": "flying"}, ["sport"], "enum")
    refused({**base, "zoom": 13.456789}, [], "extra_forbidden")  # never the name the client chose
    refused({}, ["south"], raw='{"south": 1e999, "west": -31.234567, "north": 12.387654, "east": -31.176543}')
    logged = "\n".join(record.getMessage() for record in caplog.records)
    sent = ["12.345678", "31.234567", "12.387654", "31.176543", "12.301234", "31.298765", "90.123456",
            "361.234567", "13.456789", "zoom", "flying", "1899"]
    leaked = sum(1 for text in sent if any(text in answer for answer in answers) or text in logged)
    assert leaked == 0, leaked
    assert misplaced == [], misplaced
    # The largest box the limit takes is answered.
    assert post(api, north=ASKED["south"] + span, east=ASKED["west"] + span).status_code == 200


@pytest.mark.django_db
def test_the_answer_logs_no_position(api: ApiClient, owner: Athlete, season: dict[str, int],
                                     caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    assert post(api, year=2026).status_code == 200
    logged = "\n".join(record.getMessage() for record in caplog.records)
    numbers = [f"{value:.4f}" for point in THROUGH for value in point] + [f"{v:.4f}" for v in ASKED.values()]
    leaked = sum(1 for text in numbers if text in logged)
    assert leaked == 0, leaked


@pytest.mark.django_db
def test_capped_newest_kept_by_points_and_by_lines(api: ApiClient, owner: Athlete, season: dict[str, int],
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    whole = body(post(api))
    newest = sum(len(segment) for segment in whole["lines"][-1]["segments"])
    monkeypatch.setattr(heatmap_api, "DETAIL_POINTS_MAX", newest)
    capped = body(post(api))
    newest_id = whole["lines"][-1]["workout_id"]
    assert (capped["capped"], ids(capped), capped["points"]) == (True, [newest_id], newest)
    monkeypatch.setattr(heatmap_api, "DETAIL_POINTS_MAX", whole["points"])
    assert body(post(api))["capped"] is False
    monkeypatch.setattr(heatmap_api, "DETAIL_LINES_MAX", 2)
    two = body(post(api))
    assert two["capped"] is True
    assert len(two["lines"]) <= 2


@pytest.mark.django_db
def test_a_line_of_a_sport_no_longer_known_is_left_out_and_logged(
        api: ApiClient, owner: Athlete, season: dict[str, int], caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch) -> None:
    real = display_read.heatmap_detail

    def renamed(*args: Any, **kwargs: Any) -> display_read.HeatmapDetail:
        from dataclasses import replace
        found = real(*args, **kwargs)
        first, *others = found.lines
        return replace(found, lines=(replace(first, family="old_sport"), *others))

    monkeypatch.setattr(display_read, "heatmap_detail", renamed)
    caplog.set_level(logging.DEBUG)
    found = body(post(api, year=2026))
    assert ids(found) == [season["ride_2026"]]
    assert found["points"] == sum(len(segment) for line in found["lines"] for segment in line["segments"])
    logged = [r.getMessage() for r in caplog.records if r.name == "trailden_web.api"]
    assert logged == [
        f"api: heatmap_detail: 1 stored sport value(s) no longer known, left out ({UNKNOWN_VALUE})"]


@pytest.mark.django_db
def test_another_athletes_lines_never_show(api: ApiClient, owner: Athlete, other_athlete: Athlete) -> None:
    theirs = lined(other_athlete, datetime(2026, 3, 2, 7, tzinfo=UTC), THROUGH)
    assert ids(body(post(api))) == []
    mine = lined(owner, datetime(2026, 3, 3, 7, tzinfo=UTC), THROUGH)
    shown = ids(body(post(api)))
    assert shown == [mine.pk]
    assert theirs.pk not in shown


@pytest.mark.django_db
def test_the_queries(api: ApiClient, owner: Athlete, season: dict[str, int],
                     clock_at: Callable[[datetime], None]) -> None:
    """The login's, the lines (the one query that reads ``detail``), the home zone with a year."""
    api.token()
    for year, most in ((2026, 3), (None, 2)):
        with CaptureQueriesContext(connection) as context:
            assert post(api, year=year, sport="run").status_code == 200
        count = len(context.captured_queries)
        assert count <= most, (year, count)
        assert sum(1 for query in context.captured_queries if '"detail"' in query["sql"]) == 1


def test_the_endpoint_is_in_the_contract_a_post_with_its_box_in_the_body() -> None:
    contract = json.loads((Path(__file__).parents[2] / "openapi.json").read_text())
    entry = contract["paths"][API + CALL]
    assert sorted(entry) == ["post"]
    operation = entry["post"]
    assert operation["operationId"] == "heatmap_detail"
    assert operation.get("parameters", []) == []  # nothing in the URL
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    asked = contract["components"]["schemas"][schema["$ref"].split("/")[-1]]
    assert sorted(asked["properties"]) == ["east", "north", "south", "sport", "west", "year"]
    assert sorted(asked["required"]) == ["east", "north", "south", "west"]
    assert asked["additionalProperties"] is False


def test_the_limits_are_what_the_page_was_built_for() -> None:
    """The page asks at zoom 13 or more (map/heatmap.ts): the frame's widest map there is 1152 pixels, 0.099
    of a degree; the limit holds twice that and keeps the box small."""
    widest_at_13 = 360.0 * 1152 / (512 * 2**13)
    assert widest_at_13 * 2 <= heatmap_api.DETAIL_SPAN_MAX <= 0.5
    assert heatmap_api.DETAIL_POINTS_MAX * 25 <= 2_500_000  # about 25 bytes a point, as the API writes it
