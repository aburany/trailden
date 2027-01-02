"""His word that a workout is no training: ``ActivityEdit.not_training``, the switch that sets it
(``processing.set_not_training``, ``PUT workouts/<id>/not-training``), migration 0018, and **what it means
everywhere**: a history with the workout switched has, in every number of every page, what the same history
without that workout has; switched off again it has every number it had. The merge's and the Garmin sync's
side are in ``test_training_merge.py`` and ``test_training_garmin_sync.py``.

**A new reader of workouts** must be looked at for this: ``test_every_reader_of_workouts_was_looked_at`` fails
until it is in ``READERS`` below, with the rule (``models.is_training``) or the reason it shows them all.

Every value is made up.
"""

from __future__ import annotations

import ast
import json
import logging
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from api_helpers import ApiClient
from django.db import connection
from django.test.utils import CaptureQueriesContext
from test_api_thresholds import hard_rides, offers
from test_api_workout_page import holding_the_lock
from test_training_entered import hand_workout, make
from test_training_records_check import lengths_swim, old_swim
from test_training_records_choice import columns, workout
from training_helpers import (
    ORIGIN,
    T0,
    days,
    fresh_records,
    pool_swim,
    queued,
    ride,
    run,
    run_jobs,
    scratch,
    store_all,
    stored_records,
    strength,
)

import trailden_web
from trailden_engine.load.thresholds import KEY_FTP, KEY_RESTING_HR
from trailden_engine.testing.synth import Leg, Scenario, to_fit
from trailden_web.core.models import Athlete
from trailden_web.training import home_read, processing, recompute, records, records_read, thresholds
from trailden_web.training.codes import RECORDS_LEFT_OUT
from trailden_web.training.days import set_home_zone
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityCurves,
    ActivityEdit,
    ActivityLoad,
    ActivityRoute,
    ActivitySource,
    BestEffort,
    FitnessRecomputeMark,
    MetricSnapshot,
    RawFile,
    RecordsRecomputeMark,
    is_training,
)

APP = "training"
BEFORE_0018 = (APP, "0017_watch_resting_hr")
NOW = T0 + days(17.5)  # a Thursday
Clock = Callable[[datetime], None]


def boat_trip(start: datetime, *, bpm: int = 178, minutes: int = 50) -> bytes:
    """A FIT file of the owner's kind: sport "generic", positions, fast, and here a high heart rate, so that
    it would move every number there is (his real trips move the load through no heart rate at all)."""
    parts = (Leg(600, 6.0, 120), Leg(minutes * 60, 9.0, bpm), Leg(300, 5.0, 110))
    return to_fit(Scenario(parts, "generic", start=start, origin=ORIGIN))


def body(answer: Any, status: int = 200) -> Any:
    assert answer.status_code == status, answer.content[:300]
    return json.loads(answer.content)


def refused_with(answer: Any, status: int, code: str) -> None:
    assert answer.status_code == status, answer.content[:300]
    assert json.loads(answer.content)["code"] == code


# ------------------------------------------------------------------ the column, the rule and migration 0018


@pytest.mark.django_db
def test_a_workout_counts_until_he_says_it_is_no_training(athlete: Athlete) -> None:
    """The rule keeps the workouts without an edit row, and those whose edit says something else. A row
    written without the column (the release before this one, on this database) counts."""
    plain, named, marked, older = (workout(athlete, T0 + days(n)) for n in range(4))
    ActivityEdit.objects.create(athlete=athlete, activity=named, name="Mine")
    ActivityEdit.objects.create(athlete=athlete, activity=marked, not_training=True)
    with connection.cursor() as cursor:
        cursor.execute("INSERT INTO training_activityedit (athlete_id, activity_id, name, sport_override, "
                       "rpe, updated_at) VALUES (%s, %s, 'Old', '', NULL, now())", [athlete.pk, older.pk])
    counted = Activity.objects.of(athlete).filter(is_training()).order_by("pk")
    assert [a.pk for a in counted] == [plain.pk, named.pk, older.pk]
    for a in (plain, marked):
        ActivityLoad.objects.create(athlete=athlete, activity=a, family="other", picked_method="heart_rate",
                                    picked_points=1.0, picked_confidence="low", data={}, engine_version="x")
    rows = ActivityLoad.objects.of(athlete).filter(is_training("activity__"))
    assert [row.activity_id for row in rows] == [plain.pk]


