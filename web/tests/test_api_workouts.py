"""The endpoints of step 7a: ``GET workouts`` (a page of the list), ``GET calendar`` (a month as six weeks,
built by the server) and ``GET freshness`` (one answer for the athlete). The door (sign-in, CSRF, JSON
errors) is ``test_api.py``'s walk; the readers' rules are the training tests'. Here: what the answers hold,
the bounds of what they take, and their query counts. Every value is made up."""

from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from api_helpers import API, ApiClient, History, history_plan, load_history
from django.db import connection
from pytest_django import DjangoAssertNumQueries

from trailden_engine.load.codes import FAMILIES
from trailden_web.api.schemas import Sport, StalledReason
from trailden_web.api.workouts import OFFSET_MAX
from trailden_web.core.models import WORKER_HEARTBEAT, Athlete, WorkerHeartbeat
from trailden_web.training import activities_read, freshness_read
from trailden_web.training.codes import ConnectionKind
from trailden_web.training.models import (
    Activity,
    ActivityEdit,
    ActivitySource,
    RawFile,
    SourceConnection,
    SourceRecord,
)

NOW = datetime(2026, 3, 20, 12, 0, tzinfo=UTC)
NUMBERS = ("distance_m", "moving_s", "climb_m", "avg_speed_mps", "load_points")


def ok(answer: Any) -> Any:
    assert answer.status_code == 200, answer.content
    assert answer["Content-Type"] == "application/json; charset=utf-8"
    return json.loads(answer.content)


def refused(answer: Any, code: str = "invalid_request") -> list[dict[str, Any]]:
    assert answer.status_code == 422, answer.content
    body = json.loads(answer.content)
    assert body["code"] == code
    return list(body["detail"])


def test_the_sport_enum_is_the_engines_families() -> None:
    """The front end's sport module is typed by this enum: a family the engine has and the enum lacks would
    be a 500 here, and a family missing from the module a type error there."""
    assert [sport.value for sport in Sport] == list(FAMILIES)
    assert [reason.value for reason in StalledReason] == list(freshness_read.REASONS)


# --- GET workouts ------------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_page_of_workouts(api: ApiClient, history: History) -> None:
    body = ok(api.get("workouts"))
    assert (body["offset"], body["limit"], body["next_offset"]) == (0, activities_read.PAGE_DEFAULT, None)
    newest = sorted(history.workouts, key=lambda w: w.start, reverse=True)
    assert [item["id"] for item in body["items"]] == [history.ids[w.key] for w in newest]
    for item, planned in zip(body["items"], newest, strict=True):
        assert item["day"] == planned.day.isoformat()
        assert item["start"] == planned.start.isoformat().replace("+00:00", "Z")
        assert item["sport"] == (planned.override or planned.family)
        assert item["name"] == planned.name
        assert item["pending"] is planned.pending
        if planned.pending:
            assert [item[key] for key in NUMBERS] == [None] * len(NUMBERS)
        else:
            assert (item["distance_m"], item["moving_s"], item["climb_m"], item["load_points"]) == (
                planned.distance_m, planned.moving_s, planned.climb_m, planned.points)
        assert item["distance_m"] != planned.summary_distance_m  # never the file's own number
    trip = next(item for item in body["items"] if item["id"] == history.ids["trip"])
    assert (trip["day"], trip["local_start"], trip["utc_offset_min"]) == (
        "2026-03-06", "2026-03-06T23:15:00-05:00", -300)
    indoor = next(item for item in body["items"] if item["id"] == history.ids["indoor"])
    assert indoor["local_start"] == "2026-03-04T18:00:00+01:00"  # no offset: the home zone's clock
    assert (indoor["distance_m"], indoor["avg_speed_mps"]) == (None, None)
    run = next(item for item in body["items"] if item["id"] == history.ids["run"])
    assert run["avg_speed_mps"] == 10_000.0 / 3_000


