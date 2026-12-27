"""The one-time reads of old files (``old_files``): one that the disk won't give or take never stops the
others, is tried again by the look of every hour and given up after a few tries; a disk that doesn't work
costs no file its tries; a go is short, and what waits comes before the next one. For both reads: the page
"Progress" and the watch's resting heart rate."""

from __future__ import annotations

import itertools
import logging
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from django.db import OperationalError
from django.utils import timezone
from test_training_progress import as_of_an_older_release, climb, everything_else, power_ride, rows, swim
from training_helpers import T0, days, queued, run_jobs, store_all, store_and_process

from trailden_web.core.models import Athlete
from trailden_web.training import (
    files,
    freshness_read,
    jobs,
    old_files,
    processing,
    progress,
    recompute,
    streams,
    watch_values,
)
from trailden_web.training.models import (
    Activity,
    ActivityCurves,
    ActivityProgress,
    ProgressAnswers,
    ProgressDue,
    RawFile,
)

NOW = datetime(2026, 12, 31, 9, tzinfo=UTC)


class Killed(BaseException):
    """The worker is gone: nothing of the app's own can catch it."""


Clock = Callable[[datetime], None]


@pytest.fixture
def old(athlete: Athlete, clock_at: Clock) -> dict[int, Any]:
    """Five workouts as the release before left them; what their rows have to be."""
    clock_at(NOW)
    store_and_process(athlete, *(swim(T0 + days(n)) for n in range(4)), climb(T0 + days(4)))
    wanted = rows(athlete)
    as_of_an_older_release(athlete)
    RawFile.objects.of(athlete).update(watch_values_read=False, fit_resting_hr=None)
    return wanted


@pytest.fixture
def locked_away() -> Iterator[Callable[[Path, int], None]]:
    """Take the rights of a file or a folder away; given back at the end."""
    before: dict[Path, int] = {}

    def change(path: Path, mode: int) -> None:
        before.setdefault(path, path.stat().st_mode & 0o777)
        path.chmod(mode)

    yield change
    for path, mode in before.items():
        path.chmod(mode)


def raw_of(athlete: Athlete, n: int) -> RawFile:
    return RawFile.objects.of(athlete).order_by("read_start")[n]


def tries(athlete: Athlete) -> list[int]:
    return list(RawFile.objects.of(athlete).order_by("read_start").values_list("look_tries", flat=True))


def look() -> None:
    """The look of the hour, and what it saves."""
    jobs.progress_look(timestamp=0)
    run_jobs()


@pytest.mark.django_db
@pytest.mark.parametrize("how", ["read", "write"])
def test_one_bad_file_stops_no_other_and_is_given_up_after_a_few_hours(
        athlete: Athlete, old: dict[int, Any], data_dir: Path, clock_at: Clock,
        locked_away: Callable[[Path, int], None], how: str) -> None:
    raw = raw_of(athlete, 1)
    path = data_dir / str(raw.stored_path)
    locked_away(path if how == "read" else path.parent, 0o000 if how == "read" else 0o500)
    kept = everything_else(athlete)
    jobs.recompute_stale(athlete_id=athlete.pk, everything=False)
    run_jobs()
    bad = Activity.objects.of(athlete).order_by("start_time")[1].pk
    assert [a.pk for a in progress.unread(athlete)] == [bad]
    assert [r.pk for r in watch_values.unread(athlete)] == [raw.pk]
    assert rows(athlete) == {pk: data for pk, data in old.items() if pk != bad}
    assert tries(athlete) == [0, 1, 0, 0, 0]
    assert raw_of(athlete, 1).sensor_word == ""  # nothing half done
    assert queued() == []  # and no job that runs in circles
    assert not ProgressAnswers.objects.of(athlete).exists()
    clock_at(NOW + timedelta(minutes=40))
    look()
    assert tries(athlete)[1] == 1  # a moment ago
    for hour in (1, 2):
        assert progress.unread(athlete).count() == 1
        clock_at(NOW + timedelta(hours=hour))
        look()
    # Three times: it counts as without a value, and the page has its answers.
    assert tries(athlete)[1] == old_files.MAX_TRIES
    assert not progress.unread(athlete).exists()
    assert not watch_values.unread(athlete).exists()
    assert rows(athlete)[bad]["sensor"] == "?"
    assert ProgressAnswers.objects.of(athlete).exists()
    assert not ProgressDue.objects.of(athlete).exists()
    assert everything_else(athlete) == kept
    assert streams.read(Activity.objects.get(pk=bad).streams_path).pool is not None