@pytest.mark.django_db(transaction=True)
def test_migration_0018_down_drops_his_marks_and_up_brings_an_empty_column_back() -> None:
    """Going back (``ops/README.md``): the column and his marks go, the edit rows keep the rest."""
    from django.db.migrations.executor import MigrationExecutor

    athlete = Athlete.objects.create(email="back@example.invalid")
    boat = workout(athlete, family="other")
    ActivityEdit.objects.create(athlete=athlete, activity=boat, name="On the water", not_training=True,
                                records_choice=RECORDS_LEFT_OUT)
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes(APP)
    try:
        MigrationExecutor(connection).migrate([BEFORE_0018])
        assert "not_training" not in columns("training_activityedit")
        old = MigrationExecutor(connection).loader.project_state([BEFORE_0018]).apps
        row = old.get_model(APP, "ActivityEdit").objects.get()
        assert (row.activity_id, row.name, row.records_choice) == (boat.pk, "On the water", RECORDS_LEFT_OUT)
        MigrationExecutor(connection).migrate(latest)
        assert ActivityEdit.objects.of(athlete).get().not_training is False
    finally:
        MigrationExecutor(connection).migrate(latest)


# ------------------------------------------------------------------ the switch


def stored(athlete: Athlete, *data: bytes) -> list[Activity]:
    """The files through the real path, and their workouts in the order given."""
    _, outcomes = store_all(athlete, *data)
    run_jobs()
    return [ActivitySource.objects.of(athlete).select_related("activity").get(
        raw_file_id=outcome.raw_file_id).activity for outcome in outcomes]


def marks(athlete: Athlete) -> tuple[date | None, bool]:
    """The first day whose fitness rows wait, and whether the records do."""
    found = FitnessRecomputeMark.objects.of(athlete).first()
    return found.since if found else None, RecordsRecomputeMark.objects.of(athlete).exists()


def derived(athlete: Athlete) -> dict[str, list[Any]]:
    return {model.__name__: list(model.objects.of(athlete).order_by("pk").values_list("pk", "computed_at"))
            for model in (ActivityCurves, ActivityLoad, ActivityRoute, BestEffort)}


@pytest.mark.django_db
def test_the_switch_marks_its_own_day_and_the_records_and_works_nothing_out(athlete: Athlete,
                                                                            data_dir: Path) -> None:
    """Both ways: his word, the fitness rows from the workout's own day, the records. No rederive (its streams
    are gone here), and no row of a workout is written. The same again writes nothing."""
    _, boat, _ = stored(athlete, run(T0), boat_trip(T0 + days(3)), run(T0 + days(5)))
    (data_dir / boat.streams_path).unlink()
    before = derived(athlete)
    for word in (True, False):
        assert marks(athlete) == (None, False)
        assert processing.set_not_training(athlete.pk, boat.pk, word) is True
        assert ActivityEdit.objects.of(athlete).get().not_training is word
        assert marks(athlete) == ((T0 + days(3)).date(), True)
        assert sorted(name.rsplit(".", 1)[-1] for name, _ in queued()) == ["recompute_fitness",
                                                                          "recompute_records"]
        assert derived(athlete) == before
        run_jobs()
        stamp = ActivityEdit.objects.of(athlete).get().updated_at
        assert processing.set_not_training(athlete.pk, boat.pk, word) is False
        assert ActivityEdit.objects.of(athlete).get().updated_at == stamp
        assert queued() == []


@pytest.mark.django_db
def test_it_counts_makes_no_edit_row(athlete: Athlete) -> None:
    (one,) = stored(athlete, run(T0))
    assert processing.set_not_training(athlete.pk, one.pk, False) is False
    assert not ActivityEdit.objects.exists()
    assert marks(athlete) == (None, False)


@pytest.mark.django_db
def test_a_workout_entered_by_hand_can_be_no_training(athlete: Athlete) -> None:
    """It has a load, and is in the streaks and totals; never in a record, so the records are not marked."""
    (made,) = make(athlete, hand_workout())
    run_jobs()
    assert MetricSnapshot.objects.of(athlete).exists()
    assert processing.set_not_training(athlete.pk, made.pk, True) is True
    assert marks(athlete)[0] is not None
    assert marks(athlete)[1] is False
    run_jobs()
    assert not MetricSnapshot.objects.of(athlete).exists()