@pytest.mark.django_db
def test_paging_by_offset_and_limit(api: ApiClient, history: History) -> None:
    first = ok(api.get("workouts", limit=3))
    assert (len(first["items"]), first["next_offset"]) == (3, 3)
    second = ok(api.get("workouts", offset=3, limit=3))
    last = ok(api.get("workouts", offset=6, limit=3))
    assert (len(last["items"]), last["next_offset"]) == (1, None)
    ids = [item["id"] for page in (first, second, last) for item in page["items"]]
    assert ids == [item["id"] for item in ok(api.get("workouts"))["items"]]
    past = ok(api.get("workouts", offset=OFFSET_MAX, limit=activities_read.PAGE_MAX))
    assert (past["items"], past["next_offset"]) == ([], None)


@pytest.mark.django_db
def test_one_year_of_the_list(api: ApiClient, history: History) -> None:
    """Page fixes, S5: the years that have workouts, how many the list holds, and one year of it."""
    body = ok(api.get("workouts", limit=3))
    assert (body["year"], body["total"], body["years"]) == (None, len(history.workouts), [2026])
    year = ok(api.get("workouts", limit=3, year=2026))
    assert year == {**body, "year": 2026}
    none = ok(api.get("workouts", year=2025))
    assert (none["items"], none["total"], none["next_offset"], none["years"]) == ([], 0, None, [2026])
    for edge in activities_read.YEARS:
        assert ok(api.get("workouts", year=edge))["items"] == []


@pytest.mark.django_db
@pytest.mark.parametrize(("params", "field"), [
    ({"offset": -1}, "offset"), ({"offset": OFFSET_MAX + 1}, "offset"), ({"offset": 10**30}, "offset"),
    ({"offset": "abc"}, "offset"), ({"offset": "1.5"}, "offset"), ({"limit": 0}, "limit"),
    ({"limit": activities_read.PAGE_MAX + 1}, "limit"), ({"limit": "nan"}, "limit"),
    ({"year": activities_read.YEARS[0] - 1}, "year"), ({"year": activities_read.YEARS[1] + 1}, "year"),
    ({"year": "MARKER"}, "year"), ({"year": "2025.5"}, "year"), ({"year": 10**30}, "year"),
    ({"sport": "MARKER"}, "sport"), ({"sport": ""}, "sport"),
    ({"name": "MARKER" * 20}, "name"),
])
def test_an_offset_or_limit_out_of_bounds_is_a_422(api: ApiClient, params: dict[str, Any],
                                                   field: str) -> None:
    """Never a reader's ValueError (a 500), never an offset the database can't take."""
    detail = refused(api.get("workouts", **params))
    assert [item["loc"] for item in detail] == [["query", field]]
    assert "MARKER" not in str(detail)


@pytest.mark.django_db
def test_a_page_is_a_fixed_number_of_queries(api: ApiClient, history: History,
                                             django_assert_num_queries: DjangoAssertNumQueries) -> None:
    api.get("me")  # the athlete row exists
    # The login's athlete, the home zone, the years, the sports, the workouts; and the count of a sport, or
    # the sources' names and his own.
    for number, params in ((5, {}), (5, {"year": 2026}), (6, {"sport": "run"}), (7, {"name": "run"}),
                           (7, {"name": "run", "sport": "run", "year": 2026})):
        with django_assert_num_queries(number):
            ok(api.get("workouts", **params))


@pytest.mark.django_db
def test_one_sport_of_the_list(api: ApiClient, history: History) -> None:
    """The sport is the one the list shows (an override, a pending workout), never the file's own."""
    everything = ok(api.get("workouts"))
    assert (everything["sport"], everything["sports"]) == (None, ["ride", "run", "swim", "other"])
    for sport in Sport:
        body = ok(api.get("workouts", sport=sport.value))
        expected = [item for item in everything["items"] if item["sport"] == sport.value]
        assert (body["items"], body["total"], body["sport"]) == (expected, len(expected), sport.value)
        assert (body["years"], body["sports"]) == (everything["years"], everything["sports"])
    runs = ok(api.get("workouts", sport="run", year=2026, limit=2))
    assert (len(runs["items"]), runs["total"], runs["next_offset"]) == (2, 3, 2)
    assert ok(api.get("workouts", sport="run", year=2025))["total"] == 0


