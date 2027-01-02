"""``route_check``: how often routes were done again, in counts with a known answer; which workouts are in it;
that it writes nothing; and that nothing private is in what it prints or logs, also when a line is broken.
Every value is made up."""

from __future__ import annotations

import io
import logging
import re
from datetime import timedelta
from typing import Any

import numpy as np
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from test_training_records_choice import workout
from training_helpers import T0, days, store_and_process, virtual_ride

from trailden_engine.same_route import RULES
from trailden_engine.testing import outings as made
from trailden_engine.testing.synth import LOOP, Course, Leg, Scenario, to_fit
from trailden_web.core.models import Athlete
from trailden_web.training import jobs, route_check, routes
from trailden_web.training.models import (
    Activity,
    ActivityEdit,
    ActivityRoute,
    SourceConnection,
    SourceRecord,
)

LAT, LON = 11.11223344, 22.33445566
Way = made.FloatArray


def checked(*args: str) -> str:
    out = io.StringIO()
    call_command("route_check", *args, stdout=out)
    return out.getvalue()


def told(text: str, sport: str, rule: str) -> list[int]:
    """A rule's line in a sport's part: the routes done 2, 3, 5 and 10 times or more, and the workouts."""
    part = text.split(f"\n{sport}: ")[1].split("\n\n")[0]
    (found,) = [line for line in part.splitlines() if re.match(rf"  {rule}  +\d", line)]
    return [int(number) for number in re.findall(r"\d+", found)]


def planted(athlete: Athlete, *ways: Way, family: str = "run", sport: str = "running", first_day: int = 0,
            seed: int = 1, origin: tuple[float, float] = made.ORIGIN, **how: Any) -> list[Activity]:
    """Workouts with a stored line each, as processing would have left them (no file behind them)."""
    found = []
    for number, way in enumerate(ways):
        luck = np.random.default_rng([seed, first_day, number])
        columns = routes.route_columns(made.recorded(way, luck, origin=origin, **how))
        activity = Activity.objects.create(
            athlete=athlete, start_time=T0 + days(first_day + number), family=family, sport=sport,
            indoor=False, distance_source="device", has_gps=True, engine_version="made-up", elapsed_s=1800.0,
            timer_s=1700.0, sample_count=1800, streams_path="workouts/1/ab/x.streams.npz")
        ActivityRoute.objects.create(athlete=athlete, activity=activity, **{**columns, "family": family})
        found.append(activity)
    return found


def way_of(number: int, metres: float = 5_000.0) -> Way:
    return made.loop(np.random.default_rng([99, number]), metres)


# ------------------------------------------------------------------ the counts


@pytest.mark.django_db
def test_it_counts_the_routes_done_again(owner: Athlete) -> None:
    """Runs: one route five times, one three times, one twice, four once. Rides: one of those ways, twice."""
    runs = [way_of(0)] * 5 + [way_of(1)] * 3 + [way_of(2)] * 2 + [way_of(n) for n in range(3, 7)]
    planted(owner, *runs)
    planted(owner, way_of(0), way_of(0), family="ride", sport="cycling", first_day=40)
    text = checked()
    assert "Runs: 14 with a line, 0 of them too small to compare\n" in text
    for rule in RULES:
        assert told(text, "Runs", rule.name) == [3, 2, 1, 0, 8]
        assert told(text, "Rides", rule.name) == [1, 0, 0, 0, 0]  # another sport is another route
        assert told(text, "Hikes and walks", f"{rule.name}, loops joined") == [0] * 5
    assert "All sports, routes done 5 times or more:\n  as they are: tight 1, middle 1, loose 1\n" in text


@pytest.mark.django_db
def test_loops_begun_elsewhere_are_counted_apart(owner: Athlete) -> None:
    way = way_of(0)
    planted(owner, *[way] * 2, *[made.begun_at(way, 0.5)] * 3, way[::-1])
    text = checked()
    assert told(text, "Runs", "middle") == [2, 1, 0, 0, 3]
    assert told(text, "Runs", "middle, loops joined") == [1, 1, 1, 0, 5]


