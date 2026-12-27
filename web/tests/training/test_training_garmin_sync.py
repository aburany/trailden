"""The Garmin sync, against a made-up Garmin (``fake_garmin``): what it asks, what it stores, and what it does
when Garmin says no. The real client and the real transport run; the clock is the test's."""

from __future__ import annotations

import io
import json
import logging
import os
import signal
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import psycopg
import pytest
from django.core.management import CommandError, call_command
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from fake_garmin import (
    KEY,
    OWNER_MARKERS,
    SECRET_MARKERS,
    Answer,
    FakeGarmin,
    Workout,
    serving,
    workout,
    zipped,
)
from procrastinate import JobContext
from procrastinate.contrib.django import app
from procrastinate.contrib.django.models import ProcrastinateJob
from training_helpers import import_one_for_real, ride, run, run_jobs, store_all

from trailden_connectors import garmin as connector
from trailden_connectors.errors import ErrorCode
from trailden_connectors.garmin import GarminClient
from trailden_engine.testing.archives import PERSONA, garmin_workout_fit, no_samples_fit
from trailden_engine.testing.synth import Leg, Scenario
from trailden_web.core.models import Athlete
from trailden_web.training import (
    garmin_sync,
    garmin_sync_state,
    jobs,
    locks,
    merge_entered,
    processing,
    recompute,
    store,
    thresholds,
)
from trailden_web.training.codes import (
    ITEM_NO_WORKOUT_FILE,
    ITEM_NOT_THE_WORKOUT,
    SYNC_FINE,
    ConnectionKind,
    SyncResult,
)
from trailden_web.training.importers import garmin_api
from trailden_web.training.models import (
    Activity,
    ActivityEdit,
    ActivityLoad,
    ActivitySource,
    GarminSync,
    GarminSyncItem,
    ImportBatch,
    MetricSnapshot,
    RawFile,
    SourceRecord,
)

NOW = datetime(2026, 12, 20, 12, 2, tzinfo=UTC)
HOUR = timedelta(hours=1)
Clock = Callable[[datetime], None]
pytestmark = pytest.mark.django_db


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[FakeGarmin]:
    with serving(tmp_path_factory.mktemp("garmin")) as fake:
        yield fake


@pytest.fixture
def garmin(server: FakeGarmin, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
           clock_at: Clock) -> FakeGarmin:
    server.reset()
    monkeypatch.setenv(garmin_sync.KEY_VARIABLE, KEY)
    monkeypatch.setattr(garmin_sync, "PAUSE_S", 0.0)
    monkeypatch.setattr(garmin_sync, "make_client", lambda value: GarminClient(
        value, token_cache=tmp_path / "token.json", transport=server.transport, timeout=1))
    clock_at(NOW)
    return server


@pytest.fixture
def on(athlete: Athlete, garmin: FakeGarmin) -> Athlete:
    """Turned on; the job of the first run is dropped, so a test says itself when one runs."""
    garmin_sync_state.turn_on(athlete.pk, NOW)
    ProcrastinateJob.objects.all().delete()
    return athlete


@pytest.fixture
def no_job_left() -> Iterator[None]:
    """For a test that commits: Django empties its own tables after it, not Procrastinate's."""
    yield
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM procrastinate_periodic_defers")
        cursor.execute("DELETE FROM procrastinate_jobs")


def sync(athlete: Athlete, **more: Any) -> str | None:
    result = garmin_sync.run(athlete.pk, **more)
    return None if result is None else result.value


def row(athlete: Athlete) -> GarminSync:
    return GarminSync.objects.of(athlete).get()


def hours(athlete: Athlete, clock_at: Clock, start: datetime, count: float) -> list[str]:
    """The job of every five minutes, for so many hours: how its runs ended."""
    out = []
    for minute in range(0, int(count * 60), 5):
        clock_at(start + timedelta(minutes=minute))
        if (result := sync(athlete)) is not None:
            out.append(result)
    return out


def days_ago(n: float, hour: int = 6) -> datetime:
    return (NOW - timedelta(days=n)).replace(hour=hour, minute=0)


def a_run(number: int, ago: float, **more: Any) -> Workout:
    start = days_ago(ago)
    return workout(number, start, run(start, minutes=4), **more)


def names(athlete: Athlete) -> dict[str, str]:
    return dict(SourceRecord.objects.of(athlete).filter(connection__kind=ConnectionKind.GARMIN_API.value)
                .values_list("source_id", "name"))


# ------------------------------------------------------------------ the first run, and the hours after it


def test_the_first_run_fetches_the_last_thirty_days(on: Athlete, garmin: FakeGarmin) -> None:
    garmin.add(a_run(101, 2, name="Evening run"), a_run(102, 20), a_run(103, 29.5), a_run(104, 45))
    assert sync(on) == "ok"
    run_jobs()
    assert sorted(garmin.downloaded()) == [101, 102, 103]  # 104 is older than 30 days
    assert Activity.objects.of(on).count() == 3
    assert names(on) == {"101": "Evening run", "102": "Morning run", "103": "Morning run"}
    origins = set(RawFile.objects.of(on).values_list("origins__connection__kind", flat=True))
    assert origins == {ConnectionKind.GARMIN_API.value}
    state = row(on)
    assert state.counts == {"listed": 3, "came": 3, "had": 0, "unread": 0, "simple": 0, "failed": 0,
                            "outside": 0}
    assert (state.came_total, state.synced_to, state.window_from) == (3, NOW.date(), None)
    assert (state.last_run_at, state.last_ok_at) == (NOW, NOW)
    assert (state.failing_since, state.started_at) == (None, None)
    assert ImportBatch.objects.of(on).get().status == "done"


def test_with_nothing_new_it_asks_one_list_an_hour(on: Athlete, garmin: FakeGarmin, clock_at: Clock) -> None:
    """A whole day of the five-minute job, with more workouts than fit on a page in the last weeks: at most
    one list request an hour, and no download."""
    garmin.add(*(a_run(200 + n, n * 0.9) for n in range(24)))
    while sync(on) != "ok":
        clock_at(NOW)
        GarminSync.objects.update(next_at=NOW)
    garmin.forget()
    for minute in range(5, 24 * 60, 5):
        clock_at(NOW + timedelta(minutes=minute))
        sync(on)
    assert garmin.count("download") == 0
    assert 18 <= garmin.count("list") <= 23
    assert garmin.count("token") == 0  # the token is kept


def test_a_new_workout_comes_within_the_hour_and_only_once(on: Athlete, garmin: FakeGarmin,
                                                           clock_at: Clock) -> None:
    garmin.add(a_run(101, 2))
    sync(on)
    garmin.add(a_run(105, 0))
    clock_at(NOW + timedelta(minutes=55))
    assert sync(on) is None
    clock_at(NOW + HOUR)
    assert sync(on) == "ok"
    clock_at(NOW + 2 * HOUR)
    assert sync(on) == "ok"
    assert garmin.downloaded() == [101, 105]


def test_a_workout_uploaded_late_is_found_by_the_longer_look_back(on: Athlete, garmin: FakeGarmin,
                                                                  clock_at: Clock) -> None:
    """Twelve days old when it reaches Garmin: outside the hourly week, inside the daily three."""
    garmin.add(a_run(101, 0.2))
    sync(on)
    garmin.add(a_run(90, 12))
    clock_at(NOW + HOUR)
    sync(on)
    assert garmin.downloaded() == [101]
    clock_at(NOW + timedelta(days=1))
    sync(on)
    assert garmin.downloaded() == [101, 90]