@pytest.mark.django_db
def test_the_switch_is_the_athletes_own(athlete: Athlete, other_athlete: Athlete) -> None:
    (one,) = stored(athlete, run(T0))
    assert processing.set_not_training(other_athlete.pk, one.pk, True) is None
    assert processing.set_not_training(athlete.pk, one.pk + 1000, True) is None
    for wrong in (1, "true", None):
        with pytest.raises(TypeError):
            processing.set_not_training(athlete.pk, one.pk, wrong)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        processing.set_not_training(athlete.pk, str(one.pk), True)  # type: ignore[arg-type]
    assert not ActivityEdit.objects.exists()
    assert marks(athlete) == (None, False)


@pytest.mark.django_db
def test_his_other_edits_and_the_switch_keep_each_other(athlete: Athlete) -> None:
    """The form (name, sport, rating) and his word on the records leave the mark as it is, and the mark leaves
    them; the form's "nothing" is stored too."""
    (one,) = stored(athlete, boat_trip(T0))
    processing.set_records_choice(athlete.pk, one.pk, RECORDS_LEFT_OUT)
    processing.save_edit(one, name="On the water", sport_override="", rpe=3.0)
    processing.set_not_training(athlete.pk, one.pk, True)
    edit = ActivityEdit.objects.of(athlete).get()
    assert (edit.name, edit.rpe, edit.records_choice, edit.not_training) == (
        "On the water", 3.0, RECORDS_LEFT_OUT, True)
    assert processing.edit_workout(athlete.pk, one.pk, name="", sport_override="walk_hike", rpe=None)
    processing.set_records_choice(athlete.pk, one.pk, "")
    edit.refresh_from_db()
    assert (edit.name, edit.sport_override, edit.rpe, edit.records_choice, edit.not_training) == (
        "", "walk_hike", None, "", True)


# ------------------------------------------------------------------ PUT workouts/<id>/not-training


@pytest.mark.django_db
def test_the_endpoint_stores_it_and_the_page_shows_it(api: ApiClient, owner: Athlete,
                                                      clock_at: Clock) -> None:
    clock_at(NOW)
    (boat,) = stored(owner, boat_trip(T0))
    before = body(api.get(f"workouts/{boat.pk}"))
    assert before["workout"]["not_training"] is False
    assert before["workout"]["load_points"] > 0
    assert body(api.put(f"workouts/{boat.pk}/not-training", {"not_training": True})) == {
        "workout_id": boat.pk, "not_training": True, "pending": True}
    found = body(api.get(f"workouts/{boat.pk}"))
    assert (found["workout"]["not_training"], found["workout"]["pending"]) == (True, False)
    assert (found["workout"]["load_points"], found["load_method"], found["load_confidence"]) == (None,) * 3
    for key in ("distance_m", "moving_s", "climb_m", "avg_speed_mps", "sport", "name"):
        assert found["workout"][key] == before["workout"][key]  # it is still on its page, whole
    run_jobs()
    again = body(api.put(f"workouts/{boat.pk}/not-training", {"not_training": True}))
    assert again["pending"] is False
    assert body(api.get(f"workouts/{boat.pk}"))["records"] == []
    (listed,) = body(api.get("workouts"))["items"]
    assert (listed["not_training"], listed["load_points"], listed["distance_m"]) == (
        True, None, before["workout"]["distance_m"])
    assert body(api.put(f"workouts/{boat.pk}/not-training", {"not_training": False}))["pending"] is True
    run_jobs()
    assert body(api.get(f"workouts/{boat.pk}")) == before


@pytest.mark.django_db
@pytest.mark.parametrize("sent", [{}, {"not_training": 1}, {"not_training": "true"}, {"not_training": None},
                                  {"not_training": True, "name": "MARKER"}, [True], None])
def test_only_yes_or_no_is_taken(api: ApiClient, owner: Athlete, sent: Any,
                                 caplog: pytest.LogCaptureFixture) -> None:
    (one,) = stored(owner, run(T0))
    answer = api.put(f"workouts/{one.pk}/not-training", sent)
    refused_with(answer, 422, "invalid_request")
    assert b"MARKER" not in answer.content
    assert "MARKER" not in caplog.text
    assert not ActivityEdit.objects.exists()