@pytest.mark.django_db
def test_a_name_in_the_list(api: ApiClient, history: History) -> None:
    """His own name and the source's, whatever the case, the accents and the order of the words."""
    owner, ids = history.athlete, history.ids
    ActivityEdit.objects.create(athlete=owner, activity_id=ids["trip"], name="Őszi KÖR a Dunán")
    source = SourceConnection.objects.create(athlete=owner, kind=ConnectionKind.STRAVA_ARCHIVE.value)
    for n, key in enumerate(("trip", "swim")):
        SourceRecord.objects.create(athlete=owner, connection=source, source_id=str(n),
                                    activity_id=ids[key], name=f"Straße {n}")

    def found(words: str, **params: Any) -> set[str]:
        body = ok(api.get("workouts", name=words, **params))
        assert body["total"] == len(body["items"])
        return {key for key, pk in ids.items() if pk in {item["id"] for item in body["items"]}}

    assert found("oszi") == found("KOR ŐSZI") == found(" dunan  kor ") == {"trip"}
    assert found("morning") == {"run"}
    assert found("strasse") == {"trip", "swim"}  # the source's, also where his own hides it
    assert found("strasse", sport="swim") == {"swim"}
    assert found("strasse", year=2025) == found("nothing like it") == found("%") == found("_") == set()
    assert found("  ") == set(ids)  # no words: every workout
    assert ok(api.get("workouts", name=" Oszi "))["name"] == "Oszi"
    page = ok(api.get("workouts", name="strasse", limit=1))
    assert (len(page["items"]), page["total"], page["next_offset"]) == (1, 2, 1)
    other = Athlete.objects.create(email="two@example.invalid")
    load_history(other, history_plan())
    assert found("commute") == {"override"}


@pytest.mark.django_db
def test_a_search_reads_the_names_the_list_shows(history: History) -> None:
    """A search reads every source name at once, the list each workout's own: the same one, also when several
    sources named it, one through its file."""
    owner, ids = history.athlete, history.ids
    kinds = [SourceConnection.objects.create(athlete=owner, kind=kind.value)
             for kind in (ConnectionKind.GARMIN_EXPORT, ConnectionKind.STRAVA_ARCHIVE)]
    raw = RawFile.objects.of(owner)[0]
    ActivitySource.objects.create(athlete=owner, activity_id=ids["swim"], raw_file=raw)
    for n, (kind, key, file, name) in enumerate((
            (0, "trip", None, "garmin's"), (1, "trip", None, "strava's"), (0, "swim", raw, "by its file"),
            (0, "swim", None, "a later one"), (1, "override", None, ""), (0, "override", None, "only one"))):
        SourceRecord.objects.create(athlete=owner, connection=kinds[kind], source_id=str(10 - n),
                                    raw_file=file, activity_id=None if file else ids[key], name=name)
    listed = dict(Activity.objects.of(owner).values_list("pk", activities_read.source_name(owner.pk)))
    read = activities_read._source_names(owner.pk)
    assert read == {pk: name for pk, name in listed.items() if name is not None}
    assert (read[ids["trip"]], read[ids["override"]]) == ("strava's", "only one")