def test_a_gap_of_months_is_caught_up_a_stretch_at_a_time(on: Athlete, garmin: FakeGarmin, clock_at: Clock,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """The app was off since August. A small cap: every run goes on where the last one stopped, the oldest
    first, and the end is the same as in one go."""
    monkeypatch.setattr(garmin_sync, "MAX_DOWNLOADS", 3)
    GarminSync.objects.of(on).update(synced_to=(NOW - timedelta(days=120)).date(), last_run_at=None)
    garmin.add(*(a_run(300 + n, 10 * n + 1) for n in range(12)))
    now, results = NOW, []
    for _ in range(8):
        results.append(sync(on))
        now += timedelta(minutes=5)
        clock_at(now)
        if results[-1] == "ok":
            break
    assert results == ["more", "more", "more", "more", "ok"][-len(results):]
    assert garmin.downloaded() == [311 - n for n in range(12)]
    assert row(on).came_total == 12


def test_the_window_starts_at_the_newest_garmin_workout_known(athlete: Athlete, garmin: FakeGarmin) -> None:
    # A watch with a broken clock: a start in 2031 must not hide everything before it.
    store_all(athlete, run(days_ago(80), minutes=4), run(datetime(2031, 7, 15, 6, tzinfo=UTC), minutes=4),
              kind=ConnectionKind.GARMIN_EXPORT)
    store_all(athlete, run(days_ago(3), minutes=4), kind=ConnectionKind.STRAVA_ARCHIVE)
    run_jobs()
    garmin_sync_state.turn_on(athlete.pk, NOW)
    sync(athlete)
    first = min(details["startDate"] for kind, details in garmin.asked if kind == "list")
    assert date.fromisoformat(first) == days_ago(80).date() - timedelta(days=7)


# ------------------------------------------------------------------ pages


def test_every_page_is_read_when_there_is_something_new(on: Athlete, garmin: FakeGarmin) -> None:
    garmin.add(*(a_run(400 + n, n * 0.5) for n in range(45)))
    results = []
    while not results or results[-1] == "more":
        GarminSync.objects.update(next_at=NOW)
        results.append(sync(on))
    assert results[-1] == "ok"
    assert sorted(garmin.downloaded()) == [400 + n for n in range(45)]
    starts = [int(details["start"]) for kind, details in garmin.asked if kind == "list"]
    # The first stretch holds two; and only an empty page is the end of a stretch.
    assert set(starts) == {0, 2, 20, 40, 43}


def test_a_server_that_sends_the_same_page_for_ever_is_not_followed(on: Athlete, garmin: FakeGarmin) -> None:
    one = [a_run(500 + n, 1 + n * 0.1).entry() for n in range(20)]
    garmin.always["list"] = Answer(200, json.dumps(one).encode())
    sync(on)
    assert garmin.count("list") <= 4


# ------------------------------------------------------------------ what is here already


def test_a_workout_of_the_export_is_neither_downloaded_nor_doubled(athlete: Athlete, garmin: FakeGarmin,
                                                                   tmp_path: Path, clock_at: Clock) -> None:
    """The whole made-up export goes in by the real importer; then Garmin's list holds every one of its
    workouts, and one more. Only that one is asked for."""
    from test_training_garmin_import import _unpacked, real_run

    unpacked = _unpacked(tmp_path)
    real_run(unpacked.folder)
    run_jobs()
    known = SourceRecord.objects.of(athlete).filter(connection__kind=ConnectionKind.GARMIN_EXPORT.value)
    assert known.count() > 8
    before = Activity.objects.of(athlete).count()
    starts = {record.source_id: (record.raw_file.read_start if record.raw_file is not None
                                 else record.activity.start_time) for record in known}
    newest = max(start for start in starts.values() if start is not None)
    clock_at(newest + timedelta(hours=20))
    for source_id, start in starts.items():
        garmin.add(workout(int(source_id), start or newest, run(start or newest, minutes=4)))
    garmin.add(workout(990, newest + timedelta(hours=9), run(newest + timedelta(hours=9), minutes=4)))
    garmin_sync_state.turn_on(athlete.pk, newest)
    assert sync(athlete) == "ok"
    run_jobs()
    assert row(athlete).counts["listed"] == len(starts) + 1  # they were all in the list it read
    assert garmin.downloaded() == [990]
    assert Activity.objects.of(athlete).count() == before + 1


def test_a_workout_that_came_from_strava_first_is_one_workout(on: Athlete, garmin: FakeGarmin) -> None:
    """The same bytes, and the same recording in other bytes: both merge as the exports' do, and Garmin's copy
    wins the second."""
    same, other = days_ago(3), days_ago(5)
    strava_copy = ride(other, minutes=9)
    store_all(on, run(same, minutes=4), strava_copy, kind=ConnectionKind.STRAVA_ARCHIVE)
    run_jobs()
    garmin.add(workout(601, same, run(same, minutes=4)), workout(602, other, ride(other, minutes=10)))
    assert sync(on) == "ok"
    run_jobs()
    assert Activity.objects.of(on).count() == 2
    assert row(on).counts["had"] == 1
    assert row(on).counts["came"] == 1
    primary = ActivitySource.objects.of(on).get(primary=True, raw_file__source_id="602")
    assert primary.activity.sources.count() == 2
    assert set(names(on)) == {"601", "602"}


def test_a_workout_marked_not_training_stays_so_when_the_sync_brings_its_copy(on: Athlete,
                                                                              garmin: FakeGarmin) -> None:
    """Garmin's copy becomes the primary of the row he marked: his word stays, and it counts for nothing."""
    when = days_ago(3)
    store_all(on, ride(when, minutes=9), kind=ConnectionKind.STRAVA_ARCHIVE)
    run_jobs()
    marked = Activity.objects.of(on).get()
    processing.set_not_training(on.pk, marked.pk, True)
    run_jobs()
    garmin.add(workout(603, when, ride(when, minutes=10)))
    assert sync(on) == "ok"
    run_jobs()
    assert Activity.objects.of(on).get().pk == marked.pk
    assert ActivitySource.objects.of(on).get(primary=True).raw_file.source_id == "603"
    assert ActivityEdit.objects.of(on).get().not_training is True
    assert not MetricSnapshot.objects.of(on).exists()


def test_an_export_imported_after_the_sync_doubles_nothing(athlete: Athlete, garmin: FakeGarmin,
                                                           tmp_path: Path, clock_at: Clock) -> None:
    """The other order: what the sync brought is in the export he downloads later."""
    from test_training_garmin_import import _unpacked, real_run

    unpacked = _unpacked(tmp_path)
    export = unpacked.garmin
    here = [one for one in export.workouts
            if one.entry and one.file == "recording" and one.name_number == "id"]
    clock_at(max(one.start for one in here) + timedelta(hours=20))
    garmin.add(*(workout(export.ids[one.key], one.start, garmin_workout_fit(one, PERSONA)) for one in here))
    garmin_sync_state.turn_on(athlete.pk, NOW)
    assert sync(athlete) == "ok"
    run_jobs()
    came = Activity.objects.of(athlete).count()
    assert came >= 5
    real_run(unpacked.folder)
    run_jobs()
    alone = Athlete.objects.create(email="alone@example.invalid")
    import_one_for_real("garmin", unpacked.folder, "--athlete-id", str(alone.pk))
    run_jobs()
    assert Activity.objects.of(athlete).count() == Activity.objects.of(alone).count()
    assert [label for label, value in merge_entered.audit_lines(athlete.pk) if value != 0] == []


# ------------------------------------------------------------------ workouts without a recording


def by_hand(number: int, ago: float, **more: Any) -> Workout:
    return workout(number, days_ago(ago, 17), None, name="Gym", kind="strength_training", elapsed_s=2700.0,
                   distance_m=0.0, **more)


def test_a_workout_entered_by_hand_is_never_asked_for_and_only_counted_at_first(
        on: Athlete, garmin: FakeGarmin) -> None:
    garmin.add(a_run(101, 2), by_hand(102, 3))
    assert sync(on) == "ok"
    run_jobs()
    assert garmin.downloaded() == [101]
    assert Activity.objects.of(on).count() == 1  # four more files must agree on the units first
    assert garmin_sync_state.state_of(on.pk, NOW).no_file == 1


def test_it_becomes_a_workout_once_five_files_agree_on_the_lists_units(
        on: Athlete, garmin: FakeGarmin, clock_at: Clock) -> None:
    garmin.add(a_run(101, 2), by_hand(102, 3))
    sync(on)
    run_jobs()
    garmin.add(*(a_run(110 + n, n + 0.1) for n in range(4)))
    clock_at(NOW + HOUR)
    assert sync(on) == "ok"
    run_jobs()
    simple = Activity.objects.of(on).get(has_file=False)
    assert (simple.start_time, simple.family, simple.elapsed_s) == (days_ago(3, 17), "strength", 2700.0)
    assert names(on)["102"] == "Gym"
    assert row(on).counts["simple"] == 1
    assert not GarminSyncItem.objects.exists()
    # And it stays one: the next hour knows it.
    clock_at(NOW + 2 * HOUR)
    sync(on)
    assert Activity.objects.of(on).filter(has_file=False).count() == 1


def test_a_list_in_other_units_makes_no_workout(on: Athlete, garmin: FakeGarmin) -> None:
    """Were the list in milliseconds and centimetres, a workout would be a thousand times too long."""
    garmin.add(by_hand(102, 3))
    for n in range(8):
        one = a_run(110 + n, n + 0.1)
        one.changes = {"elapsedDuration": one.elapsed_s * 1000, "distance": one.distance_m * 100}
        garmin.add(one)
    assert sync(on) == "ok"
    run_jobs()
    assert not Activity.objects.of(on).filter(has_file=False).exists()
    assert row(on).units_backed is False


def test_a_file_without_samples_is_not_stored(on: Athlete, garmin: FakeGarmin) -> None:
    start = days_ago(4)
    empty = no_samples_fit(Scenario((Leg(1200, 3.0, 140),), "running", start=start, origin=(46.2, 14.1)))
    garmin.add(workout(130, start, empty, elapsed_s=1200.0, distance_m=3600.0),
               *(a_run(110 + n, n + 0.1) for n in range(5)))
    assert sync(on) == "ok"
    run_jobs()
    assert RawFile.objects.of(on).count() == 5
    assert Activity.objects.of(on).get(has_file=False).start_time == start


# ------------------------------------------------------------------ Garmin says no


@pytest.mark.parametrize(("where", "answer", "result"), [
    ("token", Answer(401), "key_rejected"), ("token", Answer(403), "forbidden"),
    ("list", Answer(403), "forbidden"), ("list", Answer(401), "token_rejected"),
    ("list", Answer(429), "rate_limited"), ("token", Answer(429), "rate_limited"),
])
def test_after_a_refusal_nothing_is_asked_and_the_wait_grows(
        on: Athlete, garmin: FakeGarmin, clock_at: Clock, where: str, answer: Answer, result: str) -> None:
    """The waits are 1, 2, 4, 8, 16 and then 24 hours. In between, neither the five-minute job nor "Sync now"
    asks Garmin anything, also in a worker started again (nothing is kept in memory)."""
    garmin.always[where] = answer
    now = NOW
    for hours in (1, 2, 4, 8, 16, 24, 24):
        assert sync(on) == result
        garmin.forget()
        assert row(on).hold_until == now + hours * HOUR
        for part in (0.1, 0.5, 0.99):
            clock_at(now + part * hours * HOUR)
            assert sync(on) is None
            with pytest.raises(garmin_sync_state.SyncRefused) as caught:
                garmin_sync_state.ask(on.pk, now + part * hours * HOUR)
            assert caught.value.why == "sync_waiting"
        assert garmin.asked == []
        now += hours * HOUR
        clock_at(now)
    assert row(on).failing_since == NOW
    garmin.always.clear()
    assert sync(on) == "ok"
    assert (row(on).refusals, row(on).failing_since, row(on).hold_until) == (0, None, None)


def test_the_wait_garmin_asks_for_is_kept(on: Athlete, garmin: FakeGarmin, clock_at: Clock) -> None:
    garmin.plan["list"] = [Answer(429, retry_after="18000")]  # five hours
    assert sync(on) == "rate_limited"
    assert row(on).hold_until == NOW + 5 * HOUR
    clock_at(NOW + 4.9 * HOUR)
    assert sync(on) is None


def test_a_wait_named_in_a_failing_answer_holds_for_sync_now_too(on: Athlete, garmin: FakeGarmin) -> None:
    garmin.plan["list"] = [Answer(503, retry_after="7200")]
    assert sync(on) == "service_unavailable"
    with pytest.raises(garmin_sync_state.SyncRefused):
        garmin_sync_state.ask(on.pk, NOW + HOUR)


@pytest.mark.parametrize("answer", [Answer(500), Answer(503), Answer(200, cut=True), Answer(200, hang=1.6),
                                    Answer(200, b"<html>BODYMARKER</html>"), Answer(200, b'{"a": 1}'),
                                    Answer(200, b'[{"other": 1}]'), Answer(302)],
                         ids=["500", "503", "cut", "timeout", "html", "object", "other-shape", "redirect"])
def test_a_failing_list_is_tried_later_and_later(on: Athlete, garmin: FakeGarmin, clock_at: Clock,
                                                 answer: Answer) -> None:
    now = NOW
    for hours in (1, 2, 4, 6, 6):
        garmin.plan["list"] = [answer]
        result = sync(on)
        assert result is not None
        assert result not in SYNC_FINE
        assert row(on).next_at == now + hours * HOUR
        clock_at(now + hours * HOUR - timedelta(minutes=1))
        assert sync(on) is None
        now += hours * HOUR
        clock_at(now)
    assert garmin.count("list") == 5
    assert sync(on) == "ok"


def test_a_new_key_lifts_the_wait_of_a_refused_one(on: Athlete, garmin: FakeGarmin, clock_at: Clock,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """The key ran out; he puts in a new one, and the worker is started again with it."""
    garmin.keys = {"a-new-key"}
    garmin.add(a_run(101, 1))
    assert sync(on) == "key_rejected"
    clock_at(NOW + timedelta(minutes=10))
    assert sync(on) is None
    monkeypatch.setenv(garmin_sync.KEY_VARIABLE, "a-new-key")
    assert sync(on) == "ok"
    assert garmin.downloaded() == [101]


def test_a_new_key_does_not_lift_a_wait_for_too_many_requests(on: Athlete, garmin: FakeGarmin,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    garmin.plan["list"] = [Answer(429)]
    sync(on)
    monkeypatch.setenv(garmin_sync.KEY_VARIABLE, "a-new-key")
    assert sync(on) is None


def test_without_a_key_nothing_is_asked(on: Athlete, garmin: FakeGarmin, clock_at: Clock,
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(garmin_sync.KEY_VARIABLE)
    assert sync(on) == "no_key"
    assert row(on).failing_since == NOW
    clock_at(NOW + timedelta(minutes=5))
    assert sync(on) == "no_key"
    assert (garmin.asked, row(on).last_run_at) == ([], NOW)
    monkeypatch.setenv(garmin_sync.KEY_VARIABLE, KEY)
    assert sync(on) == "ok"  # as soon as there is one


def test_a_token_that_runs_out_halfway_is_renewed_once(on: Athlete, garmin: FakeGarmin) -> None:
    garmin.add(a_run(101, 1), a_run(102, 2), a_run(103, 3))
    garmin.plan["download"] = [None, Answer(401)]
    assert sync(on) == "ok"
    assert garmin.count("token") == 2
    assert row(on).came_total == 3


def test_a_key_refused_halfway_keeps_what_came_and_goes_on_later(on: Athlete, garmin: FakeGarmin,
                                                                 clock_at: Clock) -> None:
    garmin.add(a_run(101, 3), a_run(102, 2), a_run(103, 1))
    garmin.plan["download"] = [None, Answer(401)]
    garmin.plan["token"] = [None, Answer(401)]
    assert sync(on) == "key_rejected"
    assert (row(on).came_total, list(names(on))) == (1, ["101"])
    clock_at(NOW + HOUR)
    assert sync(on) == "ok"
    assert garmin.downloaded() == [101, 102, 102, 103]
    assert row(on).came_total == 3


# ------------------------------------------------------------------ one workout that doesn't come


BAD: dict[str, tuple[Answer, str]] = {
    "not there": (Answer(404), "not_found"),
    "failing": (Answer(500), "service_unavailable"),
    "cut off": (Answer(200, zipped({"1_x.fit": b"x" * 5000}), cut=True), "network_error"),
    "too slow": (Answer(200, hang=1.6), "network_error"),
    "a broken zip": (Answer(200, b"PK\x03\x04" + b"BODYMARKER" * 40), "download_not_a_file"),
    "a zip cut short": (Answer(200, zipped({"1_x.fit": os.urandom(4000)})[:2000]), "download_not_a_file"),
    "nothing": (Answer(200, b""), "download_not_a_file"),
    "a page": (Answer(200, b"<html>BODYMARKER</html>"), ITEM_NO_WORKOUT_FILE),
    "a zip without a workout": (Answer(200, zipped({"x.txt": b"BODYMARKER"})), ITEM_NO_WORKOUT_FILE),
    "too many files": (Answer(200, zipped({f"{n}.fit": b"x" for n in range(30)})), "download_too_large"),
}


@pytest.mark.parametrize("kind", BAD)
def test_a_download_that_fails_holds_up_no_other_and_is_given_up_at_last(
        on: Athlete, garmin: FakeGarmin, clock_at: Clock, kind: str) -> None:
    answer, code = BAD[kind]
    garmin.add(a_run(101, 3), a_run(102, 2), a_run(103, 1))
    garmin.always["download:101"] = answer
    assert sync(on) == "ok"
    run_jobs()
    assert set(names(on)) == {"102", "103"}
    item = GarminSyncItem.objects.of(on).get()
    assert (item.source_id, item.status, item.code, item.tries) == ("101", "retry", code, 1)
    now = NOW
    for hours, tries in ((1, 2), (6, 3), (24, 4), (72, 5)):
        now += hours * HOUR
        clock_at(now)
        GarminSync.objects.update(next_at=now, looked_back_on=now.date())
        assert sync(on) == "ok"
        assert GarminSyncItem.objects.of(on).get().tries == tries
    assert garmin.downloaded().count(101) == 5
    item = GarminSyncItem.objects.of(on).get()
    assert (item.status, item.next_try_at) == ("given_up", None)
    state = garmin_sync_state.state_of(on.pk, now)
    assert [(one.start, one.name, one.code) for one in state.missed] == [(days_ago(3), "Morning run", code)]
    # Not again by itself; "Sync now" tries once more, and it comes.
    clock_at(now + 3 * HOUR)
    sync(on)
    assert garmin.downloaded().count(101) == 5
    garmin.always.clear()
    clock_at(now + 4 * HOUR)
    garmin_sync_state.ask(on.pk, now + 4 * HOUR)
    assert sync(on) == "ok"
    assert set(names(on)) == {"101", "102", "103"}
    assert not GarminSyncItem.objects.exists()


def test_garmin_failing_download_after_download_ends_the_run(on: Athlete, garmin: FakeGarmin) -> None:
    garmin.add(*(a_run(100 + n, n + 0.1) for n in range(8)))
    garmin.always["download"] = Answer(503)
    assert sync(on) == "service_unavailable"
    assert garmin.count("download") == 2


def test_a_forbidden_download_ends_the_run_but_never_blocks_the_others_for_good(
        on: Athlete, garmin: FakeGarmin, clock_at: Clock) -> None:
    garmin.add(a_run(101, 3), a_run(102, 2))
    garmin.always["download:101"] = Answer(403)
    assert sync(on) == "forbidden"
    clock_at(NOW + HOUR)
    sync(on)
    assert set(names(on)) == {"102"}


def test_the_file_of_another_workout_is_not_stored(on: Athlete, garmin: FakeGarmin) -> None:
    other = run(days_ago(9), minutes=4)
    garmin.add(workout(101, days_ago(3), other, member="777_ACTIVITY.fit"),
               workout(102, days_ago(4), other, member="activity.fit"))
    assert sync(on) == "ok"
    assert not RawFile.objects.exists()
    assert set(GarminSyncItem.objects.values_list("code", flat=True)) == {ITEM_NOT_THE_WORKOUT}


def test_a_start_he_changed_in_garmin_is_still_his_workout(on: Athlete, garmin: FakeGarmin) -> None:
    """The file is named after the id he asked for: Garmin's list may say another start."""
    garmin.add(workout(101, days_ago(3), run(days_ago(3, 9), minutes=4)))
    assert sync(on) == "ok"
    assert set(names(on)) == {"101"}


def test_an_odd_file_that_breaks_the_reading_holds_up_no_other(on: Athlete, garmin: FakeGarmin,
                                                              monkeypatch: pytest.MonkeyPatch,
                                                              caplog: pytest.LogCaptureFixture) -> None:
    real = garmin_sync.pick

    def breaks(files: Any, number: int, start: datetime | None) -> Any:
        if number == 101:
            raise ZeroDivisionError("VALUEMARKER")
        return real(files, number, start)

    monkeypatch.setattr(garmin_sync, "pick", breaks)
    garmin.add(a_run(101, 3), a_run(102, 2))
    assert sync(on) == "ok"
    assert set(names(on)) == {"102"}
    assert GarminSyncItem.objects.get().code == "internal_error"
    assert "ZeroDivisionError" in caplog.text
    assert "VALUEMARKER" not in caplog.text


# ------------------------------------------------------------------ stopping, two at once, being killed


def test_the_worker_stopping_ends_it_before_the_next_request(on: Athlete, garmin: FakeGarmin,
                                                             clock_at: Clock) -> None:
    garmin.add(a_run(101, 3), a_run(102, 2), a_run(103, 1))
    assert sync(on, stop=lambda: garmin.count("download") >= 1) == "stopped"
    assert garmin.downloaded() == [101]
    assert row(on).failing_since is None
    clock_at(NOW + timedelta(minutes=5))
    assert sync(on) == "ok"
    assert garmin.downloaded() == [101, 102, 103]


def test_turned_off_halfway_it_stops(on: Athlete, garmin: FakeGarmin,
                                     monkeypatch: pytest.MonkeyPatch) -> None:
    garmin.add(a_run(101, 3), a_run(102, 2))
    real = store.store_file

    def off(*args: Any, **kwargs: Any) -> Any:
        garmin_sync_state.turn_off(on.pk)
        return real(*args, **kwargs)

    monkeypatch.setattr(store, "store_file", off)
    assert sync(on) == "stopped"
    assert garmin.downloaded() == [101]
    assert sync(on) is None


def test_a_run_ends_in_time_and_goes_on_in_the_next(on: Athlete, garmin: FakeGarmin,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter(range(0, 10_000, 15))  # every look at the clock is 15 seconds later
    monkeypatch.setattr(garmin_sync, "time",
                        SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda s: None))
    garmin.add(*(a_run(100 + n, n + 0.1) for n in range(8)))
    assert sync(on) == "more"
    assert 0 < garmin.count("download") < 4
    assert row(on).next_at == NOW + garmin_sync.SOON


def test_there_is_a_pause_before_every_request_but_the_first(on: Athlete, garmin: FakeGarmin,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []
    monkeypatch.setattr(garmin_sync, "PAUSE_S", 1.0)
    monkeypatch.setattr(garmin_sync, "time", SimpleNamespace(monotonic=lambda: 0.0, sleep=slept.append))
    garmin.add(a_run(101, 3), a_run(102, 2))
    assert sync(on) == "ok"
    # Two list requests (32 days are two stretches) and two downloads.
    assert slept == [1.0] * (garmin.count("list") + garmin.count("download") - 1)


@pytest.mark.django_db(transaction=True)
def test_never_two_at_once(no_job_left: None, on: Athlete, garmin: FakeGarmin) -> None:
    settings = connection.settings_dict
    other = psycopg.connect(host=settings["HOST"], dbname=settings["NAME"], user=settings["USER"])
    try:
        other.execute("SELECT pg_advisory_lock(%s::integer, %s::integer)", [locks.SYNC_LOCK, on.pk])
        other.commit()
        assert sync(on) is None
        assert garmin.asked == []
    finally:
        other.close()  # the other worker was killed: PostgreSQL lets go of its lock
    for _ in range(50):
        if (result := sync(on)) is not None:
            break
    assert result == "ok"


class Killed(BaseException):
    pass


def dies_at(monkeypatch: pytest.MonkeyPatch, *numbers: int) -> None:
    """The worker is killed (say, by the memory killer) each time it reads one of these."""
    real = garmin_sync.pick

    def deadly(files: Any, number: int, start: datetime | None) -> Any:
        if number in numbers:
            raise Killed
        return real(files, number, start)

    monkeypatch.setattr(garmin_sync, "pick", deadly)


def test_a_file_that_kills_the_worker_is_given_up_and_holds_up_no_other(
        on: Athlete, garmin: FakeGarmin, clock_at: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review M2: it was fetched again every five minutes, for ever, and the page said "Syncing now"."""
    garmin.add(a_run(101, 3), a_run(102, 2), a_run(103, 1))
    dies_at(monkeypatch, 101)
    deaths = 0
    for minute in range(0, 24 * 60 * 6, 5):
        clock_at(NOW + timedelta(minutes=minute))
        try:
            sync(on)
        except Killed:
            deaths += 1
    assert deaths == garmin.downloaded().count(101) == 5
    assert set(names(on)) == {"102", "103"}
    now = NOW + timedelta(days=6)
    state = garmin_sync_state.state_of(on.pk, now)
    assert [(one.name, one.code) for one in state.missed] == [("Morning run", "internal_error")]
    assert (state.result, state.failing_since, state.running) == ("ok", None, False)


def test_a_run_killed_once_goes_on_and_looks_like_no_trouble(
        on: Athlete, garmin: FakeGarmin, clock_at: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    """A power cut in the middle of a download: that workout comes an hour later, the others at once."""
    garmin.add(a_run(101, 3), a_run(102, 2))
    with monkeypatch.context() as patch:
        dies_at(patch, 101)
        with pytest.raises(Killed):
            sync(on)
    seen = []
    for minute in (0, 1, 3, 5, 6):
        now = NOW + timedelta(minutes=minute)
        clock_at(now)
        if minute:
            sync(on)
        state = garmin_sync_state.state_of(on.pk, now)
        seen.append((state.result, state.failing_since))
        assert not garmin_sync_state.failing(on.pk, now)
    assert seen == [("", None)] * 3 + [("ok", None)] * 2
    assert set(names(on)) == {"102"}
    assert garmin_sync_state.state_of(on.pk, NOW).retrying == 1
    clock_at(NOW + timedelta(minutes=66))
    assert sync(on) == "ok"
    assert set(names(on)) == {"101", "102"}


def test_a_sync_that_is_killed_each_time_waits_longer_and_counts_as_failing(
        on: Athlete, garmin: FakeGarmin, clock_at: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    """Not one workout's fault: the whole run dies each time."""
    def killed(*args: Any, **kwargs: Any) -> Any:
        raise Killed

    monkeypatch.setattr(garmin_sync._Run, "again", killed)
    begun = []
    for minute in range(0, 26 * 60, 5):
        clock_at(NOW + timedelta(minutes=minute))
        try:
            sync(on)
        except Killed:
            begun.append(minute)
    assert begun[:2] == [0, 5]
    assert [round((b - a) / 60) for a, b in pairwise(begun)] == [0, 1, 2, 4, 6, 6, 6]
    now = NOW + timedelta(hours=26)
    assert garmin_sync_state.failing(on.pk, now)
    state = garmin_sync_state.state_of(on.pk, now)
    assert (state.result, state.failing_since) == ("internal_error", NOW + timedelta(minutes=10))
    assert state.last_run == NOW + timedelta(minutes=begun[-1])  # when it began: it is said, not "never"
    monkeypatch.undo()


def test_a_sync_that_never_gets_to_its_run_counts_as_failing_a_day_after_its_hour(
        on: Athlete, garmin: FakeGarmin, clock_at: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review A, A1: the job fails before it can write how it went, so the row still says "ok"."""
    garmin.add(a_run(101, 2))
    assert sync(on) == "ok"
    assert row(on).next_at == NOW + HOUR

    def broken(*args: Any) -> bool:
        raise RuntimeError

    monkeypatch.setattr(garmin_sync, "_due", broken)
    for hour in range(1, 72, 7):
        clock_at(NOW + hour * HOUR)
        with pytest.raises(RuntimeError):
            sync(on)
    assert row(on).result == "ok"
    for after, told in ((25 * HOUR, False), (25 * HOUR + timedelta(minutes=1), True), (72 * HOUR, True)):
        assert garmin_sync_state.failing(on.pk, NOW + after) is told, after
        assert garmin_sync_state.status(NOW + after).failing is told, after
    # Off is no trouble; on again after a long time is none either, until a day has gone by without a run.
    garmin_sync_state.turn_off(on.pk)
    assert not garmin_sync_state.failing(on.pk, NOW + 72 * HOUR)
    garmin_sync_state.turn_on(on.pk, NOW + 72 * HOUR)
    assert not garmin_sync_state.failing(on.pk, NOW + 96 * HOUR)
    assert garmin_sync_state.failing(on.pk, NOW + 97 * HOUR)


def test_a_first_sync_that_never_begins_counts_as_failing_too(on: Athlete) -> None:
    assert not garmin_sync_state.failing(on.pk, NOW + 24 * HOUR)
    assert garmin_sync_state.failing(on.pk, NOW + 25 * HOUR)


def test_a_wait_garmin_asked_for_is_not_an_overdue_sync(on: Athlete, garmin: FakeGarmin) -> None:
    garmin.always["list"] = Answer(429, retry_after=str(3 * 86_400))
    assert sync(on) == "rate_limited"
    held = row(on).hold_until
    assert held is not None
    assert held >= NOW + 72 * HOUR
    GarminSync.objects.update(failing_since=None)  # only the overdue rule is looked at here
    assert not garmin_sync_state.failing(on.pk, NOW + 60 * HOUR)
    assert garmin_sync_state.failing(on.pk, held + 25 * HOUR)


def test_one_power_cut_during_an_outage_is_one_cut_off(
        on: Athlete, garmin: FakeGarmin, clock_at: Clock, monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    """Review A, C1: five answers that never came, then one run that was killed."""
    garmin.always["list"] = Answer(503)
    ended = hours(on, clock_at, NOW, 16)
    assert ended == ["service_unavailable"] * len(ended)
    assert row(on).outages == len(ended) >= 4
    later = row(on).next_at
    assert later is not None

    def killed(*args: Any, **kwargs: Any) -> Any:
        raise Killed

    clock_at(later)
    with monkeypatch.context() as patch:
        patch.setattr(garmin_sync._Run, "again", killed)
        garmin.always.clear()
        with pytest.raises(Killed):
            sync(on)
    clock_at(later + timedelta(minutes=5))
    assert sync(on) == "ok"  # at the next look, not hours later
    assert "times in a row" not in caplog.text


def test_the_page_doesnt_count_the_one_that_is_being_fetched(
        on: Athlete, garmin: FakeGarmin, monkeypatch: pytest.MonkeyPatch) -> None:
    garmin.add(a_run(101, 3), a_run(102, 2))
    garmin.always["download:101"] = Answer(404)
    seen: list[tuple[bool, int, int]] = []
    real = garmin_sync.pick

    def look(files: Any, number: int, start: datetime | None) -> Any:
        state = garmin_sync_state.state_of(on.pk, NOW)
        seen.append((state.running, state.retrying, GarminSyncItem.objects.count()))
        return real(files, number, start)

    monkeypatch.setattr(garmin_sync, "pick", look)
    assert sync(on) == "ok"
    assert seen == [(True, 1, 2)]  # 101 has failed, 102 is on its way


@pytest.mark.parametrize("trouble", ["the disk", "the database", "the login"])
def test_our_own_trouble_is_no_workouts_try(on: Athlete, garmin: FakeGarmin, clock_at: Clock,
                                            monkeypatch: pytest.MonkeyPatch, trouble: str) -> None:
    """A disk that is full for days must not give up the workouts one after the other."""
    garmin.add(a_run(101, 3), a_run(102, 2))
    with monkeypatch.context() as patch:
        def broken(*args: Any, **kwargs: Any) -> Any:
            raise OSError(28, "PATHMARKER") if trouble == "the disk" else OperationalError("TEXTMARKER")

        if trouble == "the login":
            garmin.always["download"] = Answer(429)
        else:
            patch.setattr(store, "store_file", broken)
        results = hours(on, clock_at, NOW, 24 * 5)
    assert 5 < len(results) < 30
    assert not GarminSyncItem.objects.exists()
    garmin.always.clear()
    hours(on, clock_at, NOW + timedelta(days=5), 24)
    assert set(names(on)) == {"101", "102"}


# ------------------------------------------------------------------ one workout's own fault


def test_a_title_with_half_an_emoji_is_no_title(on: Athlete, garmin: FakeGarmin, clock_at: Clock) -> None:
    """Review M1: a title cut in the middle of an emoji can't be stored. The sync failed at it for ever."""
    garmin.add(a_run(101, 3, name="Run \ud83c"), a_run(102, 2, name="Run \U0001f3c3"), by_hand(103, 1))
    garmin.workouts[103].name = "\udfc3 Gym"
    assert sync(on) == "ok"
    assert names(on) == {"101": "", "102": "Run \U0001f3c3"}
    assert GarminSyncItem.objects.get(source_id="103").name == ""


@pytest.mark.parametrize("where", ["its title", "its file", "its record"])
def test_whatever_is_wrong_with_one_workout_holds_up_no_other(
        on: Athlete, garmin: FakeGarmin, clock_at: Clock, monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture, where: str) -> None:
    garmin.add(a_run(101, 3, name="Run \ud83c"), a_run(102, 2), a_run(103, 1))
    if where == "its title":  # as if the rule of the names let it through
        monkeypatch.setattr(garmin_api, "checked_source_name", lambda text: SimpleNamespace(stored=text))
    elif where == "its file":
        real = store.store_file

        def store_file(athlete: Athlete, data: bytes, batch: ImportBatch, *, source_id: str = "") -> Any:
            if source_id == "101":
                raise ValueError("VALUEMARKER")
            return real(athlete, data, batch, source_id=source_id)

        monkeypatch.setattr(store, "store_file", store_file)
    else:
        real_record = garmin_sync._Run._record

        def record(self: Any, one: Any, raw_file_id: int) -> None:
            if one.number == 101:
                raise ValueError("VALUEMARKER")
            real_record(self, one, raw_file_id)

        monkeypatch.setattr(garmin_sync._Run, "_record", record)
    assert set(hours(on, clock_at, NOW, 24 * 6)) == {"ok"}
    assert set(names(on)) == {"102", "103"}
    item = GarminSyncItem.objects.get()
    assert (item.source_id, item.status, item.code) == ("101", "given_up", "internal_error")
    assert garmin.downloaded().count(101) <= 5
    assert "MARKER" not in caplog.text
    assert "\\ud83c" not in ascii(caplog.text)


def test_of_two_files_of_the_workout_the_fit_file_is_taken(on: Athlete, garmin: FakeGarmin) -> None:
    start = days_ago(3)
    garmin.add(a_run(101, 3))
    garmin.always["download:101"] = Answer(200, zipped({
        "101_ACTIVITY.tcx": run(start, minutes=4, fmt="tcx"), "101_ACTIVITY.fit": run(start, minutes=4)}))
    assert sync(on) == "ok"
    assert RawFile.objects.get().format == "fit"


# ------------------------------------------------------------------ a list that isn't what was asked for


def test_an_empty_answer_is_no_empty_list(on: Athlete, garmin: FakeGarmin, clock_at: Clock) -> None:
    """Review S1: 200 with nothing in it closed a gap of months for good."""
    GarminSync.objects.of(on).update(synced_to=(NOW - timedelta(days=120)).date())
    garmin.add(*(a_run(300 + n, 10 * n + 1) for n in range(12)))
    garmin.plan["list"] = [Answer(200, b"")] * 3
    assert sync(on) == "bad_response"
    assert row(on).window_from == (NOW - timedelta(days=141)).date()
    hours(on, clock_at, NOW + HOUR, 24)
    assert len(names(on)) == 12


def test_204_is_an_empty_list(on: Athlete, garmin: FakeGarmin) -> None:
    garmin.always["list"] = Answer(204, b"")
    assert sync(on) == "ok"


@pytest.mark.parametrize(("known", "result"), [(2, "ok"), (3, "bad_response")])
def test_an_empty_list_of_days_that_hold_workouts_is_odd(
        athlete: Athlete, garmin: FakeGarmin, known: int, result: str) -> None:
    """One or two he may have deleted at Garmin; three are too many for that."""
    store_all(athlete, *(run(days_ago(60 + n), minutes=4) for n in range(known)),
              kind=ConnectionKind.GARMIN_EXPORT)
    store_all(athlete, *(run(days_ago(63 + n), minutes=4) for n in range(3)),
              kind=ConnectionKind.STRAVA_ARCHIVE)  # says nothing about Garmin's list
    run_jobs()
    garmin_sync_state.turn_on(athlete.pk, NOW)
    garmin.always["list"] = Answer(200, b"[]")
    assert sync(athlete) == result


def test_a_server_with_smaller_pages_loses_nothing(on: Athlete, garmin: FakeGarmin, clock_at: Clock) -> None:
    """Review S4: a short page is not the last one."""
    garmin.page_limit = 10
    garmin.add(*(a_run(400 + n, 1 + n * 0.7) for n in range(30)))
    hours(on, clock_at, NOW, 2)
    assert len(names(on)) == 30
    assert garmin_sync.look(on.pk)["here already"] == 30


def test_workouts_of_other_days_are_left_out_and_counted(on: Athlete, garmin: FakeGarmin,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    garmin.add(a_run(101, 2), a_run(102, 400), a_run(103, 900))
    real = garmin._page
    monkeypatch.setattr(garmin, "_page", lambda query: real({**query, "startDate": "0", "endDate": "9"}))
    assert sync(on) == "ok"
    assert set(names(on)) == {"101"}
    assert row(on).counts["outside"] >= 2
    assert garmin_sync.look(on.pk)["of other days"] >= 2


def test_days_left_out_of_account_are_paged_through_not_believed(
        on: Athlete, garmin: FakeGarmin, clock_at: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    """The old days of a gap: the list begins with newer workouts, and that is not the end of those days."""
    GarminSync.objects.of(on).update(synced_to=(NOW - timedelta(days=120)).date())
    garmin.add(*(a_run(300 + n, 2.5 * n + 1) for n in range(60)))
    real = garmin._page
    monkeypatch.setattr(garmin, "_page", lambda query: real({**query, "startDate": "0", "endDate": "9"}))
    hours(on, clock_at, NOW, 12)
    first = NOW - timedelta(days=141)
    assert set(names(on)) >= {str(one.number) for one in garmin.workouts.values() if one.start > first}


# ------------------------------------------------------------------ a slow Garmin, and a clock that was wrong


@pytest.fixture
def slow(garmin: FakeGarmin, monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Every answer takes so many seconds (by the run's own clock: nobody waits)."""
    ticks = [0.0]
    make = garmin_sync.make_client

    def set_to(seconds: float) -> None:
        def client(value: str) -> GarminClient:
            made = make(value)
            real = made._transport

            def transport(*args: Any, **kwargs: Any) -> Any:
                ticks[0] += seconds
                return real(*args, **kwargs)

            monkeypatch.setattr(made, "_transport", transport)
            return made

        monkeypatch.setattr(garmin_sync, "time",
                            SimpleNamespace(monotonic=lambda: ticks[0], sleep=lambda s: None))
        monkeypatch.setattr(garmin_sync, "make_client", client)

    return set_to


@pytest.mark.parametrize("seconds", [21, 45])
def test_a_slow_garmin_brings_one_workout_a_run_all_the_same(
        on: Athlete, garmin: FakeGarmin, clock_at: Clock, slow: Callable[[float], None],
        seconds: float) -> None:
    """Review S2: the list alone took the run's time, and nothing ever came."""
    garmin.add(*(a_run(400 + n, 2 + n * 0.9) for n in range(28)))
    slow(seconds)
    hours(on, clock_at, NOW, 12)
    assert len(names(on)) == 28


def test_a_garmin_so_slow_that_nothing_comes_counts_as_an_outage(
        on: Athlete, garmin: FakeGarmin, clock_at: Clock, slow: Callable[[float], None]) -> None:
    """A long list of known workouts, each page as slow as it can be: the run never gets to its end."""
    garmin.add(*(a_run(400 + n, 2 + n * 0.2) for n in range(90)))
    hours(on, clock_at, NOW, 2)
    assert len(names(on)) == 90
    GarminSync.objects.update(looked_back_on=None, next_at=None)
    slow(59)
    garmin.forget()
    now = NOW + timedelta(days=1)
    results = hours(on, clock_at, now, 26)
    assert set(results) == {"service_unavailable"}
    assert len(results) <= 8
    assert garmin_sync_state.failing(on.pk, now + timedelta(hours=26))


def test_a_clock_that_was_wrong_once_stops_nothing(on: Athlete, garmin: FakeGarmin,
                                                   clock_at: Clock) -> None:
    """Review S3: 400 days ahead for one run, then right again."""
    garmin.add(a_run(101, 3), a_run(103, 2))
    garmin.always["download:103"] = Answer(500)
    ahead = NOW + timedelta(days=400)
    GarminSync.objects.update(window_from=days_ago(20).date())
    clock_at(ahead)
    sync(on)
    state = garmin_sync_state.state_of(on.pk, NOW)
    assert (state.running, state.next_run, state.hold_until) == (False, None, None)
    garmin_sync_state.ask(on.pk, NOW)  # not "too soon"
    garmin_sync_state.turn_off(on.pk)
    garmin_sync_state.turn_on(on.pk, NOW)
    assert row(on).next_at == NOW
    garmin.always.clear()
    garmin.add(a_run(102, 0))
    assert hours(on, clock_at, NOW, 3) == ["ok"] * 3
    assert set(names(on)) == {"101", "102", "103"}


def test_a_wait_written_by_a_wrong_clock_holds_nothing(on: Athlete, garmin: FakeGarmin,
                                                       clock_at: Clock) -> None:
    garmin.plan["list"] = [Answer(429)]
    clock_at(NOW + timedelta(days=400))
    assert sync(on) == "rate_limited"
    clock_at(NOW)
    assert sync(on) == "ok"
    # The longest wait there is still holds.
    garmin.plan["list"] = [Answer(429, retry_after=str(7 * 86400))]
    clock_at(NOW + HOUR)
    assert sync(on) == "rate_limited"
    clock_at(NOW + timedelta(days=7))
    assert sync(on) is None


@pytest.mark.parametrize("where", ["store", "record"])
def test_killed_between_the_steps_nothing_is_lost_or_doubled(on: Athlete, garmin: FakeGarmin, clock_at: Clock,
                                                             monkeypatch: pytest.MonkeyPatch,
                                                             where: str) -> None:
    """``store``: the file is stored and its job saved, its record is not; ``record``: both are, the job never
    ran. The next run doesn't ask for it again, gives it its title, and the file is processed once."""
    garmin.add(a_run(101, 3, name="Before the crash"), a_run(102, 2))
    real = garmin_sync._Run._record

    def killed(self: Any, one: Any, raw_file_id: int) -> None:
        if where == "record":
            real(self, one, raw_file_id)
        raise Killed

    monkeypatch.setattr(garmin_sync._Run, "_record", killed)
    with pytest.raises(Killed):
        sync(on)
    monkeypatch.setattr(garmin_sync._Run, "_record", real)
    assert row(on).started_at == NOW
    clock_at(NOW + timedelta(minutes=10))
    assert sync(on) == "ok"
    run_jobs()
    assert garmin.downloaded() == [101, 102]
    assert names(on) == {"101": "Before the crash", "102": "Morning run"}
    assert Activity.objects.of(on).count() == 2
    assert set(ImportBatch.objects.of(on).values_list("status", flat=True)) == {"done"}


@pytest.mark.parametrize("before", ["never ran", "sync now", "a new key"])
def test_a_killed_runs_job_run_again_asks_nothing_until_minutes_later(
        athlete: Athlete, garmin: FakeGarmin, clock_at: Clock, monkeypatch: pytest.MonkeyPatch,
        before: str) -> None:
    """A dead worker's job is put back when the next worker starts. A worker that dies each time (say, out of
    memory) must not ask Garmin each time; and what was asked for is not lost."""
    garmin.add(a_run(101, 3))
    garmin_sync_state.turn_on(athlete.pk, NOW)
    now = NOW
    if before == "sync now":
        assert sync(athlete) == "ok"
        now = NOW + timedelta(minutes=10)
        garmin_sync_state.ask(athlete.pk, now)
    if before == "a new key":
        garmin.plan["token"] = [Answer(401)]
        assert sync(athlete) == "key_rejected"
        monkeypatch.setenv(garmin_sync.KEY_VARIABLE, KEY + "-other")
        garmin.keys.add(KEY + "-other")
        now = NOW + timedelta(minutes=1)
    clock_at(now)
    garmin.forget()

    def killed(*args: Any, **kwargs: Any) -> Any:
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(garmin_sync._Run, "days", killed)
        with pytest.raises(Killed):
            sync(athlete)
    for seconds in (1, 6, 30, 200):  # the job again, at each start of the worker, and the five-minute one
        clock_at(now + timedelta(seconds=seconds))
        garmin_sync.run_all()
        jobs.garmin_sync_now(cast("JobContext", SimpleNamespace(should_abort=lambda: False)), athlete.pk)
    assert garmin.asked == []
    clock_at(now + timedelta(minutes=5))
    garmin_sync.run_all()
    assert row(athlete).result == "ok"
    assert garmin.count("list") >= 1


def test_the_same_job_run_twice_syncs_once(athlete: Athlete, garmin: FakeGarmin) -> None:
    garmin.add(a_run(101, 3))
    garmin_sync_state.turn_on(athlete.pk, NOW)
    context = cast("JobContext", SimpleNamespace(should_abort=lambda: False))
    jobs.garmin_sync_now(context, athlete.pk)
    asked = list(garmin.asked)
    assert garmin.downloaded() == [101]
    jobs.garmin_sync_now(context, athlete.pk)
    jobs.garmin_sync(context, 0)
    assert garmin.asked == asked


# ------------------------------------------------------------------ a real worker that is told to stop


@pytest.fixture
def worker(monkeypatch: pytest.MonkeyPatch, no_job_left: None) -> Callable[[threading.Event], None]:
    """A real worker (the command the unit runs) in this process, sent SIGTERM once ``begun`` is set, as
    systemd does. It is given half a second instead of five."""
    app.perform_import_paths()
    assert app.worker_defaults["shutdown_graceful_timeout"] == 5  # what the unit's worker gets
    monkeypatch.setitem(app.worker_defaults, "shutdown_graceful_timeout", 0.5)

    def work(begun: threading.Event) -> None:
        def stop() -> None:
            if begun.wait(20):
                os.kill(os.getpid(), signal.SIGTERM)

        # Should the worker be gone already, the signal must not end the tests.
        before = signal.signal(signal.SIGTERM, lambda *_: None)
        thread = threading.Thread(target=stop)
        thread.start()
        try:
            call_command("procrastinate", "worker")
        finally:
            thread.join()
            signal.signal(signal.SIGTERM, before)

    return work


def jobs_left(task: str) -> list[str]:
    return list(ProcrastinateJob.objects.filter(task_name=task).values_list("status", flat=True))


@pytest.mark.django_db(transaction=True)
def test_sigterm_ends_the_sync_before_its_next_request(on: Athlete, garmin: FakeGarmin, clock_at: Clock,
                                                       worker: Callable[[threading.Event], None],
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    garmin.add(*(a_run(100 + n, n + 1) for n in range(9)))
    begun = threading.Event()
    real = garmin_sync._Run._keep

    def keep(self: Any, one: Any, found: Any) -> None:
        begun.set()
        time.sleep(0.3)
        real(self, one, found)

    monkeypatch.setattr(garmin_sync._Run, "_keep", keep)
    jobs.garmin_sync_now.defer(athlete_id=on.pk)
    worker(begun)
    came = garmin.downloaded()
    assert 1 <= len(came) < 9
    assert row(on).result == "stopped"
    assert jobs_left(jobs.GARMIN_SYNC_NOW_TASK) == []  # it is done: the row says when the next run goes on
    assert row(on).next_at == NOW + garmin_sync.SOON
    monkeypatch.setattr(garmin_sync._Run, "_keep", real)
    clock_at(NOW + timedelta(minutes=5))
    assert sync(on) == "ok"
    assert sorted(garmin.downloaded()) == [100 + n for n in range(9)]
    assert RawFile.objects.of(on).count() == 9


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("task", ["a load recompute", "a file being read"])
def test_sigterm_waits_for_any_other_job_as_before(on: Athlete, worker: Callable[[threading.Event], None],
                                                   monkeypatch: pytest.MonkeyPatch, task: str) -> None:
    """``shutdown_graceful_timeout`` counts for every job, but only one that asks (``should_abort``) ends
    early: these run to their end, well past it, and only then count as finished."""
    begun = threading.Event()
    done: list[str] = []
    module, name = (recompute, "recompute_marked_load") if task == "a load recompute" else (
        processing, "process_raw_file")
    real = getattr(module, name)

    def slow(*args: Any, **kwargs: Any) -> Any:
        begun.set()
        time.sleep(1.5)  # three times what the worker is given
        assert jobs_left(running.name) == ["doing"]
        result = real(*args, **kwargs)
        done.append(task)
        return result

    store_all(on, run(NOW - timedelta(days=2), minutes=4))
    if task == "a load recompute":
        run_jobs()
        thresholds.type_in(on, NOW - timedelta(days=30), {"run.max_hr": 190.0})
        running = jobs.recompute_load
    else:
        running = jobs.process_raw_file
    ProcrastinateJob.objects.exclude(task_name=running.name).delete()
    assert jobs_left(running.name) == ["todo"]
    monkeypatch.setattr(module, name, slow)
    worker(begun)
    assert done == [task]
    assert jobs_left(running.name) == []
    assert ActivityLoad.objects.of(on).count() == 1 if task == "a load recompute" \
        else RawFile.objects.of(on).get().status == "processed"


def test_our_own_failure_is_a_code_and_the_class_name(on: Athlete, garmin: FakeGarmin,
                                                      monkeypatch: pytest.MonkeyPatch,
                                                      caplog: pytest.LogCaptureFixture) -> None:
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise OSError("No space left: VALUEMARKER")

    garmin.add(a_run(101, 3))
    monkeypatch.setattr(store, "store_file", broken)
    assert sync(on) == "internal_error"
    assert "OSError" in caplog.text
    assert "VALUEMARKER" not in caplog.text
    assert not GarminSyncItem.objects.exists()  # it is not the workout's fault


# ------------------------------------------------------------------ the switch and the button


def test_off_is_the_start_and_off_asks_nothing(athlete: Athlete, garmin: FakeGarmin) -> None:
    assert garmin_sync_state.state_of(athlete.pk, NOW) == garmin_sync_state.NOTHING
    garmin_sync.run_all()
    assert sync(athlete) is None
    garmin_sync_state.turn_on(athlete.pk, NOW)
    garmin_sync_state.turn_off(athlete.pk)
    garmin_sync.run_all()
    assert garmin.asked == []


def test_off_and_on_again_is_no_way_round_a_wait(on: Athlete, garmin: FakeGarmin, clock_at: Clock) -> None:
    garmin.plan["list"] = [Answer(429, retry_after="7200")]
    assert sync(on) == "rate_limited"
    garmin.forget()
    garmin_sync_state.turn_off(on.pk)
    garmin_sync_state.turn_on(on.pk, NOW)
    for minutes in (5, 60, 119):
        clock_at(NOW + timedelta(minutes=minutes))
        garmin_sync.run_all()
    assert garmin.asked == []
    clock_at(NOW + timedelta(minutes=121))
    assert sync(on) == "ok"


def test_only_one_athlete_can_have_it_on(on: Athlete, other_athlete: Athlete) -> None:
    with pytest.raises(garmin_sync_state.SyncRefused) as caught:
        garmin_sync_state.turn_on(other_athlete.pk, NOW)
    assert caught.value.why == "sync_taken"
    garmin_sync_state.turn_off(on.pk)
    garmin_sync_state.turn_on(other_athlete.pk, NOW)


def test_sync_now_runs_at_once_and_not_again_within_five_minutes(athlete: Athlete, garmin: FakeGarmin,
                                                                 clock_at: Clock) -> None:
    on = athlete
    garmin_sync_state.turn_on(on.pk, NOW)
    run_jobs()  # turning it on saved the first run
    assert garmin.count("list") == 2
    clock_at(NOW + timedelta(minutes=4))
    with pytest.raises(garmin_sync_state.SyncRefused) as caught:
        garmin_sync_state.ask(on.pk, NOW + timedelta(minutes=4))
    assert caught.value.why == "sync_too_soon"
    # Switching it off and on is no way round it.
    garmin_sync_state.turn_off(on.pk)
    garmin_sync_state.turn_on(on.pk, NOW + timedelta(minutes=4))
    run_jobs()
    assert garmin.count("list") == 2
    clock_at(NOW + timedelta(minutes=6))
    garmin_sync_state.ask(on.pk, NOW + timedelta(minutes=6))
    garmin_sync_state.ask(on.pk, NOW + timedelta(minutes=6))  # a second press: one job
    run_jobs()
    assert garmin.count("list") == 3


def test_the_look_first_run_counts_and_changes_nothing(athlete: Athlete, garmin: FakeGarmin) -> None:
    store_all(athlete, run(days_ago(10), minutes=4), kind=ConnectionKind.GARMIN_EXPORT)
    run_jobs()
    garmin.add(a_run(101, 3), a_run(102, 2), by_hand(103, 1))
    counts = garmin_sync.look(athlete.pk)
    assert set(counts) <= set(garmin_sync.LOOK_LINES)
    assert counts["workouts in the list"] == 3
    assert (counts["would be downloaded"], counts["entered by hand"]) == (2, 1)
    assert garmin.count("download") == 0
    assert not GarminSync.objects.exists()
    assert not GarminSyncItem.objects.exists()


def test_the_look_first_command_prints_counts_only(athlete: Athlete, garmin: FakeGarmin,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    garmin.add(a_run(55554444333, 3, name="ZZTITLEZZ"), by_hand(102, 1))
    out = io.StringIO()
    call_command("garmin_sync", "--look", stdout=out)
    lines = out.getvalue().splitlines()
    assert [line.split(": ")[0] for line in lines[1:]] == list(garmin_sync.LOOK_LINES)
    assert "would be downloaded: 1" in lines
    said = [out.getvalue()]
    for where, answer in (("token", Answer(401)), ("list", Answer(429)), ("list", Answer(500))):
        garmin.plan[where] = [answer]
        garmin.tokens.clear()
        Path(garmin_sync.make_client(KEY)._cache or "").unlink(missing_ok=True)
        with pytest.raises(CommandError) as caught:
            call_command("garmin_sync", "--look", stdout=out)
        said.append(str(caught.value))
        GarminSync.objects.all().delete()  # the wait after the 429
    assert "ops/set-secret.sh garmin" in said[1]
    monkeypatch.delenv(garmin_sync.KEY_VARIABLE)
    with pytest.raises(CommandError, match="no_key"):
        call_command("garmin_sync", "--look", stdout=out)
    for marker in (*OWNER_MARKERS, *SECRET_MARKERS, "ZZTITLEZZ", "55554444333", "2026-12-17"):
        assert marker not in "\n".join(said), marker
    with pytest.raises(CommandError):  # it is the only mode
        call_command("garmin_sync")


def test_the_look_first_run_asks_nothing_during_a_wait(on: Athlete, garmin: FakeGarmin) -> None:
    garmin.plan["list"] = [Answer(429)]
    sync(on)
    garmin.forget()
    with pytest.raises(CommandError, match="wait"):
        call_command("garmin_sync", "--look")
    assert garmin.asked == []


@pytest.mark.parametrize(("retry_after", "until"), [(None, "13:02"), ("7200", "14:02")])
def test_a_wait_garmin_tells_a_look_is_kept(athlete: Athlete, garmin: FakeGarmin, clock_at: Clock,
                                            retry_after: str | None, until: str) -> None:
    """Review C3: his very first step may be answered "too many requests". Looking again, and the sync he
    turns on, wait too."""
    garmin.always["list"] = Answer(429, retry_after=retry_after)
    with pytest.raises(CommandError, match="rate_limited"):
        call_command("garmin_sync", "--look")
    garmin.forget()
    with pytest.raises(CommandError, match=f"Nothing was asked. Try again after 2026-12-20 {until} UTC"):
        call_command("garmin_sync", "--look")
    garmin_sync_state.turn_on(athlete.pk, NOW)
    assert sync(athlete) is None
    assert garmin.asked == []
    assert garmin_sync_state.state_of(athlete.pk, NOW).hold_until is not None
    garmin.always.clear()
    clock_at(NOW + 3 * HOUR)
    assert sync(athlete) == "ok"


@pytest.mark.django_db(transaction=True)
def test_a_look_waits_for_a_sync_that_is_on(no_job_left: None, on: Athlete, garmin: FakeGarmin) -> None:
    settings = connection.settings_dict
    with psycopg.connect(host=settings["HOST"], dbname=settings["NAME"], user=settings["USER"]) as other:
        other.execute("SELECT pg_advisory_lock(%s::integer, %s::integer)", [locks.SYNC_LOCK, on.pk])
        with pytest.raises(CommandError, match="A sync is running right now"):
            call_command("garmin_sync", "--look")
    assert garmin.asked == []


# ------------------------------------------------------------------ what never gets out, and the fixed facts


def test_nothing_of_the_list_or_the_key_is_logged_or_kept(on: Athlete, garmin: FakeGarmin, clock_at: Clock,
                                                          caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    garmin.add(a_run(55554444333, 3, name="ZZTITLEZZ"), a_run(55554444334, 2), by_hand(55554444335, 1))
    garmin.always["download:55554444334"] = Answer(500)
    sync(on)
    garmin.plan["list"] = [Answer(429)]
    clock_at(NOW + HOUR)
    sync(on)
    run_jobs()
    for marker in (*OWNER_MARKERS, *SECRET_MARKERS, "ZZTITLEZZ", "5555444433", "2026-12-17", "connectapi",
                   "ApiKey", "Bearer"):
        assert marker not in caplog.text, marker
    with connection.cursor() as cursor:
        for table in ("training_garminsync", "training_garminsyncitem", "training_sourcerecord",
                      "training_importbatch"):
            cursor.execute(f"SELECT coalesce(string_agg(t::text, ' '), '') FROM {table} t")  # noqa: S608
            stored = cursor.fetchone()[0]
            for marker in (*OWNER_MARKERS, *SECRET_MARKERS):
                assert marker not in stored, (table, marker)


def test_no_variable_points_the_client_elsewhere(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GARMIN_BASE_URL", "GARMIN_API_URL", "GARMIN_API_BASE_URL", "BASE_URL"):
        monkeypatch.setenv(name, "https://example.invalid")
    client = garmin_sync.make_client(KEY)
    assert connector.BASE_URL == "https://personal.connectapi.garmin.com"
    assert client._transport is connector.urllib_transport
    for module in (connector, garmin_sync):
        source = Path(module.__file__ or "").read_text()
        assert source.count("https://") == (1 if module is connector else 0)
        read = source.replace('os.environ.get(KEY_VARIABLE, "")', "").replace('os.environ.get("HOME")', "")
        assert "os.environ" not in read
        assert "getenv" not in read


def test_the_results_are_the_connectors_codes() -> None:
    assert {code.value for code in ErrorCode} <= {result.value for result in SyncResult}


@pytest.mark.parametrize("entry", [
    {}, {"activityId": True}, {"activityId": "12"}, {"activityId": -1}, {"activityId": 2**70},
    {"activityId": None}, {"activityId": 1.5}])
def test_an_entry_without_a_usable_id_is_skipped(entry: dict[str, Any]) -> None:
    assert garmin_api.read(entry) is None


@pytest.mark.parametrize(("changes", "field", "value"), [
    ({"startTimeGMT": 5}, "start", None), ({"startTimeGMT": "2026-12-04"}, "start", None),
    ({"startTimeGMT": "1970-01-01 00:00:00"}, "start", None),
    ({"startTimeGMT": "2026-12-04 06:30:00.0"}, "start", datetime(2026, 12, 4, 6, 30, tzinfo=UTC)),
    ({"activityName": None}, "name", ""), ({"activityName": "a\x00b"}, "name", ""),
    ({"elapsedDuration": -1}, "elapsed_s", None), ({"distance": "9"}, "distance_m", None),
    ({"elapsedDuration": 10**400}, "elapsed_s", None), ({"manualActivity": 1}, "by_hand", False),
    ({"activityType": "running"}, "workout", None),
    ({"activityType": {"typeKey": "napping"}}, "workout", None),
])
def test_a_value_of_the_wrong_kind_is_no_value(changes: dict[str, Any], field: str, value: object) -> None:
    one = garmin_api.read({**a_run(5, 1).entry(), **changes})
    assert one is not None
    assert getattr(one, field) == value



# ------------------------------------------------------------------ migration 0015


@pytest.mark.django_db(transaction=True)
def test_migration_0015_down_drops_the_two_tables_and_keeps_the_workouts(
        no_job_left: None, garmin: FakeGarmin) -> None:
    """Going back drops what the sync knew, never what it brought; up again and turned on, the workout is
    known by its id and doesn't come twice."""
    athlete = Athlete.objects.create(email="back@example.invalid")
    garmin_sync_state.turn_on(athlete.pk, NOW)
    garmin.add(a_run(101, 2))
    assert sync(athlete) == "ok"
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes("training")
    try:
        MigrationExecutor(connection).migrate([("training", "0014_records_choice")])
        tables = connection.introspection.table_names()
        assert not [name for name in tables if name.startswith("training_garminsync")]
        assert RawFile.objects.of(athlete).count() == 1
        MigrationExecutor(connection).migrate(latest)
        assert not GarminSync.objects.exists()
        garmin_sync_state.turn_on(athlete.pk, NOW)
        assert sync(athlete) == "ok"
        assert garmin.downloaded() == [101]
    finally:
        MigrationExecutor(connection).migrate(latest)


def test_the_database_keeps_the_fixed_words(on: Athlete) -> None:
    for change in ({"result": "MARKER"}, {"result": "OK"}):
        with pytest.raises(IntegrityError), transaction.atomic():
            GarminSync.objects.update(**change)
    for words in ({"status": "MARKER", "code": "not_found"}, {"status": "retry", "code": "MARKER"}):
        with pytest.raises(IntegrityError), transaction.atomic():
            GarminSyncItem.objects.create(athlete=on, source_id="1", **words)
