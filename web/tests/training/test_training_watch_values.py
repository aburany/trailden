"""The resting heart rate his watch writes into his files (batch 5): stored with the file by every way in,
read once more from the files of an older release (and nothing else of them touched), made into a suggestion,
and what accepting it changes. Made-up files only, through the real store path, jobs and commands."""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_helpers import ApiClient
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from training_helpers import (
    T0,
    days,
    queued,
    ride,
    run,
    run_jobs,
    store_all,
    store_and_process,
    without_row_ids,
)

from trailden_engine.load import WatchReading
from trailden_engine.readers.fit import RESTING_HR_MAX, RESTING_HR_MIN
from trailden_engine.testing.synth import Leg, Scenario, to_fit
from trailden_web.core.models import Athlete
from trailden_web.training import files, recompute, thresholds, watch_values
from trailden_web.training.codes import ConnectionKind
from trailden_web.training.jobs import RECOMPUTE_LOAD_TASK
from trailden_web.training.models import Activity, ActivityLoad, RawFile

APP = "training"
BEFORE_0017 = (APP, "0016_weight_withings")
NOW = datetime(2026, 3, 18, 12, tzinfo=UTC)  # a Wednesday; its Monday is 16 March, 14 days after T0
EARLY = T0 - days(60)
KEY = "athlete.resting_hr"
WATCH, OTHER_WATCH = 3_210_000_001, 3_210_000_002
Clock = Callable[[datetime], None]


@pytest.fixture(autouse=True)
def _the_clock(clock_at: Clock) -> None:
    clock_at(NOW)


def hike(start: datetime, resting: int | None, *, bpm: int = 120, serial: int = WATCH, **extra: Any) -> bytes:
    """An hour's hike at one heart rate, with what the watch wrote."""
    return to_fit(Scenario((Leg(3600, 1.2, bpm),), "hiking", start=start, serial_number=serial,
                           resting_hr=resting, **extra))


def hikes(resting: list[int], start: datetime = T0) -> list[bytes]:
    """One a day."""
    return [hike(start + days(n), value) for n, value in enumerate(resting)]


def written(athlete: Athlete) -> list[tuple[int | None, bool]]:
    return list(RawFile.objects.of(athlete).order_by("read_start", "id")
                .values_list("fit_resting_hr", "watch_values_read"))


def as_of_an_older_release(athlete: Athlete) -> None:
    RawFile.objects.of(athlete).update(fit_resting_hr=None, watch_values_read=False)


def recomputed(athlete: Athlete) -> str:
    out = io.StringIO()
    call_command("recompute", "--athlete-id", str(athlete.pk), stdout=out)
    return out.getvalue()


def everything_else(athlete: Athlete) -> list[Any]:
    """Every row a page reads, with when it was written: what the light reading must leave alone."""
    words = ("fit_resting_hr", "watch_values_read", "sensor_word", "meter_word")
    raw = [{k: v for k, v in row.items() if k not in words}
           for row in RawFile.objects.of(athlete).order_by("id").values()]
    return [raw, list(Activity.objects.of(athlete).order_by("id").values()),
            list(ActivityLoad.objects.of(athlete).order_by("id").values())]


def offers(api: ApiClient, which: str = "open") -> dict[str, Any]:
    answer = api.get("thresholds/offers", offers=which)
    assert answer.status_code == 200, answer.content
    found: dict[str, Any] = json.loads(answer.content)
    return found


def resting_offer(api: ApiClient) -> dict[str, Any]:
    return next(o for o in offers(api)["items"] if o["key"] == KEY)


# ------------------------------------------------------------------ stored with the file


@pytest.mark.django_db
def test_every_file_keeps_what_the_watch_wrote_and_a_file_without_it_keeps_nothing(athlete: Athlete) -> None:
    store_and_process(athlete, hike(T0, 52), hike(T0 + days(1), None), hike(T0 + days(2), 255),
                      hike(T0 + days(3), 24), run(T0 + days(4), fmt="gpx"), run(T0 + days(5), fmt="tcx"))
    assert written(athlete) == [(52, True), *[(None, True)] * 5]


@pytest.mark.django_db
def test_the_database_takes_only_what_the_engine_can_give(athlete: Athlete) -> None:
    store_and_process(athlete, hike(T0, 52))
    for value in (RESTING_HR_MIN, RESTING_HR_MAX, None):
        RawFile.objects.of(athlete).update(fit_resting_hr=value)
    for value in (RESTING_HR_MIN - 1, RESTING_HR_MAX + 1):
        with pytest.raises(IntegrityError), transaction.atomic():
            RawFile.objects.of(athlete).update(fit_resting_hr=value)
    low, high = thresholds.LIMITS[KEY]
    assert low <= RESTING_HR_MIN < RESTING_HR_MAX <= high  # a suggestion is always a value the page takes


