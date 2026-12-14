"""The calls of the check of the records (swim records fix, part 2): ``GET records/check`` (the reader's
``records_read.records_check``), ``PUT workouts/{workout_id}/records-choice`` (the switch,
``processing.set_records_choice``) and the workout page's ``records_choice``. Through the real store path and
jobs, made-up swims only (``test_training_records_check``'s season).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from api_helpers import API, ApiClient
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from test_api_workout_page import holding_the_lock
from test_training_records_check import lengths_swim, old_swim, stored
from training_helpers import T0, days, queued, run_jobs

from trailden_web.api.schemas import CheckReason, RecordsChoice
from trailden_web.api.workout import unit_of
from trailden_web.core.models import Athlete
from trailden_web.training import locks, merge_store, processing, records, records_read
from trailden_web.training.models import Activity, ActivityEdit, RecordsRecomputeMark


def body(answer: Any, status: int = 200) -> Any:
    assert answer.status_code == status, (answer.status_code, answer.content[:300])
    assert answer["Content-Type"] == "application/json; charset=utf-8"
    assert answer["Cache-Control"] == "no-store"
    return json.loads(answer.content)


@pytest.fixture
def swims(owner: Athlete) -> list[Activity]:
    """L1 (from its lengths), D1 (fast, the watch's distance), D2 (long, the watch's distance)."""
    return stored(owner, lengths_swim(T0), old_swim(T0 + days(1), 1.6, 300),
                  old_swim(T0 + days(2), 1.0, 1500))


def choose(api: ApiClient, workout: Activity | int, choice: str) -> Any:
    workout_id = workout if isinstance(workout, int) else workout.pk
    return api.put(f"workouts/{workout_id}/records-choice", {"choice": choice})


@pytest.mark.django_db
def test_the_check_is_the_readers(api: ApiClient, owner: Athlete, swims: list[Activity]) -> None:
    found = body(api.get("records/check"))
    check = records_read.records_check(owner)
    assert set(found) == {"sports", "suspects", "left_out", "pending", "outdated"}
    assert found["sports"] == ["swim"]
    assert found["suspects"] == [{
        "workout_id": s.activity_id, "sport": s.family, "day": s.day.isoformat(),
        "reasons": list(s.reasons),
        "records": [{"effort": r.record.entry.effort, "value": r.record.entry.value,
                     "unit": unit_of(r.record.entry.effort).value, "race_clock_s": r.record.entry.race_s,
                     "place": r.place, "next_value": r.next_value, "next_race_clock_s": r.next_race_s,
                     "reasons": list(r.reasons)} for r in s.records]}
        for s in check.suspects]
    # Each record says its own reasons; the workout's are theirs, together. A longest time has none.
    for suspect in found["suspects"]:
        assert suspect["reasons"] == [reason for reason in ("watch_distance", "far_ahead")
                                      if any(reason in r["reasons"] for r in suspect["records"])]
    assert [r["reasons"] for s in found["suspects"] for r in s["records"]
            if r["effort"] == "longest:moving_time"] == [[]]
    # A pool swim with lengths has its race clock next to its value, as the next best too.
    _, quick, _ = swims
    (quick_entry,) = (s for s in found["suspects"] if s["workout_id"] == quick.pk)
    hundred = next(r for r in quick_entry["records"] if r["effort"] == "distance:100m")
    assert (hundred["next_value"], hundred["next_race_clock_s"]) == (
        pytest.approx(80.0, abs=0.5), pytest.approx(80.0, abs=0.5))
    assert [s["workout_id"] for s in found["suspects"]] == [swim.pk for swim in reversed(swims)]
    assert {reason for s in found["suspects"] for reason in s["reasons"]} == {r.value for r in CheckReason}
    assert (found["left_out"], found["pending"], found["outdated"]) == ([], False, False)


@pytest.mark.django_db
def test_leave_out_put_back_and_fine_through_the_api(api: ApiClient, owner: Athlete,
                                                     swims: list[Activity]) -> None:
    _, quick, long_ = swims
    answer = body(choose(api, long_, "left_out"))
    assert answer == {"workout_id": long_.pk, "records_choice": "left_out", "records_pending": True}
    assert body(api.get(f"workouts/{long_.pk}"))["records_choice"] == "left_out"
    found = body(api.get("records/check"))
    assert long_.pk not in [s["workout_id"] for s in found["suspects"]]
    assert found["left_out"] == [{"workout_id": long_.pk, "sport": "swim", "day": "2026-03-04"}]
    assert found["pending"] is True
    run_jobs()
    assert body(choose(api, long_, "none")) == {"workout_id": long_.pk, "records_choice": "none",
                                                "records_pending": True}
    assert ActivityEdit.objects.of(owner).get(activity=long_).records_choice == ""
    run_jobs()
    assert body(choose(api, quick, "fine")) == {"workout_id": quick.pk, "records_choice": "fine",
                                                "records_pending": False}
    assert queued() == []  # "fine" changes no record
    assert body(api.get(f"workouts/{quick.pk}"))["records_choice"] == "fine"
    assert quick.pk not in [s["workout_id"] for s in body(api.get("records/check"))["suspects"]]
    # The same word again: nothing written.
    stamp = ActivityEdit.objects.of(owner).get(activity=quick).updated_at
    assert body(choose(api, quick, "fine"))["records_choice"] == "fine"
    assert ActivityEdit.objects.of(owner).get(activity=quick).updated_at == stamp
    assert body(api.get(f"workouts/{swims[0].pk}"))["records_choice"] == "none"  # no edit row


@pytest.mark.django_db
def test_the_switch_reads_no_streams(api: ApiClient, owner: Athlete, swims: list[Activity],
                                     data_dir: Path) -> None:
    """Its streams file gone: the edit form would say ``streams_missing``, the switch works (it never reads
    them), and answers its small answer, not the workout's page (which reads the streams for its averages)."""
    _, _, long_ = swims
    (data_dir / long_.streams_path).unlink()
    assert body(choose(api, long_, "left_out"))["records_choice"] == "left_out"
    assert RecordsRecomputeMark.objects.of(owner).exists()