@pytest.mark.django_db
def test_another_athletes_workout_is_a_404(api: ApiClient, owner: Athlete, other_athlete: Athlete) -> None:
    (theirs,) = stored(other_athlete, run(T0))
    for pk in (theirs.pk, 987654321):
        refused_with(api.put(f"workouts/{pk}/not-training", {"not_training": True}), 404, "not_found")
    assert not ActivityEdit.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_it_waits_a_few_seconds_for_the_lock_then_says_busy(api: ApiClient, owner: Athlete,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(processing, "EDIT_LOCK_WAIT_S", 0.2)
    one = workout(owner)
    with holding_the_lock(owner):
        refused_with(api.put(f"workouts/{one.pk}/not-training", {"not_training": True}), 409, "busy")
    assert not ActivityEdit.objects.exists()


@pytest.mark.django_db
def test_no_id_name_or_value_reaches_a_log(api: ApiClient, owner: Athlete, clock_at: Clock,
                                           caplog: pytest.LogCaptureFixture) -> None:
    clock_at(NOW)
    (boat,) = stored(owner, boat_trip(T0))
    processing.save_edit(boat, name="MARKER trip", sport_override="", rpe=None)
    run_jobs()
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="trailden_web"):
        api.put(f"workouts/{boat.pk}/not-training", {"not_training": True})
        run_jobs()
    said = [r.getMessage() for r in caplog.records if r.name.startswith("trailden_web")]
    assert said  # the jobs say their counts
    assert not [line for line in said
                for marker in ("MARKER", "2026-03", f"activity {boat.pk}", "not_training") if marker in line]


# ------------------------------------------------------------------ in every number: as if it weren't there


FITNESS_SCOPES = ("all", "sport:ride", "sport:run", "sport:swim", "sport:other")


def numbers(api: ApiClient, dropped: frozenset[int]) -> dict[str, Any]:
    """Every number of every page, as the API gives them. What lists workouts leaves out ``dropped`` here (the
    switched ones: shown, marked), and the count of the marked ones."""
    out: dict[str, Any] = {}

    def ask(path: str, **params: Any) -> Any:
        found = body(api.get(path, **params))
        out[f"{path} {sorted(params.items())}"] = found
        return found

    for scope in FITNESS_SCOPES:
        ask("fitness", first="2026-02-20", last="2026-03-19", scope=scope)
        for day in (1, 4, 9, 14, 17):
            ask("fitness/day", day=(T0 + days(day)).date().isoformat(), scope=scope)
    for sport in ("ride", "run", "swim", "other", "walk_hike"):
        ask("records", sport=sport)
        ask("records", sport=sport, year=2026)
    for path in ("records/check", "records/milestones", "streaks", "thresholds"):
        ask(path)
    for period in ("week", "month", "year"):
        for scope in ("all", "sport:other", "sport:run"):
            ask("totals", period=period, scope=scope)
    for which in ("open", "steps"):
        ask("thresholds/offers", offers=which)
    ask("records/new")["records"].clear()  # found when: not a number of the history
    for month in ("2026-02", "2026-03"):
        for week in ask("calendar", month=month)["weeks"]:
            week["totals"].pop("not_training")
            for day in week["days"]:
                day["workouts"] = [w for w in day["workouts"] if w["id"] not in dropped]
    home = ask("home")
    for part in (home["week"], *home["days"]):
        part.pop("not_training")
    home["latest"] = [w for w in home["latest"] if w["id"] not in dropped][:home_read.LATEST - len(dropped)]
    return out


def differences(one: Any, two: Any, at: str = "") -> list[str]:
    """Where two answers differ, with both values (all made up)."""
    if isinstance(one, dict) and isinstance(two, dict) and one.keys() == two.keys():
        return [line for key in one for line in differences(one[key], two[key], f"{at}.{key}")]
    if isinstance(one, list) and isinstance(two, list) and len(one) == len(two):
        return [line for i, pair in enumerate(zip(one, two, strict=True))
                for line in differences(*pair, f"{at}[{i}]")]
    return [] if one == two else [f"{at}: {one} / {two}"]


@pytest.fixture
def season(owner: Athlete, clock_at: Clock) -> dict[str, Activity]:
    clock_at(NOW)
    names = ("swim", "ride", "boat", "run", "gym", "long", "hard", "again", "last")
    files = (pool_swim(T0), ride(T0 + days(1), hard_watts=290), boat_trip(T0 + days(4), minutes=80),
             run(T0 + days(5)), strength(T0 + days(7)), ride(T0 + days(8), minutes=70),
             run(T0 + days(9), minutes=40), pool_swim(T0 + days(14)), boat_trip(T0 + days(16), bpm=165))
    thresholds.type_in(owner, T0 - days(30), {KEY_FTP: 220.0, KEY_RESTING_HR: 50.0})
    found = dict(zip(names, stored(owner, *files), strict=True))
    (found["hand"],) = make(owner, hand_workout(start=T0 + days(11)))
    processing.save_edit(found["run"], name="Mine", sport_override="", rpe=6.0)  # one with an edit of its own
    run_jobs()
    return found