@pytest.mark.django_db(transaction=True)
def test_the_sync_and_an_import_give_it_the_same_way(athlete: Athlete, tmp_path: Path) -> None:
    """One path stores a file, whatever brought it (``store.store_file``, then ``processing``)."""
    store_all(athlete, hike(T0, 51), kind=ConnectionKind.GARMIN_API)
    store_all(athlete, hike(T0 + days(1), 53), kind=ConnectionKind.GARMIN_EXPORT)
    store_all(athlete, hike(T0 + days(2), 54), kind=ConnectionKind.STRAVA_ARCHIVE)
    run_jobs()
    assert written(athlete) == [(51, True), (53, True), (54, True)]


# ------------------------------------------------------------------ files of an older release


@pytest.mark.django_db
def test_files_read_before_are_read_once_more_for_this_alone(athlete: Athlete,
                                                             other_athlete: Athlete) -> None:
    store_and_process(athlete, hike(T0, 52), hike(T0 + days(1), None), run(T0 + days(2), fmt="gpx"))
    store_and_process(other_athlete, hike(T0, 61))
    as_of_an_older_release(athlete)
    as_of_an_older_release(other_athlete)
    before = everything_else(athlete)

    assert recomputed(athlete) == (
        f"athlete {athlete.pk}: activities=0 retried=0 failed=0 errors=none watch_values=2\n")
    assert written(athlete) == [(52, True), (None, True), (None, False)]  # a GPX file is not looked at
    assert everything_else(athlete) == before  # no page's number moved, and none was written again
    assert written(other_athlete) == [(None, False)]

    assert recomputed(athlete) == f"athlete {athlete.pk}: activities=0 retried=0 failed=0 errors=none\n"


@pytest.mark.django_db
def test_a_file_that_is_gone_or_another_one_is_not_asked_for_again(athlete: Athlete, data_dir: Path) -> None:
    store_and_process(athlete, hike(T0, 52), hike(T0 + days(1), 53), hike(T0 + days(2), 54))
    as_of_an_older_release(athlete)
    first, second, _ = RawFile.objects.of(athlete).order_by("id")
    (data_dir / str(first.stored_path)).unlink()
    changed = data_dir / str(second.stored_path)
    changed.chmod(0o600)
    changed.write_bytes(hike(T0 + days(9), 99))
    assert watch_values.read_missing(athlete.pk) == 3
    assert written(athlete) == [(None, True), (None, True), (54, True)]
    assert watch_values.read_missing(athlete.pk) == 0