@pytest.mark.django_db
def test_a_workout_entered_by_hand_takes_no_word(api: ApiClient, owner: Athlete) -> None:
    """It has no records: 409 ``no_records``, nothing stored, nothing marked."""
    from test_training_records_choice import workout

    hand = workout(owner, has_file=False)
    for word in ("left_out", "fine"):
        assert body(choose(api, hand, word), 409) == {"code": "no_records"}
    assert not ActivityEdit.objects.exists()
    assert not RecordsRecomputeMark.objects.of(owner).exists()
    assert body(choose(api, hand, "none"))["records_choice"] == "none"


@pytest.mark.django_db
def test_the_check_answers_while_a_deleted_holder_waits_for_the_records_job(api: ApiClient,
                                                                              owner: Athlete) -> None:
    """The review's crash: the merge deleted a holder's row (its entries wait for the job with no workout)."""
    fast, slow = stored(owner, old_swim(T0, 1.6, 300), old_swim(T0 + days(1), 1.2, 300))
    with transaction.atomic():
        locks.lock_athlete(owner.pk)
        merge_store.absorb(owner.pk, slow.pk, fast.pk)
    found = body(api.get("records/check"))
    assert found["pending"] is True
    assert [s["workout_id"] for s in found["suspects"]] == [slow.pk]


@pytest.mark.django_db
def test_the_switch_refuses_what_it_cant_take(api: ApiClient, owner: Athlete, other_athlete: Athlete,
                                              swims: list[Activity]) -> None:
    (theirs,) = stored(other_athlete, old_swim(T0, 1.4, 300))
    assert body(choose(api, theirs, "left_out"), 404) == {"code": "not_found"}
    assert body(choose(api, 2**40, "left_out"), 404) == {"code": "not_found"}
    for sent in ({"choice": "maybe"}, {"choice": ""}, {"choice": None}, {}, {"choice": "fine", "name": "x"},
                 {"choice": ["fine"]}):
        found = body(api.put(f"workouts/{swims[0].pk}/records-choice", sent), 422)
        assert found["code"] == "invalid_request"
        assert "maybe" not in json.dumps(found)  # nothing sent comes back
    assert not ActivityEdit.objects.exists()
    assert body(choose(api, swims[0], "fine"))["records_choice"] == "fine"


@pytest.mark.django_db(transaction=True)
def test_the_switch_waits_a_few_seconds_for_the_athletes_lock_then_says_busy(
        api: ApiClient, owner: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    """As the edit form: a recompute holds the athlete's lock; the switch waits at most ``EDIT_LOCK_WAIT_S``
    (shortened here), then answers ``409 busy`` with nothing stored."""
    try:
        (swim,) = stored(owner, old_swim(T0, 1.4, 300))
        monkeypatch.setattr(processing, "EDIT_LOCK_WAIT_S", 0.3)
        holder = holding_the_lock(owner)
        try:
            started = time.monotonic()
            answer = choose(api, swim, "left_out")
            waited = time.monotonic() - started
        finally:
            holder.rollback()
            holder.close()
        assert body(answer, 409) == {"code": "busy"}
        assert 0.3 <= waited < 3.0
        assert not ActivityEdit.objects.of(owner).exists()
        assert body(choose(api, swim, "left_out"))["records_choice"] == "left_out"
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_periodic_defers")
            cursor.execute("DELETE FROM procrastinate_jobs")


@pytest.mark.django_db
def test_the_check_reads_a_few_rows(api: ApiClient, owner: Athlete, swims: list[Activity]) -> None:
    api.token()
    choose(api, swims[2], "left_out")
    with CaptureQueriesContext(connection) as context:
        assert api.get("records/check").status_code == 200
    assert len(context.captured_queries) <= 8  # the login's and the reader's six


def test_the_calls_are_in_the_contract() -> None:
    contract = json.loads((Path(__file__).parents[2] / "openapi.json").read_text())
    assert contract["paths"][API + "records/check"]["get"]["operationId"] == "records_check"
    choice = contract["paths"][API + "workouts/{workout_id}/records-choice"]["put"]
    assert choice["operationId"] == "set_workout_records_choice"
    schemas = contract["components"]["schemas"]
    assert schemas["RecordsChoice"]["enum"] == [c.value for c in RecordsChoice]
    assert [c.value for c in RecordsChoice] == ["none", "fine", "left_out"]
    assert schemas["CheckReason"]["enum"] == [r.value for r in CheckReason] == list(records_read.REASONS)
    assert "records_choice" in schemas["WorkoutDetail"]["required"]
    assert records.RECOMPUTE_RECORDS_TASK  # the switch's job is the records job