@pytest.mark.django_db
def test_through_the_files_the_way_his_come(owner: Athlete) -> None:
    """Read from files: a loop three times and another one. (Without a course every made-up file runs due
    north.)"""
    def round_(day: int, *points: tuple[float, float], lat: float = LAT) -> bytes:
        return to_fit(Scenario((Leg(1800, 3.0, 140),), start=T0 + days(day), origin=(lat, LON),
                               course=Course(LOOP, ((0.0, 0.0), *points))))

    square = ((1350.0, 0.0), (1350.0, 1350.0), (0.0, 1350.0))
    store_and_process(owner, *(round_(n, *square) for n in range(3)),
                      round_(3, (-1350.0, 0.0), (-1350.0, 1350.0), (0.0, 1350.0)), virtual_ride(T0 + days(5)))
    text = checked()
    assert "Runs: 4 with a line" in text
    assert told(text, "Runs", "middle") == [1, 1, 0, 0, 3]
    assert "Rides: 0 with a line" in text  # the virtual one has positions of a made-up world
    assert "Lines the app still owes: 0 on their way, 0 missing, 0 out of date" in text


# ------------------------------------------------------------------ which workouts are in it


@pytest.mark.django_db
def test_his_word_on_the_sport_and_on_training_counts(owner: Athlete) -> None:
    """Two rides the files call "Other" join the third once they have their sport; a boat trip marked "Not
    training" is out of everything but its own count."""
    way = way_of(0)
    planted(owner, way, family="ride", sport="cycling")
    first, second, boat, drive = planted(owner, *[way] * 4, family="other", sport="generic", first_day=10)
    ActivityEdit.objects.create(athlete=owner, activity=boat, not_training=True)
    text = checked()
    assert 'Still under "Other", outdoors and with a line: 3\n  They are not in the counts below' in text
    assert 'Marked "Not training", left out: 1\n' in text
    assert told(text, "Rides", "middle") == [0] * 5
    for activity in (first, second):
        ActivityEdit.objects.create(athlete=owner, activity=activity, sport_override="ride")
    ActivityEdit.objects.create(athlete=owner, activity=drive, not_training=True)
    text = checked()
    assert told(text, "Rides", "middle") == [1, 1, 0, 0, 3]
    assert 'outdoors and with a line: 0\nMarked "Not training", left out: 2\n' in text
    assert "give them their sport first" not in text
    assert "2 out of date" in text  # their lines were made for "Other": an edit's own job makes them again


@pytest.mark.django_db
def test_indoors_e_bikes_cars_and_small_ones_are_left_out(owner: Athlete) -> None:
    way = way_of(0)
    inside, car, *_ = planted(owner, *[way] * 4, family="ride", sport="cycling")
    ActivityRoute.objects.filter(activity=inside).update(indoor=True)
    row = ActivityRoute.objects.get(activity=car)
    assert row.detail is not None
    for segment in row.detail["segments"]:
        segment["kind"] = "cut"
    row.save()
    by_file, by_list = planted(owner, way, way, family="ride", sport="cycling", first_day=10)
    Activity.objects.filter(pk=by_file.pk).update(sub_sport="e_bike_fitness")
    # What a source's list calls an e-bike ride, tied to the workout as the import ties it.
    listed = SourceConnection.objects.create(athlete=owner, kind="strava_archive")
    store_and_process(owner, to_fit(Scenario((Leg(900, 6.0, 120),), "cycling", start=T0 + days(20))))
    newest = Activity.objects.of(owner).latest("start_time")
    raw = newest.sources.get().raw_file  # type: ignore[attr-defined]
    SourceRecord.objects.create(athlete=owner, connection=listed, source_id="77", e_bike=True, raw_file=raw)
    planted(owner, way_of(3, 600.0), family="ride", sport="cycling", first_day=30)
    text = checked()
    assert by_list.pk != by_file.pk
    assert "Rides: 4 with a line, 1 of them too small to compare; e-bike rides, left out: 2\n" in text
    assert told(text, "Rides", "middle") == [1, 1, 0, 0, 3]