@pytest.mark.django_db
def test_the_words_searched_for_reach_no_log(api: ApiClient, history: History,
                                             caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    ok(api.get("workouts", name="MARKER"))
    assert api.get("workouts", name="MARKER" * 20).status_code == 422
    ours = [record.getMessage() for record in caplog.records if not record.name.startswith("django.db")]
    assert "MARKER" not in "\n".join(ours)


# --- GET calendar ------------------------------------------------------------------------------------------


def weeks_of(body: dict[str, Any]) -> list[dict[str, Any]]:
    weeks = body["weeks"]
    assert len(weeks) == 6
    assert all(len(week["days"]) == 7 for week in weeks)
    return list(weeks)


@pytest.mark.django_db
@pytest.mark.parametrize("month", ["2026-02", "2026-03", "2026-04"])
def test_each_weeks_totals_are_the_sum_of_the_workouts_the_answer_lists(api: ApiClient, history: History,
                                                                       month: str) -> None:
    """Cleaned numbers everywhere: a week of the calendar adds up exactly what the same answer lists for it.
    The history's numbers all differ from the files' summaries, and one of its workouts is pending."""
    body = ok(api.get("calendar", month=month))
    seen = 0
    for week in weeks_of(body):
        listed = [w for day in week["days"] for w in day["workouts"]]
        done = [w for w in listed if not w["pending"]]
        seen += len(listed)
        assert week["totals"] == {
            "workouts": len(listed), "pending": len(listed) - len(done),
            "distance_m": math.fsum(w["distance_m"] for w in done if w["distance_m"] is not None),
            "moving_s": sum(w["moving_s"] for w in done),
            "load_points": math.fsum(w["load_points"] for w in done),
            "not_training": 0,
        }, week["start"]
        assert all(w["distance_m"] != 11_500.0 for w in listed)  # never the file's summary
    assert seen > 0


@pytest.mark.django_db
def test_a_month_as_six_weeks_built_by_the_server(api: ApiClient, history: History,
                                                  clock_at: Callable[[datetime], None]) -> None:
    clock_at(NOW)
    body = ok(api.get("calendar", month="2026-03"))
    assert (body["month"], body["today"], body["prev"], body["next"]) == ("2026-03", "2026-03-20", "2026-02",
                                                                          "2026-04")
    days = [day for week in weeks_of(body) for day in week["days"]]
    grid = [(date(2026, 2, 23) + timedelta(days=n)).isoformat() for n in range(42)]
    assert [d["day"] for d in days] == grid
    assert [week["start"] for week in body["weeks"]] == [d["day"] for d in days[::7]]
    assert [d["in_month"] for d in days] == [d["day"].startswith("2026-03") for d in days]
    placed = {w["id"]: d["day"] for d in days for w in d["workouts"]}
    assert placed == {history.ids[w.key]: w.day.isoformat() for w in history.workouts}
    assert placed[history.ids["boundary"]] == "2026-04-01"
    pending = next(w for d in days for w in d["workouts"] if w["id"] == history.ids["pending"])
    assert pending["pending"]
    assert [pending[key] for key in NUMBERS] == [None] * len(NUMBERS)


@pytest.mark.django_db
def test_without_a_month_the_athletes_today_decides(api: ApiClient, owner: Athlete,
                                                    clock_at: Callable[[datetime], None]) -> None:
    clock_at(datetime(2026, 3, 31, 22, 30, tzinfo=UTC))  # 00:30 on 1 April in Budapest
    body = ok(api.get("calendar"))
    assert (body["month"], body["today"]) == ("2026-04", "2026-04-01")
    assert ok(api.get("me"))["today"] == body["today"]
    assert not any(day["workouts"] for week in weeks_of(body) for day in week["days"])
    nothing = {"workouts": 0, "pending": 0, "distance_m": 0.0, "moving_s": 0, "load_points": 0.0,
               "not_training": 0}
    assert all(week["totals"] == nothing for week in body["weeks"])


@pytest.mark.django_db
def test_the_first_and_the_last_month(api: ApiClient, owner: Athlete) -> None:
    low, high = activities_read.YEARS
    first = ok(api.get("calendar", month=f"{low}-01"))
    assert (first["prev"], first["next"]) == (None, f"{low}-02")
    last = ok(api.get("calendar", month=f"{high}-12"))
    assert (last["prev"], last["next"]) == (f"{high}-11", None)


@pytest.mark.django_db
@pytest.mark.parametrize(("month", "code"), [
    ("2026-13", "string_pattern_mismatch"), ("2026-00", "string_pattern_mismatch"),
    ("2026-1", "string_pattern_mismatch"), ("26-01", "string_pattern_mismatch"),
    ("2026-01-01", "string_pattern_mismatch"), ("next", "string_pattern_mismatch"),
    ("1899-12", "month_refused"), ("9999-01", "month_refused"),
])
def test_a_month_that_isnt_one_is_a_422_that_never_says_it(api: ApiClient, owner: Athlete, month: str,
                                                           code: str) -> None:
    answer = api.get("calendar", month=month)
    detail = refused(answer, "month_refused" if code == "month_refused" else "invalid_request")
    assert detail == [{"loc": ["query", "month"], "type": code}]
    assert month not in answer.content.decode()


@pytest.mark.django_db
def test_a_month_is_a_fixed_number_of_queries(api: ApiClient, history: History,
                                              django_assert_num_queries: DjangoAssertNumQueries) -> None:
    api.get("me")
    with django_assert_num_queries(3) as context:  # the login's athlete, the home zone, the 42 days' workouts
        body = ok(api.get("calendar", month="2026-03"))
    shown = sum(len(day["workouts"]) for week in body["weeks"] for day in week["days"])
    assert shown == len(history.workouts)
    assert len([q for q in context.captured_queries if '"training_activity"' in q["sql"]]) == 1


@pytest.mark.django_db
def test_the_calendar_never_shows_another_athletes_workouts(api: ApiClient, history: History) -> None:
    other = Athlete.objects.create(email="two@example.invalid")
    theirs = load_history(other, history_plan())
    body = ok(api.get("calendar", month="2026-03"))
    shown = {w["id"] for week in body["weeks"] for day in week["days"] for w in day["workouts"]}
    assert shown == set(history.ids.values())
    assert not shown & set(theirs.ids.values())


@pytest.mark.django_db
def test_a_month_in_the_query_reaches_no_log(api: ApiClient, owner: Athlete,
                                             caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    for month in ("MARKER-2026-03", "1899-12"):
        assert api.get("calendar", month=month).status_code == 422
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "MARKER" not in logged
    assert "1899" not in logged


# --- GET freshness -----------------------------------------------------------------------------------------


def plant_job(athlete: Athlete, status: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO procrastinate_jobs (queue_name, task_name, args, status, abort_requested) "
            "VALUES ('default', 'trailden.process_raw_file', %s, %s::procrastinate_job_status, false)",
            [json.dumps({"athlete_id": athlete.pk, "raw_file_id": 1}), status])


@pytest.mark.django_db
def test_freshness(api: ApiClient, history: History, clock_at: Callable[[datetime], None],
                   django_assert_num_queries: DjangoAssertNumQueries) -> None:
    clock_at(NOW)
    # The history: a file waits, no job, the worker never seen; a workout without best efforts.
    api.get("me")
    with django_assert_num_queries(4):  # the login's athlete, the state, the home zone, the word
        body = ok(api.get("freshness"))
    assert re.fullmatch("[0-9a-f]{16}", body.pop("changed"))
    assert body == {"pending": True, "stalled": True, "why": ["worker_silent", "no_job"], "outdated": True}
    WorkerHeartbeat.objects.create(name=WORKER_HEARTBEAT, seen_at=NOW - timedelta(minutes=1))
    plant_job(history.athlete, "todo")
    body = ok(api.get("freshness"))
    word = body.pop("changed")
    assert body == {"pending": True, "stalled": False, "why": [], "outdated": True}
    RawFile.objects.of(history.athlete).filter(status="waiting").delete()
    body = ok(api.get("freshness"))
    assert body.pop("changed") != word
    assert body == {"pending": False, "stalled": False, "why": [], "outdated": True}


@pytest.mark.django_db
def test_freshness_of_an_athlete_without_anything(api: ApiClient, owner: Athlete) -> None:
    body = ok(api.get("freshness"))
    assert len(body.pop("changed")) == 16
    assert body == {"pending": False, "stalled": False, "why": [], "outdated": False}


def test_the_new_endpoints_are_in_the_contract() -> None:
    from pathlib import Path

    contract = json.loads((Path(__file__).parents[1] / "openapi.json").read_text())
    for path in ("workouts", "calendar", "freshness"):
        assert (API + path) in contract["paths"]
    assert contract["components"]["schemas"]["Sport"]["enum"] == list(FAMILIES)