@pytest.mark.django_db
def test_a_disk_that_cant_be_read_leaves_them_for_the_next_update(athlete: Athlete,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    store_and_process(athlete, *hikes([52, 53, 54]))
    as_of_an_older_release(athlete)
    real, calls = files.read_bytes, []

    def fails_the_second_time(path: str, limit: int) -> bytes:
        calls.append(path)
        if len(calls) == 2:
            raise files.StorageError("storage_failed", OSError(5, "ZZPATHZZ"))
        return real(path, limit)

    monkeypatch.setattr(files, "read_bytes", fails_the_second_time)
    assert watch_values.read_missing(athlete.pk) == 1
    assert written(athlete) == [(52, True), (None, False), (None, False)]
    assert watch_values.state(athlete) is watch_values.FilesRead.UNREAD
    assert watch_values.read_missing(athlete.pk) == 2  # taken up where it was
    assert watch_values.state(athlete) is watch_values.FilesRead.READ


def columns(table: str) -> set[str]:
    with connection.cursor() as cursor:
        return {column.name for column in connection.introspection.get_table_description(cursor, table)}


@pytest.mark.django_db
def test_the_release_before_can_still_store_a_file(athlete: Athlete) -> None:
    """It doesn't know the two columns: the database's own default says "not looked at", so the next update
    reads that file too."""
    store_and_process(athlete, hike(T0, 52))
    known = sorted(columns("training_rawfile") - {"id", "fit_resting_hr", "watch_values_read", "sha256"})
    with connection.cursor() as cursor:
        names = ", ".join(known)
        cursor.execute(f"INSERT INTO training_rawfile ({names}, sha256) SELECT {names}, %s "  # noqa: S608
                       "FROM training_rawfile", ["ab" * 32])
    old = RawFile.objects.of(athlete).get(sha256="ab" * 32)
    assert (old.fit_resting_hr, old.watch_values_read) == (None, False)
    assert list(watch_values.unread(athlete)) == [old]


@pytest.mark.django_db(transaction=True)
def test_migration_0017_goes_back_and_comes_again(data_dir: Path) -> None:
    """Going back drops the two columns and nothing else; up again, the kept files are read for them."""
    from django.db.migrations.executor import MigrationExecutor

    athlete = Athlete.objects.create(email="back@example.invalid")
    store_and_process(athlete, hike(T0, 52))
    before = everything_else(athlete)
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes(APP)
    try:
        MigrationExecutor(connection).migrate([BEFORE_0017])
        assert not {"fit_resting_hr", "watch_values_read"} & columns("training_rawfile")
        old = MigrationExecutor(connection).loader.project_state([BEFORE_0017]).apps
        assert old.get_model(APP, "RawFile").objects.filter(athlete_id=athlete.pk).count() == 1
        MigrationExecutor(connection).migrate(latest)
        assert written(athlete) == [(None, False)]
        assert everything_else(athlete) == before
        assert watch_values.read_missing(athlete.pk) == 1
        assert written(athlete) == [(52, True)]
    finally:
        MigrationExecutor(connection).migrate(latest)


# ------------------------------------------------------------------ what the suggestion is made from


@pytest.mark.django_db
def test_the_readings_are_his_workouts_days_and_watches(athlete: Athlete, other_athlete: Athlete) -> None:
    store_and_process(athlete, hike(T0, 52, utc_offset_s=7200), hike(T0 + days(1), 54, serial=OTHER_WATCH),
                      hike(T0 + days(2), None))
    store_and_process(other_athlete, hike(T0, 70))
    assert watch_values.readings(athlete) == [
        WatchReading(T0, 52.0, 120, str(WATCH)), WatchReading(T0 + days(1), 54.0, None, str(OTHER_WATCH))]


@pytest.mark.django_db
def test_the_suggestion_says_its_days_and_whose_load_it_changes(api: ApiClient, owner: Athlete) -> None:
    """Ten days, five at 50, one at 70 (a bad night), four at 52: in order the fifth and the sixth are 50 and
    52, whose middle is 51. Asked for since the first Monday after them (9 March: 52, less than 5 away)."""
    resting = [50, 52, 50, 70, 52, 50, 52, 50, 52, 50]
    thresholds.type_in(owner, EARLY, {"run.threshold_hr": 160.0, "run.max_hr": 190.0, "ride.ftp": 250.0})
    store_and_process(owner, *hikes(resting), run(T0 - days(3)), ride(T0 - days(2)))
    answer = offers(api)
    assert answer["resting_hr_files"] == "read"
    offer = next(o for o in answer["items"] if o["key"] == KEY)
    assert (offer["value"], offer["in_force"], offer["step_before"]) == (51.0, None, None)
    assert (offer["made_on"], offer["since"], offer["back_dated"]) == ("2026-03-09", "2026-02-27", True)
    assert (offer["basis"], offer["confidence"]) == ("median_watch_resting_hr", "medium")
    assert (offer["warnings"], offer["evidence"], offer["needs"], offer["fits"]) == (["few_days"], [], None,
                                                                                    True)
    assert offer["days"] == [{"day": f"2026-03-{n + 2:02d}", "bpm": float(v)} for n, v in enumerate(resting)]
    # The ten hikes and the run come from heart rate (no pace is set); the ride comes from its power.
    assert offer["reworks"] == [{"sport": "walk_hike", "workouts": 10}, {"sport": "run", "workouts": 1}]
    others = [o for o in answer["items"] if o["key"] != KEY]
    assert all((o["days"], o["reworks"]) == ([], None) for o in others)


@pytest.mark.django_db
def test_only_accepting_it_changes_a_load_and_by_how_much(api: ApiClient, owner: Athlete) -> None:
    """The engine's hand-worked hour at 120 (threshold 160, max 190): 33.23 points with the guess of 60, 36.77
    with 50 (``test_load_resting.py``). The ride with power stays as it is."""
    thresholds.type_in(owner, EARLY, {"run.threshold_hr": 160.0, "run.max_hr": 190.0, "ride.ftp": 250.0})
    store_and_process(owner, *hikes([50] * 3 + [51] * 3 + [49] * 3), ride(T0 - days(2)))

    def points(family: str) -> list[float]:
        return [round(p, 2) for p in ActivityLoad.objects.of(owner).filter(family=family)
                .order_by("activity__start_time").values_list("picked_points", flat=True) if p is not None]

    offer = resting_offer(api)
    ridden = points("ride")
    assert points("walk_hike") == pytest.approx([33.23] * 9, abs=0.05)  # suggested, and nothing moved
    changed = sum(row["workouts"] for row in offer["reworks"])
    before = dict(ActivityLoad.objects.of(owner).values_list("activity_id", "picked_points"))
    answer = api.call("post", "thresholds/accept",
                      {"offers": "open", "accept": [{k: offer[k] for k in ("key", "made_at", "value")}]})
    assert answer.status_code == 200, answer.content
    assert [name for name, _ in queued()] == [RECOMPUTE_LOAD_TASK]
    run_jobs()
    assert offer["value"] == 50.0
    assert points("walk_hike") == pytest.approx([36.77] * 9, abs=0.05)
    assert points("ride") == ridden
    after = dict(ActivityLoad.objects.of(owner).values_list("activity_id", "picked_points"))
    assert sum(before[a] != after[a] for a in after) == changed == 9  # as many as it said
    assert KEY not in {o["key"] for o in offers(api)["items"]}


@pytest.mark.django_db
def test_a_step_of_the_past_names_the_workouts_until_his_next_value(api: ApiClient, owner: Athlete) -> None:
    """Hikes on 2 to 13 March, his own 40 from 12 March on. The step of Monday 9 March (a first value, from
    the first workout on) counts for the ten before that day; the one of the 16th, against his 40, for none
    yet."""
    thresholds.type_in(owner, EARLY, {"run.threshold_hr": 160.0, "run.max_hr": 190.0})
    thresholds.type_in(owner, T0 + days(10) - timedelta(hours=2), {KEY: 40.0})
    store_and_process(owner, *hikes([49, 50, 51] * 4))
    steps = [(o["made_on"], o["in_force"], o["since"], o["reworks"])
             for o in offers(api, "steps")["items"] if o["key"] == KEY]
    assert steps == [("2026-03-09", None, "2026-03-02", [{"sport": "walk_hike", "workouts": 10}]),
                     ("2026-03-16", 40.0, "2026-03-16", [])]


@pytest.mark.django_db
def test_nothing_is_suggested_from_half_of_the_files(api: ApiClient, owner: Athlete) -> None:
    store_and_process(owner, *hikes([50] * 9))
    assert KEY in {o["key"] for o in offers(api)["items"]}
    RawFile.objects.of(owner).filter(read_start__gte=T0 + days(8)).update(watch_values_read=False,
                                                                          fit_resting_hr=None)
    for which in ("open", "steps"):
        answer = offers(api, which)
        assert answer["resting_hr_files"] == "unread"  # nothing reads it now: the next update does
        assert KEY not in {o["key"] for o in answer["items"]}
    call_command("recompute", "--defer", "--athlete-id", str(owner.pk), stdout=io.StringIO())
    assert offers(api)["resting_hr_files"] == "reading"
    run_jobs()
    answer = offers(api)
    assert answer["resting_hr_files"] == "read"
    assert KEY in {o["key"] for o in answer["items"]}


@pytest.mark.django_db
def test_another_athletes_watch_suggests_nothing_and_holds_nothing_up(api: ApiClient, owner: Athlete,
                                                                      other_athlete: Athlete) -> None:
    store_and_process(other_athlete, *hikes([50] * 9))
    as_of_an_older_release(other_athlete)
    call_command("recompute", "--defer", "--athlete-id", str(other_athlete.pk), stdout=io.StringIO())
    assert offers(api) == {"offers": "open", "items": [], "resting_hr_files": "read"}


# ------------------------------------------------------------------ leaks


@pytest.mark.django_db
def test_no_value_day_or_watch_reaches_a_log_or_a_report(api: ApiClient, owner: Athlete,
                                                         caplog: pytest.LogCaptureFixture,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """The numbers 113 to 117 stand for his resting heart rate: no count or time here is one of them, and our
    row ids are left out."""
    caplog.set_level(logging.DEBUG)
    store_and_process(owner, *hikes([113, 114, 115, 116, 117, 115, 113, 114, 115]))
    as_of_an_older_release(owner)
    out = io.StringIO()
    call_command("recompute", stdout=out)
    offer = resting_offer(api)
    assert offer["value"] == 115.0  # it was there to leak
    offers(api, "steps")
    monkeypatch.setattr(files, "read_bytes", lambda *_: (_ for _ in ()).throw(
        files.StorageError("storage_failed", OSError(5, "ZZPATHZZ"))))
    as_of_an_older_release(owner)
    counts = recompute.recompute_stale(owner.pk)
    call_command("status_report", stdout=out)
    reading = watch_values.WatchReading(T0, 115.0, 60, str(WATCH))
    logged = [r.getMessage() for r in caplog.records if r.name != "django.db.backends"]
    text = without_row_ids("\n".join([*logged, out.getvalue(), counts.line(), repr(counts), repr(reading),
                                      str(reading)]))
    assert "watch values: 9 files read, 0 of them refused" in text
    assert "watch values: stopped after 0 files: storage_failed" in text
    markers = ("113", "114", "115", "116", "117", str(WATCH), "2026-03", "ZZPATHZZ", KEY)
    assert [m for m in markers if m in text] == []