def from_scratch(athlete: Athlete) -> None:
    """The fitness rows and records worked out from nothing, over what is stored now."""
    MetricSnapshot.objects.of(athlete).delete()
    Achievement.objects.of(athlete).delete()
    recompute.recompute_stale(athlete.pk)
    run_jobs()


@pytest.mark.django_db
@pytest.mark.parametrize("switched", [("boat",), ("swim",), ("last",), ("hand",), ("long", "run"),
                                      ("swim", "boat", "last", "hand")], ids="-".join)
def test_switched_it_is_the_history_without_it_and_switched_off_the_history_as_it_was(
        api: ApiClient, owner: Athlete, season: dict[str, Activity], switched: tuple[str, ...]) -> None:
    """**The whole promise.** Everything the pages answer, before; switched (only the marks' jobs run);
    switched off again; and with the workouts deleted and everything worked out from scratch."""
    ids = frozenset(season[name].pk for name in switched)
    before, before_without = numbers(api, frozenset()), numbers(api, ids)
    for pk in ids:
        assert body(api.put(f"workouts/{pk}/not-training", {"not_training": True}))["not_training"] is True
    run_jobs()
    on = numbers(api, ids)
    changed = {key for key in on if on[key] != before_without[key]}
    assert {key.split()[0] for key in changed} >= {"fitness", "fitness/day", "calendar", "home", "totals"}
    for pk in ids:
        api.put(f"workouts/{pk}/not-training", {"not_training": False})
    run_jobs()
    off = numbers(api, frozenset())
    assert differences(off, before) == []
    files_of_them = ActivitySource.objects.of(owner).filter(activity_id__in=ids)
    raw = list(files_of_them.values_list("raw_file_id", flat=True))
    Activity.objects.of(owner).filter(pk__in=ids).delete()
    RawFile.objects.of(owner).filter(pk__in=raw).delete()  # else read again
    from_scratch(owner)
    without = numbers(api, ids)
    assert differences(on, without) == []


@pytest.mark.django_db
def test_its_own_rows_are_kept_up_to_date_while_it_is_switched(owner: Athlete,
                                                               season: dict[str, Activity]) -> None:
    """A threshold, a sport and the home zone changed while it is off the numbers: switched back, every number
    is what a history that was never switched has."""
    boat = season["boat"]
    processing.set_not_training(owner.pk, boat.pk, True)
    run_jobs()
    old = ActivityLoad.objects.of(owner).get(activity=boat).picked_points
    thresholds.set_values(owner, {KEY_RESTING_HR: 60.0}, None, now=NOW)
    run_jobs()
    processing.save_edit(boat, name="", sport_override="ride", rpe=9.0)
    set_home_zone(owner, "Asia/Tokyo")
    run_jobs()
    assert ActivityLoad.objects.of(owner).get(activity=boat).picked_points != old
    assert boat.pk not in {entry.ref for entry in stored_records(owner)}
    processing.set_not_training(owner.pk, boat.pk, False)
    run_jobs()
    rows = MetricSnapshot.objects.of(owner).order_by("date", "scope", "key")
    assert [(r.date, r.scope, r.key, r.value) for r in rows] == [
        (r.date, r.scope, r.key, r.value) for r in scratch(owner)]
    assert stored_records(owner) == fresh_records(owner)


@pytest.mark.django_db
def test_a_history_of_switched_workouts_only_is_not_worked_out_at_every_update(owner: Athlete) -> None:
    """Nothing counts, so there are no fitness rows and no records, and the update's checks leave it at
    that."""
    boats = stored(owner, boat_trip(T0), boat_trip(T0 + days(1)))
    for boat in boats:
        processing.set_not_training(owner.pk, boat.pk, True)
    run_jobs()
    assert not MetricSnapshot.objects.of(owner).exists()
    Achievement.objects.of(owner).delete()
    recompute.recompute_stale(owner.pk)
    assert queued() == []
    assert records.mark_if_outdated(owner.pk) is False