@pytest.mark.django_db
def test_a_file_that_comes_back_is_a_file_like_any_other(
        athlete: Athlete, old: dict[int, Any], data_dir: Path, clock_at: Clock,
        locked_away: Callable[[Path, int], None]) -> None:
    path = data_dir / str(raw_of(athlete, 2).stored_path)
    locked_away(path, 0o000)
    for hour in (0, 1):
        clock_at(NOW + timedelta(hours=hour))
        look()
    assert tries(athlete)[2] == 2
    path.chmod(0o600)
    clock_at(NOW + timedelta(hours=2))
    look()
    assert rows(athlete) == old
    raw = raw_of(athlete, 2)
    assert (raw.look_tries, raw.look_failed_at) == (0, None)
    # Given up, and read again by hand later on.
    RawFile.objects.of(athlete).filter(pk=raw.pk).update(look_tries=3, sensor_word="?")
    ActivityProgress.objects.of(athlete).filter(activity__sources__raw_file=raw).delete()
    recompute.recompute_stale(athlete.pk, everything=True)
    assert rows(athlete) == old
    assert tries(athlete) == [0] * 5


@pytest.mark.django_db
def test_the_resting_heart_rate_alone_goes_past_a_bad_file_too(
        athlete: Athlete, old: dict[int, Any], data_dir: Path, clock_at: Clock,
        locked_away: Callable[[Path, int], None]) -> None:
    progress.read_missing(athlete.pk)
    RawFile.objects.of(athlete).update(watch_values_read=False, fit_resting_hr=None)
    locked_away(data_dir / str(raw_of(athlete, 0).stored_path), 0o000)
    look()
    assert [r.pk for r in watch_values.unread(athlete)] == [raw_of(athlete, 0).pk]
    assert watch_values.state(athlete) is watch_values.FilesRead.UNREAD
    assert raw_of(athlete, 4).fit_resting_hr == 52
    for hour in (1, 2):
        clock_at(NOW + timedelta(hours=hour))
        look()
    assert watch_values.state(athlete) is watch_values.FilesRead.READ
    assert (raw_of(athlete, 0).fit_resting_hr, tries(athlete)) == (None, [3, 0, 0, 0, 0])
    assert rows(athlete) == old  # what the page "Progress" has is left alone


