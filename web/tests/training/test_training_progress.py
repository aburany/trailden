"""What the page "Progress" is made from (``training.progress``): the row of every workout, the one read of
the files an older release stored, the answers the worker keeps, migration 0019. The rule everywhere: what is
stored is what the engine says of the same files, however it came about. Every value is made up."""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from django.core.management import call_command
from django.db import connection, transaction
from test_training_entered import hand_workout, make
from test_training_merge import GARMIN, STRAVA, keep, late_twin, twin
from training_helpers import (
    T0,
    days,
    fresh_markers,
    plant_markers,
    queued,
    run,
    run_jobs,
    store_and_process,
    without_row_ids,
)

from trailden_engine.model import SWIM_STROKES
from trailden_engine.progress import ActivityMarkers, SportAnswer, backtest, follow
from trailden_engine.testing.lives import make_life
from trailden_engine.testing.synth import Leg, Scenario, pool_lengths, to_fit, to_gpx
from trailden_web import lost_jobs
from trailden_web.core.models import Athlete
from trailden_web.training import (
    files,
    jobs,
    processing,
    progress,
    recompute,
    streams,
    watch_values,
)
from trailden_web.training.days import set_home_zone
from trailden_web.training.models import (
    Activity,
    ActivityCurves,
    ActivityLoad,
    ActivityProgress,
    ActivitySource,
    BestEffort,
    ProgressAnswers,
    RawFile,
    SourceRecord,
)

APP = "training"
BEFORE_0019 = (APP, "0018_not_training")
SERIAL, METER = 3_210_000_123, 987_654_321
NOW = datetime(2026, 12, 31, 9, tzinfo=UTC)  # a Thursday; its Monday is 28 December
MONDAY = datetime(2026, 12, 28, tzinfo=ZoneInfo("Europe/Budapest"))
Clock = Callable[[datetime], None]


def swim(start: datetime, *, stroke: str | None = "freestyle", seconds: int = 30, count: int = 40,
         **extra: Any) -> bytes:
    """A pool swim of a kilometre, each length named."""
    return to_fit(Scenario(pool_lengths(count, 25.0, seconds, rest_every=8, rest_s=20), "swimming",
                           "lap_swimming", start=start, origin=None, start_altitude_m=None, lengths=True,
                           pool_length_m=25.0, device_distance=False, device_speed=False, stroke=stroke,
                           serial_number=SERIAL, hr_from="wrist", **extra))


def power_ride(start: datetime, **extra: Any) -> bytes:
    """Forty steady minutes with a power meter and a strap."""
    return to_fit(Scenario((Leg(2400, 8.0, 140, power=190, cadence=85),), "cycling", start=start,
                           serial_number=SERIAL, hr_from="strap", meter_serial=METER, **extra))


def climb(start: datetime) -> bytes:
    """An hour's walk uphill at one heart rate."""
    return to_fit(Scenario((Leg(600, 1.2, 105), Leg(3600, 0.9, 130, climb_m=430.0)), "hiking", start=start,
                           serial_number=SERIAL, resting_hr=52))


def rows(athlete: Athlete) -> dict[int, dict[str, Any]]:
    return dict(ActivityProgress.objects.of(athlete).values_list("activity_id", "data"))


def from_nothing(athlete: Athlete) -> dict[int, dict[str, Any]]:
    return {activity.pk: fresh_markers(athlete, activity)
            for activity in Activity.objects.of(athlete).filter(has_file=True)}


def as_of_an_older_release(athlete: Athlete) -> None:
    """The database and the streams as the release before this one left them: no rows, no words, no stroke."""
    ActivityProgress.objects.of(athlete).delete()
    ProgressAnswers.objects.of(athlete).delete()
    RawFile.objects.of(athlete).update(sensor_word="", meter_word="")
    for path in Activity.objects.of(athlete).filter(has_file=True).values_list("streams_path", flat=True):
        forget_the_strokes(files.absolute(path))


def forget_the_strokes(path: Path) -> None:
    with np.load(path) as npz:
        arrays = dict(npz)
    if "pool_lengths" in arrays:
        arrays["pool_lengths"] = arrays["pool_lengths"][:, :4]
        path.chmod(0o600)
        np.savez_compressed(path, **arrays)


