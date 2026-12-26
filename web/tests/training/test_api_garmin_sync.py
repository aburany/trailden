"""The Garmin sync's endpoints (``api/garmin_sync.py``). They never talk to Garmin. The runs themselves:
``test_training_garmin_sync.py``. The door (sign-in, JSON errors) is ``test_api.py``'s walk."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from api_helpers import ApiClient
from pytest_django import DjangoAssertNumQueries
from training_helpers import queued

from trailden_web.api.schemas import GarminSyncCounts, GarminSyncReason, GarminSyncResult
from trailden_web.core.models import Athlete
from trailden_web.training import garmin_sync_state
from trailden_web.training.codes import SYNC_COUNTS, SYNC_ITEM_CODES, SyncResult
from trailden_web.training.models import GarminSync, GarminSyncItem

NOW = datetime(2026, 12, 20, 12, 2, tzinfo=UTC)
pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _the_clock(clock_at: Callable[[datetime], None]) -> None:
    clock_at(NOW)


def body(answer: Any, status: int = 200) -> Any:
    assert answer.status_code == status, answer.content
    return json.loads(answer.content)


def page(api: ApiClient) -> Any:
    return body(api.get("garmin-sync"))


def turn(api: ApiClient, enabled: object, status: int = 200) -> Any:
    return body(api.put("garmin-sync", {"enabled": enabled}), status)


def press(api: ApiClient, status: int = 200) -> Any:
    return body(api.call("post", "garmin-sync/run"), status)


def test_it_is_off_until_he_turns_it_on(api: ApiClient, owner: Athlete) -> None:
    found = page(api)
    assert (found["enabled"], found["result"], found["last_run"], found["missed"]) == (False, "", None, [])
    assert not GarminSync.objects.exists()  # looking stores nothing
    assert press(api, 409)["code"] == "sync_off"
    assert turn(api, True)["enabled"] is True
    assert queued() == [("trailden.garmin_sync_now", {"athlete_id": owner.pk})]
    assert turn(api, True)["enabled"] is True  # twice is once
    assert len(queued()) == 1
    assert turn(api, False)["enabled"] is False


def test_sync_now_says_so_until_the_worker_begins(api: ApiClient) -> None:
    turn(api, True)
    assert press(api)["asked"] is True
    GarminSync.objects.update(asked_at=None, started_at=NOW - timedelta(seconds=20))
    assert (page(api)["running"], press(api, 409)["code"]) == (True, "sync_running")
    # A run that began long ago was killed: it is not running.
    GarminSync.objects.update(started_at=NOW - timedelta(minutes=6))
    assert page(api)["running"] is False
    press(api)


def test_sync_now_is_refused_while_garmin_makes_us_wait_or_just_after_a_run(api: ApiClient) -> None:
    turn(api, True)
    GarminSync.objects.update(result="rate_limited", last_run_at=NOW - timedelta(minutes=30),
                              hold_until=NOW + timedelta(minutes=30), failing_since=NOW - timedelta(hours=3))
    assert press(api, 409)["code"] == "sync_waiting"
    assert page(api)["hold_until"] == "2026-12-20T13:32:00+01:00"  # the home zone's clock
    GarminSync.objects.update(result="ok", last_run_at=NOW - timedelta(minutes=4), hold_until=NOW)
    assert page(api)["hold_until"] is None
    assert press(api, 409)["code"] == "sync_too_soon"
    assert GarminSync.objects.get().asked_at is None


def test_only_one_athlete_has_it_on(api: ApiClient, other_athlete: Athlete) -> None:
    garmin_sync_state.turn_on(other_athlete.pk, NOW)
    assert turn(api, True, 409)["code"] == "sync_taken"
    assert page(api)["enabled"] is False


@pytest.mark.parametrize("sent", [{}, {"enabled": 1}, {"enabled": "yes"}, {"enabled": None},
                                  {"enabled": True, "key": "x"}])
def test_the_switch_takes_a_yes_or_a_no_only(api: ApiClient, sent: dict[str, object]) -> None:
    body(api.put("garmin-sync", sent), 422)
    assert not GarminSync.objects.exists()


def test_what_didnt_come_is_listed_his_own_only(api: ApiClient, owner: Athlete, other_athlete: Athlete,
                                                django_assert_num_queries: DjangoAssertNumQueries) -> None:
    turn(api, True)
    GarminSync.objects.update(counts={"listed": 9, "came": 2, "failed": -1, "ZZ": 5, "had": "x"},
                              came_total=41)
    for who in (owner, other_athlete):
        for n in range(25):
            GarminSyncItem.objects.create(
                athlete=who, source_id=str(777000 + n), status="given_up", code="not_found", tries=5,
                start_time=NOW - timedelta(days=n), name="Long run" if who == owner else "ZZOTHERZZ")
    GarminSyncItem.objects.create(athlete=owner, source_id="1", status="retry", code="network_error", tries=1)
    GarminSyncItem.objects.create(athlete=owner, source_id="2", status="no_file", code="by_hand")
    with django_assert_num_queries(5):  # the login's athlete, the row, the counts, the list, the home zone
        found = page(api)
    assert (found["given_up"], found["retrying"], found["no_file"], found["came_total"]) == (25, 1, 1, 41)
    assert found["counts"] == {"listed": 9, "came": 2, "had": 0, "unread": 0, "simple": 0, "failed": 0,
                               "outside": 0}
    assert len(found["missed"]) == 20
    first = found["missed"][0]
    assert first == {"id": first["id"], "local_start": "2026-12-20T13:02:00+01:00", "name": "Long run",
                     "reason": "not_found"}
    assert "ZZOTHERZZ" not in json.dumps(found)
    assert "7770" not in json.dumps(found)  # Garmin's own id is not the page's business


def test_the_contracts_words_are_the_codes() -> None:
    assert [w.value for w in GarminSyncResult] == [w.value for w in SyncResult]
    assert [w.value for w in GarminSyncReason] == list(SYNC_ITEM_CODES)
    assert tuple(GarminSyncCounts.model_fields) == SYNC_COUNTS


def test_the_web_process_never_loads_the_garmin_client() -> None:
    """systemd hands the key to the web service too (one secrets file). Its code must not even have the
    client: only the worker's job and the "look first" command load it. ``wsgi`` drops the key."""
    code = ("import os, sys\n"
            "import trailden_web.wsgi, trailden_web.urls, trailden_web.api\n"
            "assert 'trailden_connectors.garmin' not in sys.modules\n"
            "assert 'trailden_web.training.garmin_sync' not in sys.modules\n"
            "assert 'GARMIN_API_KEY' not in os.environ\nprint('fine')")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "GARMIN_API_KEY": "KEYMARKER",
                               "DJANGO_SETTINGS_MODULE": "trailden_web.settings_dev"})
    assert done.stdout == "fine\n", done.stderr[-2000:]