@pytest.mark.django_db
def test_the_lines_still_owed(owner: Athlete, other_athlete: Athlete) -> None:
    gone, old, _ = planted(owner, *[way_of(0)] * 3)
    ActivityRoute.objects.filter(activity=gone).delete()
    ActivityRoute.objects.filter(activity=old).update(settings_version="older")
    workout(owner, T0 + days(10), family="run", has_file=False)  # entered by hand: no line is owed
    jobs.recompute_stale.defer(athlete_id=other_athlete.pk, everything=False)
    mine = ("--athlete-id", str(owner.pk))
    assert "still owes: 0 on their way, 1 missing, 1 out of date" in checked(*mine)
    jobs.recompute_stale.defer(athlete_id=owner.pk, everything=False)
    assert "still owes: 1 on their way, 0 missing, 1 out of date" in checked(*mine)
    assert told(checked(*mine), "Runs", "middle") == [1, 0, 0, 0, 0]  # the old line is still a line


@pytest.mark.django_db
def test_another_athletes_workouts_are_not_his(owner: Athlete, other_athlete: Athlete) -> None:
    planted(owner, way_of(0), way_of(0))
    planted(other_athlete, *[way_of(0)] * 3)
    assert told(checked("--athlete-id", str(owner.pk)), "Runs", "middle") == [1, 0, 0, 0, 0]
    assert told(checked("--athlete-id", str(other_athlete.pk)), "Runs", "middle") == [1, 1, 0, 0, 3]


@pytest.mark.django_db
def test_nobody_and_nothing(owner: Athlete) -> None:
    text = checked()
    assert "Runs: 0 with a line, 0 of them too small to compare" in text
    with pytest.raises(CommandError, match=r"^route_check: refused: no_such_athlete$"):
        checked("--athlete-id", "999999")
    Athlete.objects.create(email="three@example.invalid")
    with pytest.raises(CommandError, match="athlete_ambiguous"):
        checked()
    Athlete.objects.all().delete()
    with pytest.raises(CommandError, match="no_athlete"):
        checked()


# ------------------------------------------------------------------ it changes nothing


@pytest.mark.django_db
def test_it_writes_nothing_and_asks_the_same_however_many(owner: Athlete) -> None:
    planted(owner, *[way_of(0)] * 3)

    def asked() -> int:
        with CaptureQueriesContext(connection) as queries:
            checked()
        said = [q["sql"] for q in queries.captured_queries]
        assert not [sql for sql in said
                    if sql.startswith(("INSERT", "UPDATE", "DELETE", "SELECT pg_advisory"))]
        return len(said)

    few = asked()
    planted(owner, *[way_of(n) for n in range(8)], first_day=20)
    assert asked() == few