def everything_else(athlete: Athlete) -> list[Any]:
    """The rows of every other page, with when they were written."""
    return [list(model.objects.of(athlete).order_by("id").values())
            for model in (Activity, ActivityCurves, ActivityLoad, BestEffort)]


def recomputed(athlete: Athlete) -> str:
    out = io.StringIO()
    call_command("recompute", "--athlete-id", str(athlete.pk), stdout=out)
    return out.getvalue().split("errors=")[1].strip()


# ------------------------------------------------------------------ the row of a workout


@pytest.mark.django_db
def test_every_workout_with_a_file_keeps_what_the_engine_says_of_it(athlete: Athlete) -> None:
    store_and_process(athlete, swim(T0), power_ride(T0 + days(1)), climb(T0 + days(2)),
                      run(T0 + days(3), fmt="gpx"), run(T0 + days(4)))
    made = rows(athlete)
    assert made == from_nothing(athlete)
    assert len(made) == 5
    kinds = sorted(m["kind"] for data in made.values() for m in data["markers"])
    assert kinds[:3] == ["hike_climb_hr", "ride_power_hr", "swim_pace"]
    groups = {m["group"] for data in made.values() for m in data["markers"] if m["kind"] == "swim_pace"}
    assert groups == {"25.00|freestyle"}
    words = set(RawFile.objects.of(athlete).values_list("sensor_word", flat=True))
    assert "" not in words
    assert sum(word.endswith("?") for word in words) >= 1  # the GPX file names no watch
    assert [bool(w) for w in RawFile.objects.of(athlete).order_by("read_start")
            .values_list("meter_word", flat=True)] == [False, True, False, False, False]


@pytest.mark.django_db
def test_the_strokes_are_kept_and_files_without_them_are_read_as_before(athlete: Athlete) -> None:
    assert set(streams.STROKE_ORDER) == set(SWIM_STROKES)  # a new word of the engine goes to the end
    assert streams.STROKE_ORDER[:9] == ("freestyle", "backstroke", "breaststroke", "butterfly", "drill",
                                        "mixed", "im", "im_by_round", "rimo")
    store_and_process(athlete, swim(T0, stroke="breaststroke"), swim(T0 + days(1), stroke=None))
    named, unnamed = Activity.objects.of(athlete).order_by("start_time")
    pool = streams.read(named.streams_path).pool
    assert pool is not None
    assert {length.stroke for length in pool.lengths} == {"breaststroke", None}  # None: the rests
    # No stroke named: the file is laid out as the release before this one wrote it, and reads it.
    with np.load(files.absolute(unnamed.streams_path)) as npz:
        assert npz["pool_lengths"].shape[1] == 4
    path = files.absolute(named.streams_path)
    forget_the_strokes(path)
    old = streams.read(named.streams_path).pool
    assert old is not None
    assert [(x.active, x.start, x.elapsed_s, x.timer_s) for x in old.lengths] == [
        (x.active, x.start, x.elapsed_s, x.timer_s) for x in pool.lengths]
    assert {length.stroke for length in old.lengths} == {None}
    with np.load(path) as npz:
        arrays = dict(npz)
    for wrong in (9.0, -1.0, 0.5, np.inf):
        rowed = arrays["pool_lengths"]
        np.savez_compressed(path, **{**arrays, "pool_lengths": np.column_stack(
            [rowed, np.full(rowed.shape[0], wrong)])})
        with pytest.raises(files.StorageError, match="streams_unreadable"):
            streams.read(named.streams_path)


@pytest.mark.django_db
def test_another_sport_a_merge_and_a_split_leave_what_the_files_say(athlete: Athlete) -> None:
    keep(athlete, STRAVA, twin(watts=200))
    run_jobs()
    assert rows(athlete) == from_nothing(athlete)
    keep(athlete, GARMIN, twin(watts=210))  # the same recording: Garmin's file is the workout's now
    run_jobs()
    assert len(rows(athlete)) == 1
    assert rows(athlete) == from_nothing(athlete)
    keep(athlete, STRAVA, late_twin())  # and a third file takes the two apart
    run_jobs()
    assert len(rows(athlete)) == 3
    assert rows(athlete) == from_nothing(athlete)
    one = Activity.objects.of(athlete).order_by("id")[0]
    processing.save_edit(one, name="", sport_override="run", rpe=None)
    assert ActivityProgress.objects.of(athlete).get(activity=one).family == "run"
    assert rows(athlete) == from_nothing(athlete)
    processing.save_edit(one, name="", sport_override="", rpe=None)
    assert rows(athlete) == from_nothing(athlete)
    assert not progress.unread(athlete).exists()