@pytest.mark.django_db
def test_the_same_file_again_and_an_update_leave_his_word(owner: Athlete) -> None:
    """The file imported again, and every raw file read again (an engine update)."""
    trip = boat_trip(T0)
    (boat,) = stored(owner, trip)
    processing.set_not_training(owner.pk, boat.pk, True)
    run_jobs()
    store_all(owner, trip)
    recompute.recompute_stale(owner.pk, everything=True)
    run_jobs()
    edit = ActivityEdit.objects.of(owner).get()
    assert (edit.activity_id, edit.not_training) == (Activity.objects.of(owner).get().pk, True)
    assert not MetricSnapshot.objects.of(owner).exists()
    assert stored_records(owner) == []


@pytest.mark.django_db
def test_the_check_of_the_records_drops_it_at_once(owner: Athlete) -> None:
    """While the records wait for their job the entries still name it: it is in neither list already."""
    first, quick = stored(owner, lengths_swim(T0), old_swim(T0 + days(1), 1.6, 300))
    assert quick.pk in {s.activity_id for s in records_read.records_check(owner).suspects}
    processing.set_not_training(owner.pk, quick.pk, True)
    check = records_read.records_check(owner)
    assert check.freshness.pending
    assert quick.pk not in {s.activity_id for s in check.suspects}
    assert check.left_out == ()
    run_jobs()
    assert first.pk in {row.activity_id for row in Achievement.objects.of(owner).filter(retired_at=None)}


@pytest.mark.django_db
def test_hard_rides_that_are_no_training_make_no_suggestion(api: ApiClient, owner: Athlete,
                                                            clock_at: Clock) -> None:
    """Three hard rides suggest an FTP and a max heart rate; marked, neither is suggested; taken back, both
    are, as they were."""
    clock_at(NOW)
    thresholds.type_in(owner, T0 - days(30), {KEY_FTP: 250.0})
    hard_rides(owner)

    before = offers(api)
    assert {"ride.ftp", "ride.max_hr"} <= set(before)
    hard = list(Activity.objects.of(owner).filter(start_time__gte=T0).values_list("pk", flat=True))
    for pk in hard:
        processing.set_not_training(owner.pk, pk, True)
    run_jobs()
    assert not {"ride.ftp", "ride.max_hr"} & set(offers(api))
    for pk in hard:
        processing.set_not_training(owner.pk, pk, False)
    run_jobs()
    assert offers(api) == before


@pytest.mark.django_db
def test_the_week_says_how_many_it_does_not_count(api: ApiClient, owner: Athlete,
                                                  season: dict[str, Activity]) -> None:
    """The calendar's day lists it and its week's sums don't hold it: the week says so. Home's too, and its
    latest workouts show it, marked."""
    last = season["last"]
    api.put(f"workouts/{last.pk}/not-training", {"not_training": True})
    run_jobs()
    weeks = {week["start"]: week for week in body(api.get("calendar", month="2026-03"))["weeks"]}
    week = weeks[(T0 + days(14)).date().isoformat()]
    shown = [w for day in week["days"] for w in day["workouts"]]
    assert {w["id"]: w["not_training"] for w in shown} == {season["again"].pk: False, last.pk: True}
    assert (week["totals"]["workouts"], week["totals"]["not_training"]) == (1, 1)
    assert week["totals"]["distance_m"] == next(w["distance_m"] for w in shown if not w["not_training"])
    home = body(api.get("home"))
    assert (home["week"]["workouts"], home["week"]["not_training"]) == (1, 1)
    days_of = {day["day"]: (day["workouts"], day["counts"], day["not_training"]) for day in home["days"]}
    assert days_of[(T0 + days(16)).date().isoformat()] == (0, False, 1)
    assert days_of[(T0 + days(14)).date().isoformat()] == (1, True, 0)
    assert home["latest"][0]["id"] == last.pk
    assert home["latest"][0]["not_training"] is True


@pytest.mark.django_db
def test_the_mark_costs_no_query_more(api: ApiClient, owner: Athlete, season: dict[str, Activity]) -> None:
    """The rule is part of each reader's own query. The switch reads and writes none of its rows."""
    paths = ("home", "calendar", "workouts", "fitness?first=2026-03-01&last=2026-03-19",
             "records?sport=ride", "records/check", "records/milestones", "streaks",
             "totals?period=month", "thresholds", "thresholds/offers?offers=open",
             f"workouts/{season['boat'].pk}")

    def counts() -> dict[str, int]:
        out = {}
        for path in paths:
            with CaptureQueriesContext(connection) as found:
                body(api.get(path))
            out[path] = len(found)
        return out

    before = counts()
    api.token()
    with CaptureQueriesContext(connection) as switching:
        api.put(f"workouts/{season['boat'].pk}/not-training", {"not_training": True})
    said = [q["sql"] for q in switching.captured_queries if "SAVEPOINT" not in q["sql"]]
    assert len(said) == 22  # his row, two marks and two jobs under the lock; no workout's rows
    own_rows = ("activityload", "activitycurves", "activityroute", "besteffort")
    assert not [sql for sql in said for table in own_rows
                if sql.startswith(("INSERT", "UPDATE", "DELETE")) and f'"training_{table}"' in sql]
    run_jobs()
    after = counts()
    assert {path: n for path, n in after.items() if n > before[path]} == {}