@pytest.mark.django_db(transaction=True)
def test_the_database_itself_would_refuse_a_write(owner: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """On the NAS the reading is the outermost transaction, and read-only. It is over when the comparing
    starts."""
    planted(owner, way_of(0), way_of(0))
    compare, inside = route_check.routes_done_again, []

    def watched(*args: Any, **how: Any) -> Any:
        inside.append(connection.in_atomic_block)
        return compare(*args, **how)

    monkeypatch.setattr(route_check, "routes_done_again", watched)
    checked()
    assert inside == [False] * 18
    monkeypatch.setattr(route_check, "recompute_alive",
                        lambda pk: Athlete.objects.create(email="x@example.invalid"))
    with pytest.raises(CommandError, match=r"^route_check: failed: internal_error \(cause InternalError\)$"):
        checked()


# ------------------------------------------------------------------ nothing private


def private(athlete: Athlete) -> list[str]:
    """Every stored position, as Python prints it and to four decimals."""
    values: set[float] = set()
    for row in ActivityRoute.objects.of(athlete):
        values |= {v for v in (row.south, row.west, row.north, row.east) if v is not None}
        for segment in (row.detail or {}).get("segments", ()):
            values |= {*segment["lat"], *segment["lon"]}
    forms = {repr(v) for v in values} | {f"{v:.4f}" for v in values}
    return sorted(form for form in forms if len(form) >= 7)


@pytest.mark.django_db
def test_nothing_private_is_printed_or_logged(owner: Athlete, other_athlete: Athlete,
                                              caplog: pytest.LogCaptureFixture) -> None:
    def life(athlete: Athlete) -> list[Activity]:
        ways = [*[way_of(0)] * 3, way_of(1), way_of(2)]
        return [*planted(athlete, *ways, origin=(LAT, LON)),
                *planted(athlete, *ways, family="other", sport="generic", first_day=30, origin=(LAT, LON))]

    mine = life(owner)
    ActivityEdit.objects.create(athlete=owner, activity=mine[0], name="PLANTEDNAMEq7")
    with caplog.at_level(logging.DEBUG):
        caplog.clear()
        text = checked("--athlete-id", str(owner.pk))
        logged = caplog.text
    places = private(owner)
    assert len(places) > 100
    assert [place for place in places if place in text + logged] == []
    for secret in ("11.11", "22.33", "PLANTEDNAMEq7", "example.invalid", str(T0.year), *RULES_IN_METRES):
        assert secret not in text + logged
    # Counts and fixed words: no decimal number, no day, no time, no unit, nothing of four digits.
    assert re.findall(r"\d{4}|\d[.,:]\d|\d\s?(?:m|km|%|s|min|h)\b", text) == []
    allowed = {str(n) for n in range(11)}  # a history of ten workouts has no larger count
    assert set(re.findall(r"\d+", text)) <= allowed
    # The same life somewhere else, at another time, prints the same.
    for activity in life(other_athlete):
        Activity.objects.filter(pk=activity.pk).update(start_time=activity.start_time + timedelta(days=400))
    assert checked("--athlete-id", str(other_athlete.pk)) == text


RULES_IN_METRES = [f"{rule.near_m:.0f} m" for rule in RULES]


@pytest.mark.django_db
def test_a_broken_line_is_counted_and_says_no_position(owner: Athlete,
                                                       caplog: pytest.LogCaptureFixture) -> None:
    broken, *_ = planted(owner, *[way_of(0)] * 4, origin=(LAT, LON))
    row = ActivityRoute.objects.get(activity=broken)
    assert row.detail is not None
    row.detail["segments"][0]["lat"][0] = f"no latitude: {LAT}, {LON}"
    row.save()
    with caplog.at_level(logging.DEBUG):
        text = checked()
    assert "Lines that could not be read: 1\n" in text
    assert told(text, "Runs", "middle") == [1, 1, 0, 0, 3]
    said = [r.getMessage() for r in caplog.records if r.name.startswith("trailden_web")]
    assert said == ["route_check: a line was not read (cause EngineError)"]
    for secret in ("11.11", "22.33", "no latitude"):
        assert secret not in text + caplog.text


@pytest.mark.django_db
@pytest.mark.parametrize("where", ["read", "routes_done_again"])
def test_a_failure_leaves_as_a_code_and_a_class_name(owner: Athlete, where: str,
                                                     monkeypatch: pytest.MonkeyPatch,
                                                     caplog: pytest.LogCaptureFixture) -> None:
    planted(owner, way_of(0), way_of(0))

    def failing(*args: object, **how: object) -> None:
        raise ValueError(f"no line through {LAT}, {LON}")

    monkeypatch.setattr(route_check, where, failing)
    with pytest.raises(CommandError) as caught:
        checked()
    assert str(caught.value) == "route_check: failed: internal_error (cause ValueError)"
    assert caught.value.__suppress_context__  # no traceback with the error's own words below it
    assert "11.11" not in caplog.text


def test_the_table_lines_up() -> None:
    """What he pastes: four columns under their names, and the workouts after the bar."""
    head = route_check.line("routes done at least", [f"{n} times" for n in route_check.TIMES], "workouts")
    row = route_check.line("middle, loops joined", [12, 7, 3, 0], 64)
    assert head.index("|") == row.index("|")
    for name, number in (("2 times", "12"), ("10 times", "0")):
        assert head.index(name) + len(name) == row.index(number, 24) + len(number)