@pytest.mark.django_db
def test_a_workout_the_engine_refuses_here_has_a_row_all_the_same(
        athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without one the page would wait for it for ever."""
    from trailden_engine.errors import EngineError, ErrorCode, Stage

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise EngineError(ErrorCode.INTERNAL, Stage.PROGRESS)

    monkeypatch.setattr(progress, "markers_of", refuse)
    store_and_process(athlete, swim(T0))
    data = ActivityProgress.objects.of(athlete).get().data
    assert (data["markers"], data["reasons"]) == ([], {"swim_pace": "no_output"})
    assert not progress.unread(athlete).exists()


# ------------------------------------------------------------------ the files of an older release


@pytest.mark.django_db
def test_old_files_are_read_once_and_nothing_else_is_touched(athlete: Athlete, other_athlete: Athlete
                                                             ) -> None:
    store_and_process(athlete, swim(T0), power_ride(T0 + days(1)), climb(T0 + days(2)),
                      run(T0 + days(3), fmt="gpx"))
    store_and_process(other_athlete, swim(T0))
    run_jobs()
    wanted = rows(athlete)
    as_of_an_older_release(athlete)
    as_of_an_older_release(other_athlete)
    RawFile.objects.of(athlete).update(fit_resting_hr=None, watch_values_read=False)
    before = everything_else(athlete)
    reads: list[str] = []
    real = files.read_bytes

    def counting(path: str, limit: int, **more: Any) -> bytes:
        if not path.endswith(".npz"):
            reads.append(path)
        return real(path, limit, **more)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(files, "read_bytes", counting)
        assert recomputed(athlete) == "none watch_values=4 progress=4"
    assert len(reads) == len(set(reads)) == 4  # one reading brings both
    assert rows(athlete) == wanted == from_nothing(athlete)
    assert everything_else(athlete) == before
    assert queued() == []  # no page's numbers are on their way for it
    assert list(watch_values.unread(athlete)) == []
    assert RawFile.objects.of(athlete).filter(fit_resting_hr=52).count() == 1
    pool = streams.read(Activity.objects.of(athlete).earliest("start_time").streams_path).pool
    assert pool is not None
    assert pool.lengths[0].stroke == "freestyle"
    assert recomputed(athlete) == "none"
    assert progress.unread(other_athlete).count() == 1  # another athlete's files wait for their own


@pytest.mark.django_db
def test_a_run_that_was_cut_off_is_taken_up_where_it_was(athlete: Athlete, monkeypatch: pytest.MonkeyPatch
                                                         ) -> None:
    store_and_process(athlete, *(swim(T0 + days(n)) for n in range(3)))
    wanted = rows(athlete)
    as_of_an_older_release(athlete)
    real, calls = files.read_bytes, []

    def fails_the_second_time(path: str, limit: int, **more: Any) -> bytes:
        if not path.endswith(".npz"):
            calls.append(path)
            if len(calls) == 2:
                raise files.StorageError("storage_failed", OSError(5, "ZZPATHZZ"))
        return real(path, limit, **more)

    monkeypatch.setattr(files, "read_bytes", fails_the_second_time)
    assert progress.read_missing(athlete.pk).workouts == 1
    assert progress.unread(athlete).count() == 2
    assert progress.refresh(athlete.pk) is False  # half of the files answer nothing
    assert not ProgressAnswers.objects.of(athlete).exists()
    assert progress.read_missing(athlete.pk).workouts == 2
    assert rows(athlete) == wanted


@pytest.mark.django_db
def test_a_file_that_is_gone_gives_what_its_streams_say_and_is_not_asked_for_again(
        athlete: Athlete, data_dir: Path) -> None:
    store_and_process(athlete, power_ride(T0), power_ride(T0 + days(1)), power_ride(T0 + days(2)))
    wanted = [m["value"] for data in rows(athlete).values() for m in data["markers"]]
    as_of_an_older_release(athlete)
    first, second, third = RawFile.objects.of(athlete).order_by("id")
    (data_dir / str(first.stored_path)).unlink()
    changed = data_dir / str(second.stored_path)
    changed.chmod(0o600)
    changed.write_bytes(swim(T0 + days(9)))
    (data_dir / str(third.stored_path)).unlink()
    (data_dir / Activity.objects.of(athlete).latest("start_time").streams_path).unlink()
    assert progress.read_missing(athlete.pk).workouts == 3
    made = [rows(athlete)[a.pk] for a in Activity.objects.of(athlete).order_by("start_time")]
    assert [data["sensor"] for data in made] == ["?", "?", "?"]
    assert [m["value"] for data in made for m in data["markers"]] == wanted[:2]
    assert made[2]["reasons"] == {"ride_power_hr": "no_output", "ride_climb_hr": "no_output"}
    assert progress.read_missing(athlete.pk).workouts == 0


@pytest.mark.django_db
def test_an_edit_before_the_read_leaves_the_workout_to_the_read(athlete: Athlete) -> None:
    """The streams of an old file know neither the watch nor the strokes: a row made from them alone would
    say so for good."""
    store_and_process(athlete, swim(T0))
    wanted = rows(athlete)
    as_of_an_older_release(athlete)
    one = Activity.objects.of(athlete).get()
    processing.save_edit(one, name="", sport_override="", rpe=4.0)
    assert rows(athlete) == {}
    assert progress.read_missing(athlete.pk).workouts == 1
    assert rows(athlete) == wanted


@pytest.mark.django_db
def test_a_workout_an_older_release_wrote_again_is_read_again(athlete: Athlete) -> None:
    """Back to the release before and forward again: it read the file, and wrote streams without strokes."""
    store_and_process(athlete, swim(T0), swim(T0 + days(1)))
    wanted = rows(athlete)
    one = Activity.objects.of(athlete).earliest("start_time")
    forget_the_strokes(files.absolute(one.streams_path))
    ActivityCurves.objects.of(athlete).filter(activity=one).update(
        computed_at=ActivityProgress.objects.of(athlete).get(activity=one).computed_at + timedelta(hours=1))
    assert [a.pk for a in progress.unread(athlete)] == [one.pk]
    ActivityCurves.objects.of(athlete).filter(activity=one).update(computed_at=T0)
    ActivityProgress.objects.of(athlete).filter(activity=one).update(settings_version="another")
    assert [a.pk for a in progress.unread(athlete)] == [one.pk]
    assert progress.read_missing(athlete.pk).workouts == 1
    assert rows(athlete) == wanted


# ------------------------------------------------------------------ the answers


@pytest.fixture(scope="module")
def life() -> list[ActivityMarkers]:
    """Twelve years in the owner's rhythm: swims 6 % faster, rides 8 % better since early 2025."""
    return make_life("his_better", 3).markers


def scratch(markers: list[ActivityMarkers], as_of: datetime = MONDAY) -> dict[str, Any]:
    """The answers straight from the engine, by sport."""
    before = [m for m in markers if m.start < as_of]
    followed = follow(before)
    return {family: followed.answer(family, as_of).to_dict() for family in ("swim", "ride", "walk_hike")}


def kept(athlete: Athlete) -> dict[str, Any]:
    data = ProgressAnswers.objects.of(athlete).get().data
    return {sport["answer"]["family"]: sport["answer"] for sport in data["sports"]}


@pytest.mark.django_db
def test_the_answers_are_the_engines_of_monday_and_stay_until_something_changes(
        athlete: Athlete, life: list[ActivityMarkers], clock_at: Clock) -> None:
    clock_at(NOW)
    ids = plant_markers(athlete, life)
    assert progress.refresh(athlete.pk) is True
    stored = ProgressAnswers.objects.of(athlete).get()
    assert stored.as_of == MONDAY
    assert kept(athlete) == json.loads(json.dumps(scratch(life)))
    report = {check.family: check for check in backtest(life).sports}
    for sport in stored.data["sports"]:
        answer = SportAnswer.from_dict(sport["answer"])
        assert (sport["ranges_fit"], tuple(sport["doubts"])) == (report[answer.family].ranges_fit,
                                                                 report[answer.family].doubts)
        assert answer.level is not None
        line = sport["line"]
        assert line[-1]["day"] == sport["answer"]["level"]["now"]  # today is 0
        assert abs(line[-1]["change"]) < 0.01
        assert 200 < len(line) < 340  # twelve years, every two weeks
    # His most trained sport of the last year first.
    assert [s["answer"]["family"] for s in stored.data["sports"]] == ["swim", "ride", "walk_hike"]
    pace = stored.data["sports"][0]["pace_s_per_100m"]
    group = stored.data["sports"][0]["answer"]["level"]["group"]
    lately = [100 / m.output for a in life for m in a.markers
              if m.group == group and MONDAY - days(90) <= a.start < MONDAY]
    assert pace == pytest.approx(float(np.median(lately)), rel=0.01)

    assert progress.refresh(athlete.pk) is False
    clock_at(NOW + days(3))  # Sunday: still the same Monday
    assert progress.refresh(athlete.pk) is False
    plant_markers(athlete, [ActivityMarkers(NOW, 60, "swim", "?", (), {})])  # a workout of this week
    assert progress.refresh(athlete.pk) is False
    # "Not training" on a workout that counted, and off again.
    before = kept(athlete)
    processing.set_not_training(athlete.pk, ids[-1], True)
    assert progress.refresh(athlete.pk) is True
    assert kept(athlete) == json.loads(json.dumps(scratch(life[:-1])))
    processing.set_not_training(athlete.pk, ids[-1], False)
    assert progress.refresh(athlete.pk) is True
    assert kept(athlete) == before
    # A new week, with this week's workout in it.
    clock_at(NOW + days(4))
    assert progress.refresh(athlete.pk) is True
    assert ProgressAnswers.objects.of(athlete).get().as_of == MONDAY + days(7)


@pytest.mark.django_db
def test_monday_is_the_home_zones(athlete: Athlete) -> None:
    sunday_night_utc = datetime(2026, 12, 27, 23, 30, tzinfo=UTC)
    assert progress.monday(sunday_night_utc, ZoneInfo("Europe/Budapest")) == MONDAY
    assert progress.monday(sunday_night_utc, UTC) == datetime(2026, 12, 21, tzinfo=UTC)
    summer = progress.monday(datetime(2026, 3, 31, 12, tzinfo=UTC), ZoneInfo("Europe/Budapest"))
    assert (summer.date(), summer.hour) == (date(2026, 3, 30), 0)  # the week the clocks changed


@pytest.mark.django_db
def test_every_change_of_a_counted_workout_is_noticed(athlete: Athlete, other_athlete: Athlete,
                                                      clock_at: Clock) -> None:
    clock_at(NOW)
    store_and_process(athlete, power_ride(T0), power_ride(T0 + days(1)))
    typed = make(athlete, hand_workout(start=T0 + days(2), family="ride"))[0]
    seen = {progress.made_from(athlete, MONDAY)}

    def another(what: str) -> None:
        found = progress.made_from(athlete, MONDAY)
        assert found not in seen, what
        seen.add(found)

    first = Activity.objects.of(athlete).earliest("start_time")
    processing.save_edit(typed, name="", sport_override="swim", rpe=None)
    another("the sport of a workout without a file")
    processing.save_edit(first, name="", sport_override="", rpe=5.0)
    another("a row written again")
    Activity.objects.of(athlete).filter(pk=typed.pk).update(start_time=T0 + days(2.5))
    another("another start")
    raw = ActivitySource.objects.of(athlete).get(activity=first).raw_file
    listed = SourceRecord.objects.of(athlete).get(activity=typed)
    SourceRecord.objects.create(athlete=athlete, connection=listed.connection, source_id="77", raw_file=raw,
                                e_bike=True)
    another("the list calls it an e-bike ride")
    store_and_process(athlete, power_ride(T0 + days(3)))
    another("a new workout")
    same = progress.made_from(athlete, MONDAY)
    store_and_process(other_athlete, power_ride(T0 + days(3)))
    processing.save_edit(first, name="A name", sport_override="", rpe=5.0)
    assert progress.made_from(athlete, MONDAY) == same


@pytest.mark.django_db
def test_an_e_bike_ride_and_one_typed_in_are_training_and_nothing_to_compare(athlete: Athlete,
                                                                            clock_at: Clock) -> None:
    clock_at(NOW)
    store_and_process(athlete, power_ride(T0), power_ride(T0 + days(1)))
    typed = make(athlete, hand_workout(start=T0 + days(2), family="ride"))[0]
    listed = SourceRecord.objects.of(athlete).get(activity=typed)
    first = Activity.objects.of(athlete).earliest("start_time")
    SourceRecord.objects.create(athlete=athlete, connection=listed.connection, source_id="77", e_bike=True,
                                raw_file=ActivitySource.objects.of(athlete).get(activity=first).raw_file)
    found = progress.markers_before(athlete, MONDAY)
    assert [(m.family, len(m.markers), m.reasons.get("ride_power_hr")) for m in found] == [
        ("ride", 0, "e_bike"), ("ride", 1, None), ("ride", 0, "by_hand")]
    assert progress.markers_before(athlete, T0 + days(1)) == found[:1]
    processing.set_not_training(athlete.pk, typed.pk, True)
    assert len(progress.markers_before(athlete, MONDAY)) == 2


@pytest.mark.django_db
def test_rows_of_two_settings_are_never_answered_from(athlete: Athlete, life: list[ActivityMarkers],
                                                      clock_at: Clock, monkeypatch: pytest.MonkeyPatch
                                                      ) -> None:
    clock_at(NOW)
    ids = plant_markers(athlete, life[-60:])
    assert progress.refresh(athlete.pk) is True
    ActivityProgress.objects.of(athlete).filter(activity_id=ids[0]).update(settings_version="another")
    ProgressAnswers.objects.of(athlete).delete()
    assert progress.refresh(athlete.pk) is False
    assert not ProgressAnswers.objects.of(athlete).exists()
    ActivityProgress.objects.of(athlete).filter(activity_id=ids[0]).update(
        settings_version=progress.MARKERS_VERSION)
    assert progress.refresh(athlete.pk) is True
    monkeypatch.setattr(progress, "MADE_WITH", "2|other")  # answers of other settings are made again
    assert progress.refresh(athlete.pk) is True


@pytest.mark.django_db
def test_the_worker_looks_after_every_change_and_once_an_hour(athlete: Athlete, other_athlete: Athlete,
                                                              clock_at: Clock,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    clock_at(NOW)
    store_and_process(athlete, power_ride(T0))  # its last job, the fitness, looks at it
    assert ProgressAnswers.objects.of(athlete).get().as_of == MONDAY
    store_and_process(other_athlete, power_ride(T0))
    clock_at(NOW + days(7))
    jobs.progress_look(timestamp=0)
    assert {a.as_of for a in ProgressAnswers.objects.all()} == {MONDAY + days(7)}
    assert ProgressAnswers.objects.count() == 2
    assert jobs.PROGRESS_LOOK_TASK in lost_jobs.COMES_AGAIN

    # One athlete's failure stops no other, and never the fitness job.
    clock_at(NOW + days(14))
    real = progress.refresh

    def broken(athlete_id: int) -> bool:
        if athlete_id == athlete.pk:
            raise RuntimeError("ZZMARKERZZ")
        return real(athlete_id)

    monkeypatch.setattr(progress, "refresh", broken)
    with pytest.raises(jobs.JobFailed, match="internal_error"):
        jobs.progress_look(timestamp=0)
    assert ProgressAnswers.objects.of(other_athlete).get().as_of == MONDAY + days(14)
    jobs.recompute_fitness(athlete.pk)


@pytest.mark.django_db
def test_a_home_zone_moves_the_monday(athlete: Athlete, clock_at: Clock) -> None:
    clock_at(datetime(2026, 12, 28, 2, tzinfo=UTC))  # Monday in Budapest, still Sunday in New York
    store_and_process(athlete, power_ride(T0))
    progress.refresh(athlete.pk)
    assert ProgressAnswers.objects.of(athlete).get().as_of == MONDAY
    set_home_zone(athlete, "America/New_York")
    assert progress.refresh(athlete.pk) is True
    assert ProgressAnswers.objects.of(athlete).get().as_of == datetime(
        2026, 12, 21, tzinfo=ZoneInfo("America/New_York"))


# ------------------------------------------------------------------ nothing private, and migration 0019


@pytest.mark.django_db
def test_no_log_line_tells_a_word_a_value_or_a_day(athlete: Athlete, clock_at: Clock, data_dir: Path,
                                                   caplog: pytest.LogCaptureFixture) -> None:
    clock_at(NOW)
    with caplog.at_level(logging.DEBUG):
        store_and_process(athlete, swim(T0), power_ride(T0 + days(1)), climb(T0 + days(2)))
        as_of_an_older_release(athlete)
        gone = RawFile.objects.of(athlete).earliest("id")
        (data_dir / str(gone.stored_path)).unlink()
        recompute.recompute_stale(athlete.pk)
        run_jobs()
    assert progress.unread(athlete).count() == 0
    text = without_row_ids(caplog.text)
    assert "progress: 3 files read, 1 of them refused" in text
    raws = RawFile.objects.of(athlete)
    words = {w for pair in raws.values_list("sensor_word", "meter_word") for w in pair} - {"", "?"}
    assert len(words) >= 3
    for secret in (*words, str(SERIAL), str(METER), "2026-03", "freestyle", "swim_pace", "ride_power",
                   str(data_dir), str(gone.sha256)):
        assert secret not in text
    row = ActivityProgress.objects.of(athlete).earliest("id")
    assert (str(row), str(ProgressAnswers.objects.of(athlete).get())) == (
        f"ActivityProgress {row.pk}", f"ProgressAnswers {ProgressAnswers.objects.of(athlete).get().pk}")


def columns(table: str) -> set[str]:
    with connection.cursor() as cursor:
        return {column.name for column in connection.introspection.get_table_description(cursor, table)}


@pytest.mark.django_db(transaction=True)
def test_migration_0019_goes_back_and_comes_again(data_dir: Path) -> None:
    from django.db.migrations.executor import MigrationExecutor

    athlete = Athlete.objects.create(email="back@example.invalid")
    store_and_process(athlete, swim(T0), power_ride(T0 + days(1)))
    wanted, before = rows(athlete), everything_else(athlete)
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes(APP)
    try:
        MigrationExecutor(connection).migrate([BEFORE_0019])
        assert not {"sensor_word", "meter_word"} & columns("training_rawfile")
        assert "e_bike" not in columns("training_sourcerecord")
        assert not {"training_activityprogress", "training_progressanswers"} & set(
            connection.introspection.table_names())
        MigrationExecutor(connection).migrate(latest)
        assert everything_else(athlete) == before
        assert rows(athlete) == {}
        assert progress.unread(athlete).count() == 2
        assert progress.read_missing(athlete.pk).workouts == 2
        assert rows(athlete) == wanted
    finally:
        MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db(transaction=True)
def test_the_release_before_works_on_the_new_database(athlete: Athlete, other_athlete: Athlete) -> None:
    """It knows neither the columns nor the tables: it stores a file, and deletes a workout (two made one)."""
    store_and_process(athlete, power_ride(T0))
    for table, unknown in (("training_rawfile", {"sensor_word", "meter_word"}),):
        known = ", ".join(sorted(columns(table) - {"id", "sha256"} - unknown))
        with connection.cursor() as cursor:
            cursor.execute(f"INSERT INTO {table} ({known}, sha256) SELECT {known}, %s "  # noqa: S608
                           f"FROM {table}", ["ab" * 32])
    assert RawFile.objects.of(athlete).get(sha256="ab" * 32).sensor_word == ""
    one = Activity.objects.of(athlete).get().pk
    with transaction.atomic(), connection.cursor() as cursor:
        for table in ("activitycurves", "activityload", "besteffort", "activityroute", "activitysource",
                      "achievement"):
            cursor.execute(f"DELETE FROM training_{table} WHERE activity_id = %s", [one])  # noqa: S608
        cursor.execute("DELETE FROM training_activity WHERE id = %s", [one])
    assert not ActivityProgress.objects.of(athlete).exists()
    # A row is always its workout's athlete's.
    store_and_process(other_athlete, power_ride(T0))
    from django.db import IntegrityError

    with pytest.raises(IntegrityError), transaction.atomic():
        ActivityProgress.objects.of(other_athlete).update(athlete=athlete)


def test_a_gpx_file_calls_an_e_bike_ride_by_stravas_word() -> None:
    from trailden_engine.pipeline import read_activity
    from trailden_engine.sports import is_e_bike

    read = read_activity(to_gpx(Scenario((Leg(600, 6.0, 120),), "EBikeRide", start=T0)))
    assert is_e_bike(read.sport, read.sub_sport)