# ------------------------------------------------------------------ the readers: none forgotten

RULE = "leaves them out: is_training"
MARKED = "shows every workout, each with its mark: "
ALL = "every workout, marked or not: "
ONE = "one workout, his to look at or change: "
ROWS = "keeps every workout's rows whole and up to date, so taking the mark away needs none made: "

# Every function that reads a watched model or a list of workouts (``activities_read``): does it leave out the
# ones marked "Not training"? A reader that makes a load, fitness, record, streak, total or suggestion must.
READERS: dict[str, str] = {
    "training/fitness.counted_loads": RULE,  # load_rows: fitness, a day explained; thresholds_read
    "training/records.ranked_rows": RULE,  # stored_items: the records, and what marks them
    "training/records_read._counted_rows": RULE,  # streaks, totals, milestones
    "training/thresholds.stored_curves": RULE,  # both lists of suggestions
    "training/thresholds._span": RULE,  # from when "all my past workouts" counts
    "training/thresholds_read._workouts_of": RULE,  # the workouts a suggestion rests on
    "training/activities_read.first_day": RULE,  # Home: how many weeks the usual one is of
    "training/activities_read.latest_of_each_sport": RULE,  # Home's cards: which sports there are, the newest
    "training/home_cards._years": RULE,  # Home's cards: this year and last year of a sport
    "training/progress._counted": RULE,  # the page Progress: the answers, and whether they are of now
    "training/progress_read.progress": RULE,  # whether there is a workout to wait for
    "training/progress_read._workouts": RULE,  # the workouts a comparison rests on
    "training/progress_check.check": ALL + "counts, the marked ones apart",
    "training/route_check.read": RULE,  # the routes done again; it counts the marked ones apart
    "training/progress.store": ROWS + "written here",
    "training/progress._write": ROWS + "written here",
    "training/progress._bring_up": ROWS + "when its curves were made",
    "training/progress.unread": ROWS + "which files are still to be read",
    "training/calendar_read.month_grid": MARKED + "week_totals leaves them out and counts them apart",
    "training/home_read.home": MARKED + "the latest; its week, squares, usual week and cards leave them out",
    "training/home_read._record_workouts": ALL + "the workouts of stored records, which hold none of them",
    "api/workouts.workouts": MARKED + "the list",
    "training/health_page._activity": "leaves them out itself, by the mark each has",  # test_api_health
    "training/activities_read._rows": MARKED + "the reader of every list; the load is None",
    "training/activities_read._years": ALL + "the years the list can be asked for",
    "training/activities_read.overview": ALL + "how long the list is, its first and last day",
    "training/activities_read.last_day": ALL + "Health: up to which day the app knows of training",
    "training/activities_read.page": ALL + "the list, its sports and its search by name",
    "training/activities_read.detail": ONE + "the load is None",
    "training/changes_read.seen": ALL + "only whether a row changed: a page then asks again",
    "training/display_read.route": ONE + "its line",
    "training/display_read.chart": ONE + "its charts",
    "training/display_read._outdoor_lines": ALL + "the heatmap: where he has been",
    "training/display_read._flags": ALL + "the heatmap's missing lines",
    "training/display_read._flags_of_days": ALL + "the heatmap's missing lines",
    "training/explored_read._counted": RULE,  # the squares he has been in, for every page
    "training/explored_read.ladder": "the days of the workouts that ``_counted`` gave it",
    "training/explored_read._without_line": ROWS + "which have no line yet",
    "training/explored.unfilled": ROWS + "the squares of a stored line, before anything counts them",
    "training/explored.fill": ROWS + "written here",
    "training/records_read.records_check": ALL + "the entries it lists; it skips the marked ones itself",
    "training/records_read._left_out": ALL + "the ones he left out, never a marked one",
    "training/records_read.records_since": ALL + "the efforts of stored records, which hold none of them",
    "training/swim_check._find_swims": ALL + "counts; a marked one is out of the best times",
    "training/swim_check._record": ALL + "the workouts of stored records, which hold none of them",
    "training/freshness_read.freshness": ROWS + "which are missing or old",
    "training/records_read.freshness": ROWS + "which are missing or old",
    "training/recompute.mark_from": ROWS + "their load after a changed threshold",
    "training/recompute._recompute_part": ROWS + "their load after a changed threshold",
    "training/recompute.recompute_load_since": ROWS + "their load after a changed threshold",
    "training/recompute.stale_raw_files": ROWS + "an update",
    "training/recompute.stale_entered": ROWS + "an update",
    "training/recompute.recompute_entered": ROWS + "an update",
    "training/recompute.athletes_with_data": ROWS + "an update",
    "training/processing.derive": ROWS + "written here",
    "training/processing.derive_entered": ROWS + "written here",
    "training/records.store_efforts": ROWS + "written here",
    "training/records.store_entered": ROWS + "written here",
    "training/routes.store_route": ROWS + "written here",
    "training/processing._process": ROWS + "a file's own workout",
    "training/processing._refused_where_none_reads": ROWS + "a file's own workout",
    "training/entered.create": ROWS + "written here",
    "training/processing.save_edit": ONE + "the form",
    "training/processing.edit_workout": ONE + "the form",
    "training/processing.set_records_choice": ONE + "the switch",
    "training/processing.set_not_training": ONE + "the switch",
    "training/merge_entered.keep_entered": ALL + "whose copies are one workout",
    "training/merge_store.absorb": ALL + "whose copies are one workout",
    "training/garmin_sync._newest_known": ALL + "from when Garmin is asked",
    "training/management/commands/made_up_athlete.Command": ALL + "finds the made-up trip to mark",
    "training/management/commands/import_both.after_the_jobs": ALL + "how many are stored",
    "training/management/commands/sweep_files.referenced": ALL + "whose files are kept",
    "training/management/commands/sweep_files.named": ALL + "whose files are kept",
}
WATCHED = {"Activity", "ActivityLoad", "BestEffort", "ActivityCurves", "ActivityRoute", "ActivityProgress"}
LISTS = {"page", "between", "latest", "some"}  # of activities_read