@pytest.mark.django_db
def test_a_full_disk_costs_no_file_a_try_and_the_next_look_goes_on(
        athlete: Athlete, old: dict[int, Any], clock_at: Clock, monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    def full(*_: Any) -> None:
        raise files.StorageError("storage_failed", OSError(28, "ZZPATHZZ"))

    with monkeypatch.context() as patch, caplog.at_level(logging.DEBUG):
        patch.setattr(files, "try_out", full)
        patch.setattr(streams, "write", full)
        for hour in range(5):
            clock_at(NOW + timedelta(hours=hour))
            look()
            assert progress.unread(athlete).count() == 5
            assert queued() == []
    assert tries(athlete) == [0] * 5
    assert "ZZPATHZZ" not in caplog.text
    assert progress.failing(ProgressDue.objects.of(athlete).get().since, NOW + timedelta(hours=25))
    look()
    assert rows(athlete) == old


@pytest.mark.django_db
@pytest.mark.parametrize("how", ["no rights", "not mounted"])
def test_a_folder_that_gives_nothing_costs_no_file_a_try(
        athlete: Athlete, old: dict[int, Any], data_dir: Path, clock_at: Clock, how: str,
        locked_away: Callable[[Path, int], None]) -> None:
    """Files read before don't come either: it isn't this one's fault."""
    store_and_process(athlete, power_ride(T0 + days(9)))
    wanted = rows(athlete)
    folder = data_dir / files.WORKOUTS
    if how == "no rights":
        for raw in RawFile.objects.of(athlete):
            locked_away(data_dir / str(raw.stored_path), 0o000)
    else:
        folder.rename(data_dir / "away")
        folder.mkdir(mode=0o700)
    for hour in range(4):
        clock_at(NOW + timedelta(hours=hour))
        look()
    assert tries(athlete) == [0] * 6
    assert progress.unread(athlete).count() == 5
    if how == "no rights":
        for raw in RawFile.objects.of(athlete):
            (data_dir / str(raw.stored_path)).chmod(0o600)
    else:
        folder.rmdir()
        (data_dir / "away").rename(folder)
    look()
    assert rows(athlete) == old | wanted


@pytest.mark.django_db
def test_a_folder_that_goes_away_in_the_middle_gives_no_file_up(
        athlete: Athlete, old: dict[int, Any], data_dir: Path, monkeypatch: pytest.MonkeyPatch,
        locked_away: Callable[[Path, int], None]) -> None:
    """One bad file first, with a disk that works; two files later the folder isn't mounted any more."""
    locked_away(data_dir / str(raw_of(athlete, 0).stored_path), 0o000)
    folder, real, asked = data_dir / files.WORKOUTS, old_files.Go.over, itertools.count(1)

    def over(go: old_files.Go) -> bool:
        if next(asked) == 4:
            folder.rename(data_dir / "away")
            folder.mkdir(mode=0o700)
        return real(go)

    monkeypatch.setattr(old_files.Go, "over", over)
    assert progress.read_missing(athlete.pk).workouts == 2
    assert sorted(tries(athlete)) == [0, 0, 0, 0, 1]
    folder.rmdir()
    (data_dir / "away").rename(folder)


@pytest.mark.django_db
def test_a_gone_folder_before_any_file_was_read_gives_no_file_up(
        athlete: Athlete, old: dict[int, Any], data_dir: Path, clock_at: Clock) -> None:
    folder = data_dir / files.WORKOUTS
    folder.rename(data_dir / "away")
    folder.mkdir(mode=0o700)
    for hour in range(4):
        clock_at(NOW + timedelta(hours=hour))
        look()
    assert tries(athlete) == [0] * 5
    assert progress.unread(athlete).count() == watch_values.unread(athlete).count() == 5
    folder.rmdir()
    (data_dir / "away").rename(folder)
    clock_at(NOW + timedelta(hours=5))
    look()
    assert rows(athlete) == old


@pytest.mark.django_db
def test_a_file_no_one_expected_to_fail_is_skipped_and_the_database_is_not(
        athlete: Athlete, old: dict[int, Any], monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    real, bad = processing.rebuilt, Activity.objects.of(athlete).order_by("start_time")[0].pk

    def fails(error: Exception) -> Callable[..., Any]:
        def rebuilt(activity: Activity, *args: Any) -> Any:
            if activity.pk == bad:
                raise error
            return real(activity, *args)
        return rebuilt

    monkeypatch.setattr(processing, "rebuilt", fails(OperationalError("ZZVALUEZZ")))
    with pytest.raises(OperationalError):
        progress.read_missing(athlete.pk)
    assert tries(athlete) == [1, 0, 0, 0, 0]  # noted before it was read: as if the worker had died over it
    monkeypatch.setattr(processing, "rebuilt", fails(MemoryError("ZZVALUEZZ")))
    assert progress.read_missing(athlete.pk).workouts == 4
    assert progress.unread(athlete).count() == 1
    assert "ZZVALUEZZ" not in caplog.text


@pytest.mark.django_db
def test_a_workout_dated_ahead_calls_for_no_go_after_go(
        athlete: Athlete, old: dict[int, Any], monkeypatch: pytest.MonkeyPatch, data_dir: Path) -> None:
    """The clock was two days ahead when its curves were made: its row was older than they are the moment it
    was written, and the job saved itself again 25 times a second (second look, T1)."""
    ahead = timezone.now() + timedelta(days=2)
    first = Activity.objects.of(athlete).order_by("start_time")[0]
    ActivityCurves.objects.of(athlete).filter(activity=first).update(computed_at=ahead)
    jobs.progress_look(timestamp=0)
    assert run_jobs() <= 2  # the read, and nothing after it but its answers
    assert rows(athlete) == old
    assert ActivityProgress.objects.of(athlete).get(activity=first).computed_at == ahead
    assert not progress.unread(athlete).exists()


@pytest.mark.django_db
def test_a_go_that_makes_no_headway_is_the_last(
        athlete: Athlete, old: dict[int, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever makes a workout count as unread again: here every row is written as if long ago."""
    real = progress._write
    monkeypatch.setattr(progress, "_write", lambda activity, found, now: real(activity, found, T0))
    goes: list[bool] = []
    read = recompute.read_old_files

    def counted(*args: Any, **more: Any) -> recompute.OldFiles:
        if len(goes) == 20:
            raise AssertionError("go after go")
        goes.append(True)
        return read(*args, **more)

    monkeypatch.setattr(recompute, "read_old_files", counted)
    jobs.progress_look(timestamp=0)
    run_jobs()
    assert len(goes) <= 2
    assert queued() == []


@pytest.mark.django_db
@pytest.mark.parametrize("before", [False, True])
@pytest.mark.parametrize("how", ["gone", "no rights"])
def test_the_newest_files_gone_together_are_not_a_broken_disk(
        athlete: Athlete, clock_at: Clock, data_dir: Path, locked_away: Callable[[Path, int], None],
        how: str, before: bool) -> None:
    """The folder came back from an older copy than the database: the four newest files are missing (second
    look, T2). All had been read before, for the resting heart rate. ``before``: the others also for this, so
    this go has read none of its own."""
    clock_at(NOW)
    store_and_process(athlete, *(swim(T0 + days(n)) for n in range(7)))
    if before:
        ActivityProgress.objects.of(athlete).filter(activity__start_time__gte=T0 + days(3)).delete()
    else:
        as_of_an_older_release(athlete)
    assert not watch_values.unread(athlete).exists()
    for n in range(3, 7):
        path = data_dir / str(raw_of(athlete, n).stored_path)
        if how == "gone":
            path.unlink()
        else:
            locked_away(path, 0o000)
    look()
    if how == "no rights":
        assert tries(athlete) == [0, 0, 0, 1, 1, 1, 1]
        for hour in (1, 2):
            clock_at(NOW + timedelta(hours=hour))
            look()
    assert tries(athlete) == [0, 0, 0, 3, 3, 3, 3]
    assert not progress.unread(athlete).exists()
    assert ProgressAnswers.objects.of(athlete).exists()


@pytest.mark.django_db
def test_a_folder_that_is_back_while_the_disk_is_asked_costs_no_file(
        athlete: Athlete, old: dict[int, Any], monkeypatch: pytest.MonkeyPatch, clock_at: Clock) -> None:
    """The share was away for a moment: the file is missing, and then the files asked about come."""
    real, reads = files.read_bytes, itertools.count(1)

    def away_once(path: str, limit: int, **more: Any) -> bytes:
        if next(reads) == 1:
            raise files.StorageError("raw_file_missing")
        return real(path, limit, **more)

    monkeypatch.setattr(files, "read_bytes", away_once)
    look()
    assert tries(athlete) == [0] * 5
    assert progress.unread(athlete).count() == 1
    clock_at(NOW + timedelta(hours=1))
    look()
    assert rows(athlete) == old


@pytest.mark.django_db
def test_a_folder_that_takes_nothing_costs_no_swim_its_stroke(
        athlete: Athlete, old: dict[int, Any], data_dir: Path, clock_at: Clock,
        locked_away: Callable[[Path, int], None]) -> None:
    """The files can be read, and their folders take nothing, though the data folder itself does (T3)."""
    folder = data_dir / files.WORKOUTS
    folders = [p for p in folder.rglob("*") if p.is_dir()]
    for path in folders:
        locked_away(path, 0o500)
    for hour in range(4):
        clock_at(NOW + timedelta(hours=hour))
        look()
    assert tries(athlete) == [0] * 5
    swims = Activity.objects.of(athlete).filter(family="swim")
    assert progress.unread(athlete).filter(pk__in=swims).count() == 4
    for path in folders:
        path.chmod(0o700)
    clock_at(NOW + timedelta(hours=5))
    look()
    assert rows(athlete) == old


@pytest.mark.django_db
def test_a_swim_whose_file_was_given_up_is_not_called_one_without_a_stroke(
        athlete: Athlete, old: dict[int, Any], data_dir: Path, clock_at: Clock,
        locked_away: Callable[[Path, int], None]) -> None:
    bad = Activity.objects.of(athlete).order_by("start_time")[1]
    locked_away((data_dir / str(raw_of(athlete, 1).stored_path)).parent, 0o500)
    for hour in range(3):
        clock_at(NOW + timedelta(hours=hour))
        look()
    row = ActivityProgress.objects.of(athlete).get(activity=bad)
    assert (row.data["markers"], row.data["reasons"]) == ([], {"swim_pace": "not_read"})
    # An edit works the row out again, from the stored streams: the same.
    processing.edit_workout(athlete.pk, bad.pk, name="", sport_override="ride", rpe=None)
    processing.edit_workout(athlete.pk, bad.pk, name="", sport_override="", rpe=None)
    run_jobs()
    row = ActivityProgress.objects.of(athlete).get(activity=bad)
    assert (row.data["markers"], row.data["reasons"]) == ([], {"swim_pace": "not_read"})
    (data_dir / str(raw_of(athlete, 1).stored_path)).parent.chmod(0o700)
    recompute.recompute_stale(athlete.pk, everything=True)
    assert rows(athlete) == old


@pytest.mark.django_db
def test_a_file_that_kills_the_worker_is_given_up_too_and_holds_up_no_other(
        athlete: Athlete, old: dict[int, Any], clock_at: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    """It never comes to the note after a failure: the try is noted before the read (U1)."""
    real, bad = processing.rebuilt, Activity.objects.of(athlete).order_by("start_time")[0].pk
    deaths = 0

    def rebuilt(activity: Activity, *args: Any) -> Any:
        if activity.pk == bad and not given_up.exists():
            raise Killed
        return real(activity, *args)

    given_up = RawFile.objects.of(athlete).filter(old_files.given_up(), look_failed_at__lt=NOW + days(1))
    monkeypatch.setattr(processing, "rebuilt", rebuilt)
    left = []
    for hour in range(6):
        clock_at(NOW + timedelta(hours=hour))
        try:
            look()
        except Killed:
            deaths += 1
        left.append(progress.unread(athlete).count())
    assert deaths == old_files.MAX_TRIES
    assert left[1:] == [1, 1, 0, 0, 0]  # the others in the second go, before it
    assert ProgressAnswers.objects.of(athlete).exists()


@pytest.mark.django_db
def test_a_file_that_failed_in_the_future_does_not_wait_for_it(
        athlete: Athlete, old: dict[int, Any], clock_at: Clock) -> None:
    RawFile.objects.of(athlete).update(look_tries=1, look_failed_at=NOW + timedelta(days=300))
    look()
    assert rows(athlete) == old
    assert tries(athlete) == [0] * 5


@pytest.mark.django_db
def test_a_file_given_up_long_ago_is_tried_anew_when_it_is_wanted_again(
        athlete: Athlete, old: dict[int, Any]) -> None:
    RawFile.objects.of(athlete).update(look_tries=3, look_failed_at=NOW - timedelta(days=40))
    look()
    assert rows(athlete) == old
    assert tries(athlete) == [0] * 5


@pytest.mark.django_db
def test_a_recompute_by_hand_tries_at_once_and_counts_one_try_an_hour(
        athlete: Athlete, old: dict[int, Any], data_dir: Path,
        locked_away: Callable[[Path, int], None]) -> None:
    locked_away(data_dir / str(raw_of(athlete, 3).stored_path), 0o000)
    for _ in range(4):
        line = recompute.recompute_stale(athlete.pk).line()
        assert line.endswith("left=1")
        assert "storage_failed=1" in line
        assert tries(athlete)[3] == 1
    (data_dir / str(raw_of(athlete, 3).stored_path)).chmod(0o600)
    assert recompute.recompute_stale(athlete.pk).line().endswith("errors=none watch_values=1 progress=1")


@pytest.mark.django_db
def test_a_go_ends_after_a_minute_and_what_waits_comes_first(
        athlete: Athlete, old: dict[int, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Each file takes 25 seconds here: two a go. Between two goes an upload is processed."""
    ticks = itertools.count(step=25)
    monkeypatch.setattr(time, "monotonic", lambda: float(next(ticks)))
    jobs.recompute_stale(athlete_id=athlete.pk, everything=False)
    assert queued() == [(jobs.READ_TASK, {"athlete_id": athlete.pk})]
    assert progress.unread(athlete).count() == 5  # nothing is read in the recompute itself
    assert freshness_read.reading_alive(athlete.pk).exists()
    store_all(athlete, power_ride(T0 + days(9)))
    order: list[str] = []
    for name in ("read_old_files", "process_raw_file"):
        task = getattr(jobs, name)
        monkeypatch.setattr(task, "func", _noted(order, name, task.func, athlete))
    run_jobs()
    assert order == ["process_raw_file 5", "read_old_files 3", "read_old_files 1", "read_old_files 0"]
    assert len(rows(athlete)) == 6
    assert old.items() <= rows(athlete).items()
    assert queued() == []


def _noted(order: list[str], name: str, real: Callable[..., None], athlete: Athlete) -> Callable[..., None]:
    def run(**arguments: Any) -> None:
        real(**arguments)
        order.append(f"{name} {progress.unread(athlete).count()}")
    return run


@pytest.mark.django_db
def test_a_worker_that_is_asked_to_stop_stops_between_two_files(athlete: Athlete, old: dict[int, Any]
                                                                 ) -> None:
    asked = iter((False, False, True))
    found = recompute.read_old_files(athlete.pk, seconds=60, stop=lambda: next(asked, True))
    assert (found.progress, found.left, found.more) == (2, 3, True)