def _watched(part: ast.AST) -> bool:
    """``<Model>.objects`` of a watched model, or a list of ``activities_read``."""
    if not isinstance(part, ast.Attribute) or not isinstance(part.value, ast.Name):
        return False
    return ((part.attr == "objects" and part.value.id in WATCHED)
            or (part.attr in LISTS and part.value.id == "activities_read"))


def _reads(tree: ast.Module) -> dict[str, bool]:
    """Each function of a module (a class with its methods is one) that reads workouts, and whether it asks
    the rule. "": outside any function."""
    found: dict[str, bool] = {}
    for node in tree.body:
        parts = list(ast.walk(node))
        if any(_watched(part) for part in parts):
            name = node.name if isinstance(node, ast.FunctionDef | ast.ClassDef) else ""
            found[name] = any(isinstance(part, ast.Name) and part.id == "is_training" for part in parts)
    return found


def test_every_reader_of_workouts_was_looked_at() -> None:
    root = Path(trailden_web.__file__).parent
    found = {}
    for path in sorted(root.rglob("*.py")):
        if "migrations" in path.parts:
            continue
        for name, asks in _reads(ast.parse(path.read_text())).items():
            found[f"{path.relative_to(root).with_suffix('').as_posix()}.{name}"] = asks
    new = sorted(set(found) - set(READERS))
    assert new == [], "a new reader of workouts: does it leave out the ones marked Not training? (READERS)"
    assert sorted(set(READERS) - set(found)) == [], "readers that are gone"
    assert {name for name, asks in found.items() if asks} == {
        name for name, why in READERS.items() if why == RULE}


def test_a_new_reader_is_found() -> None:
    """The test above, tried: a forgotten reader, by a model and by a list, and one that asks the rule."""
    source = """
def longest(athlete): return Activity.objects.of(athlete).first()
def busiest(athlete): return sum(w.moving_s for w in activities_read.between(athlete, a, b))
def right(athlete): return BestEffort.objects.of(athlete).filter(is_training("activity__"))
def other(athlete): return Athlete.objects.get(pk=athlete)
"""
    assert _reads(ast.parse(source)) == {"longest": False, "busiest": False, "right": True}
