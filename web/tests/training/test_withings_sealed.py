"""What comes from Withings is stored encrypted: the weights in ``ScaleWeight``, the login in its file. That
nobody finds it, what the pages say when it can't be opened, how it gets better again, and the way over from
v0.7.0, which stored both in the clear. Every value is made up."""

from __future__ import annotations

import json
import logging
import os
import subprocess
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from api_helpers import ApiClient
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from pytest_django.fixtures import Settings
from status_helpers import parse_report
from withings_world import START, World, opened, seal, seal_many, stored

from trailden_connectors.sealing import CannotOpen
from trailden_web.core.models import Athlete
from trailden_web.training import home_cards, jobs, sealing, weight, withings_state
from trailden_web.training.models import BodyMeasurement, ScaleWeight, WithingsLink
from trailden_web.training.withings_state import Ending, LinkRefused, Refusal

pytestmark = pytest.mark.django_db

MORNING = START - timedelta(hours=1)
CONTEXT = SimpleNamespace(should_abort=lambda: False)
OTHER_KEY = "another-made-up-encryption-key-0123456789"
# A weight nothing else could be: as text, as grams, and as each way a file could hold those bytes.
PLANTED, GRAMS = Decimal("87.654"), 87654
TOKENS = ("ACCESSMARKER", "REFRESHMARKER")


def body(answer: Any, status: int = 200) -> Any:
    assert answer.status_code == status, answer.content
    return json.loads(answer.content)


def look() -> None:
    jobs.withings_look(CONTEXT, 0)  # type: ignore[arg-type]


def clear(athlete: Athlete, number: int, kilograms: str, days_ago: float = 0, **more: Any) -> None:
    """A weight of the scale as v0.7.0 stored it."""
    BodyMeasurement.objects.create(athlete=athlete, source="withings", source_id=number,
                                   measured_at=MORNING - timedelta(days=days_ago),
                                   kilograms=Decimal(kilograms), **more)


def in_the_clear(athlete: Athlete) -> int:
    return BodyMeasurement.objects.of(athlete).filter(source="withings").count()


def connected(world: World, athlete: Athlete, *kilograms: float) -> None:
    for number, value in enumerate(kilograms, start=1):
        world.server.weigh(number, MORNING - timedelta(days=number - 1), value)
    assert world.connect(athlete) is Ending.CONNECTED
    assert world.fetch(athlete) == "ok"


def clear_login(world: World, athlete: Athlete) -> bytes:
    """The login's file as v0.7.0 wrote it."""
    login = withings_state.login_file(athlete.pk).read(world.link(athlete).mark)
    assert login is not None
    path = world.login_files()[0]
    path.write_text(json.dumps({"mark": world.link(athlete).mark, "access": login.access,
                                "refresh": login.refresh, "expires_at": login.expires_at,
                                "user_id": login.user_id}))
    return path.read_bytes()


# ------------------------------------------------------------------ each row by itself


def test_a_row_opens_as_itself_only(athlete: Athlete, other_athlete: Athlete) -> None:
    mine, second = seal(athlete, 1, MORNING, "87.654"), seal(athlete, 2, MORNING, "60")
    theirs = seal(other_athlete, 1, MORNING, "55")
    assert (opened(mine), opened(second), opened(theirs)) == (PLANTED, 60, 55)
    assert {len(row.sealed) for row in (mine, second, theirs)} == {33}  # the length says nothing
    with_ = sealing.sealer()
    assert with_ is not None
    for athlete_id, number in ((athlete.pk, 2), (other_athlete.pk, 1), (athlete.pk, 11)):
        with pytest.raises(CannotOpen):
            sealing.open_weight(with_, athlete_id, number, bytes(mine.sealed))
    with pytest.raises(CannotOpen):  # sealed by us, and no weight a person has
        sealing.open_weight(with_, athlete.pk, 1, sealing.seal_weight(with_, athlete.pk, 1, Decimal(900)))
    assert str(mine) == f"ScaleWeight {mine.pk}"


# ------------------------------------------------------------------ what can't be opened


def changed(athlete: Athlete, settings: Settings) -> None:
    row = ScaleWeight.objects.of(athlete).get(source_id=1)
    sealed = bytes(row.sealed)
    ScaleWeight.objects.of(athlete).filter(pk=row.pk).update(
        sealed=sealed[:-1] + bytes([sealed[-1] ^ 1]))


def moved(athlete: Athlete, settings: Settings) -> None:
    second = ScaleWeight.objects.of(athlete).get(source_id=2)
    ScaleWeight.objects.of(athlete).filter(source_id=1).update(sealed=second.sealed)


def another_key(athlete: Athlete, settings: Settings) -> None:
    settings.TRAILDEN_ENCRYPTION_KEY = OTHER_KEY


def no_key(athlete: Athlete, settings: Settings) -> None:
    settings.TRAILDEN_ENCRYPTION_KEY = None


@pytest.mark.parametrize(("spoil", "lost"), [(changed, 1), (moved, 1), (another_key, 3), (no_key, 3)])
def test_every_page_says_what_can_not_be_read_and_none_fails(
        api: ApiClient, world: World, client: Client, signed_in: dict[str, str], owner: Athlete,
        settings: Settings, spoil: Any, lost: int) -> None:
    connected(world, owner, 71.4, 71.6, 71.8)
    weight.type_in(owner, date(2026, 12, 1), 72.0)
    home_cards.set_card(owner, "weight", True, now=world.now)
    fine = body(api.get("home"))
    assert (fine["withings_failing"], body(api.get("weight"))["unreadable"]) == (False, 0)
    spoil(owner, settings)
    page = body(api.get("weight"))
    assert page["unreadable"] == lost
    assert "2026-12-01" in page["days"]  # his own word never depends on the key
    assert len(page["days"]) == 4 - lost
    assert 71.4 not in page["kilograms"]  # never a wrong value, never another day's
    home = body(api.get("home"))
    assert home["withings_failing"] is True  # "Withings doesn't work", with the way to the settings
    assert "weight" in [card["key"] for card in home["cards"]["choices"]]
    found = body(api.get("withings"))
    assert (found["connected"], found["scale_weights"], found["unreadable"]) == (True, 3, lost)
    assert found["has_storage_key"] is (spoil is not no_key)
    assert client.get("/status", headers=signed_in).status_code == 200


def test_nothing_about_the_weight_is_suggested_when_some_can_not_be_read(
        owner: Athlete, api: ApiClient, world: World, settings: Settings) -> None:
    seal_many(owner, MORNING, 20)
    assert body(api.get("home"))["cards"]["suggestion"]["key"] == "weight"
    weight.type_in(owner, START.date(), 70.0)
    ScaleWeight.objects.of(owner).filter(source_id=9).update(sealed=b"\x01")
    assert body(api.get("home"))["cards"]["suggestion"] is None


def test_one_that_can_not_be_read_comes_again_with_the_next_fetch(world: World, athlete: Athlete,
                                                                   settings: Settings) -> None:
    connected(world, athlete, *[71.0 + n / 10 for n in range(9)])
    old = MORNING - timedelta(days=300)
    world.server.weigh(50, old, 75.0)  # and one that only the whole history has
    ScaleWeight.objects.create(athlete=athlete, source_id=50, measured_at=old, sealed=b"broken")
    changed(athlete, settings)
    assert weight.read(athlete).unreadable == 2
    world.pass_time(hours=12)
    assert world.fetch(athlete) == "ok"
    assert weight.read(athlete).unreadable == 0
    assert stored(athlete) == {**{n + 1: 71.0 + n / 10 for n in range(9)}, 50: 75.0}
    assert world.link(athlete).counts["new"] == 2


def test_after_a_lost_key_he_connects_again_and_everything_is_back(
        api: ApiClient, world: World, owner: Athlete, settings: Settings) -> None:
    connected(world, owner, 71.4, 71.6)
    weight.type_in(owner, date(2026, 12, 1), 72.0)
    settings.TRAILDEN_ENCRYPTION_KEY = OTHER_KEY
    world.pass_time(hours=12)
    world.server.asked.clear()
    look()
    assert body(api.get("withings"))["result"] == "login_lost"
    assert world.server.asked == []
    assert len(world.login_files()) == 1  # not a stray
    assert world.connect(owner) is Ending.CONNECTED  # the same account, though its weights can't be read
    assert world.fetch(owner) == "ok"
    assert (stored(owner), weight.read(owner).unreadable) == ({1: 71.4, 2: 71.6}, 0)
    assert BodyMeasurement.objects.of(owner).get().kilograms == 72


def test_without_a_key_nothing_is_asked_stored_or_forgotten(
        api: ApiClient, world: World, owner: Athlete, settings: Settings,
        caplog: pytest.LogCaptureFixture) -> None:
    connected(world, owner, 71.4)
    key, before = settings.TRAILDEN_ENCRYPTION_KEY, world.login_files()[0].read_bytes()
    word = withings_state.begin(owner, world.now).partition("state=")[2]
    for missing in (None, "", "too-short"):
        settings.TRAILDEN_ENCRYPTION_KEY = missing
        with pytest.raises(LinkRefused) as refused:
            withings_state.begin(owner, world.now)
        assert refused.value.code is Refusal.NO_STORAGE_KEY
    assert body(api.call("post", "withings/connect", {}), 409) == {"code": "no_storage_key"}
    world.server.asked.clear()
    assert withings_state.finish(owner, {"state": word, "code": "x"}, world.now) is Ending.NOT_SAVED
    world.pass_time(hours=12)
    with caplog.at_level(logging.DEBUG):
        look()
    assert body(api.get("withings"))["result"] == "no_storage_key"
    assert (world.server.asked, world.login_files()[0].read_bytes()) == ([], before)
    assert "withings fetch FAILED: no_storage_key at the app" in caplog.text
    out = StringIO()
    call_command("status_report", stdout=out)
    report = parse_report(out.getvalue())
    assert report["encryption_key"] == "missing"
    assert "encryption_key_missing" in report["problems"]
    # The key is back (it had only been left out): so is everything, with no new sign-in.
    settings.TRAILDEN_ENCRYPTION_KEY = key
    world.pass_time(hours=1)
    assert world.fetch(owner) == "ok"
    assert stored(owner) == {1: 71.4}


def test_without_a_key_he_can_still_disconnect(world: World, athlete: Athlete, settings: Settings) -> None:
    connected(world, athlete, 71.4)
    settings.TRAILDEN_ENCRYPTION_KEY = None
    assert withings_state.disconnect(athlete, keep_weights=False) is withings_state.Told.NOT_TOLD
    assert (world.login_files(), ScaleWeight.objects.of(athlete).count()) == ([], 0)


# ------------------------------------------------------------------ what v0.7.0 left


def test_the_look_seals_what_an_older_release_left(world: World, athlete: Athlete, other_athlete: Athlete,
                                                   settings: Settings, caplog: pytest.LogCaptureFixture
                                                   ) -> None:
    connected(world, athlete, 71.4)
    before = clear_login(world, athlete)
    clear(athlete, 7, "87.654", 5)
    clear(other_athlete, 7, "55")
    weight.type_in(athlete, date(2026, 12, 1), 72.0)
    key, settings.TRAILDEN_ENCRYPTION_KEY = settings.TRAILDEN_ENCRYPTION_KEY, None
    look()  # no key yet: nothing is moved, nothing is lost
    assert (in_the_clear(athlete), world.login_files()[0].read_bytes()) == (1, before)
    settings.TRAILDEN_ENCRYPTION_KEY = key
    asked = len(world.server.asked)
    with caplog.at_level(logging.DEBUG):
        look()
    assert (stored(athlete), stored(other_athlete)) == ({1: 71.4, 7: 87.654}, {7: 55.0})
    assert (in_the_clear(athlete), in_the_clear(other_athlete)) == (0, 0)
    assert BodyMeasurement.objects.of(athlete).get().day == date(2026, 12, 1)
    sealed = world.login_files()[0].read_bytes()
    assert not [word for word in (*TOKENS, world.link(athlete).mark) if word.encode() in sealed]
    assert len(world.server.asked) == asked  # and no new sign-in, not even a renewal
    assert "87.6" not in caplog.text
    look()
    assert world.login_files()[0].read_bytes() == sealed  # once
    world.pass_time(hours=12)
    assert world.fetch(athlete) == "ok"


def test_what_the_older_release_stored_again_is_sealed_without_doubling(world: World,
                                                                         athlete: Athlete) -> None:
    """He went back to v0.7.0 by hand and forward again: it fetched everything anew, in the clear."""
    connected(world, athlete, 71.4, 71.6, 71.8)
    ScaleWeight.objects.of(athlete).filter(source_id=3).update(sealed=b"\x01")
    clear(athlete, 1, "71.4")
    clear(athlete, 2, "70.9", 1)  # he corrected it in the meantime
    clear(athlete, 3, "71.8", 2)
    clear(athlete, 4, "71.1", 3, missing_since=START)
    look()
    assert stored(athlete) == {1: 71.4, 2: 70.9, 3: 71.8, 4: 71.1}
    assert ScaleWeight.objects.of(athlete).get(source_id=4).missing_since == START
    assert in_the_clear(athlete) == 0


def test_a_fetch_seals_the_clear_ones_before_it_stores(world: World, athlete: Athlete) -> None:
    connected(world, athlete, 71.4)
    clear(athlete, 1, "60")  # older than what Withings says now
    world.pass_time(hours=12)
    assert world.fetch(athlete) == "ok"
    assert (stored(athlete), in_the_clear(athlete)) == ({1: 71.4}, 0)


def test_clear_ones_left_are_deleted_with_a_disconnect_and_guard_the_account(
        world: World, athlete: Athlete) -> None:
    connected(world, athlete, 71.4)
    ScaleWeight.objects.of(athlete).delete()
    clear(athlete, 9, "60")
    assert withings_state.state_of(athlete, world.now).scale_weights == 1
    world.server.person = 5
    assert world.connect(athlete) is Ending.OTHER_ACCOUNT
    withings_state.disconnect(athlete, keep_weights=False)
    assert in_the_clear(athlete) == 0


def test_an_account_v070_forgot_does_not_let_another_one_in(world: World, athlete: Athlete) -> None:
    """Its "disconnect and delete" empties the account and can't delete the sealed weights."""
    connected(world, athlete, 71.4)
    WithingsLink.objects.of(athlete).update(mark="", account="")
    world.server.person = 5
    assert world.connect(athlete) is Ending.OTHER_ACCOUNT
    assert stored(athlete) == {1: 71.4}
    withings_state.disconnect(athlete, keep_weights=False)
    assert world.connect(athlete) is Ending.CONNECTED


def test_the_old_table_is_written_anew_once_a_week(world: World, athlete: Athlete,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    connected(world, athlete, 71.4)
    wiped: list[int] = []
    monkeypatch.setattr(sealing, "wipe_the_old_table", lambda: wiped.append(1))
    for days, times in ((1, 0), (7, 1), (1, 1)):
        world.pass_time(days=days)
        assert world.fetch(athlete) == "ok"
        assert len(wiped) == times


def test_a_login_that_can_not_be_sealed_is_a_failed_job_and_stays(world: World, athlete: Athlete,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    connected(world, athlete, 71.4)
    before = clear_login(world, athlete)

    def full(*_: object) -> None:
        raise OSError(28, "no room")

    with monkeypatch.context() as patched:
        patched.setattr(os, "replace", full)
        with pytest.raises(jobs.JobFailed):
            look()
    assert world.login_files()[0].read_bytes() == before
    look()
    assert world.login_files()[0].read_bytes() != before


# ------------------------------------------------------------------ the migration, and the raw files


@pytest.fixture
def the_older_schema() -> Iterator[None]:
    """At v0.7.0's last migration; at the latest again after the test."""
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes("training")
    MigrationExecutor(connection).migrate([("training", "0020_home_cards")])
    try:
        yield
    finally:
        MigrationExecutor(connection).migrate(latest)


def forward() -> None:
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes("training"))


def table_file(table: str) -> bytes:
    with connection.cursor() as cursor:
        cursor.execute("CHECKPOINT")
        cursor.execute("SELECT current_setting('data_directory') || '/' || pg_relation_filepath(%s)", [table])
        row = cursor.fetchone()
    assert row is not None
    return Path(row[0]).read_bytes()


def on_disk(kilograms: Decimal) -> bytes:
    """The bytes PostgreSQL keeps of a ``numeric(6, 3)`` between 1 and 9999: base 10,000."""
    whole, part = divmod(int(kilograms * 1000), 1000)
    return whole.to_bytes(2, "little") + (part * 10).to_bytes(2, "little")


def dumped() -> bytes:
    found = connection.settings_dict
    return subprocess.run(["/usr/lib/postgresql/16/bin/pg_dump", "-h", str(found["HOST"]), "-U",
                           str(found["USER"]), str(found["NAME"])], capture_output=True, check=True).stdout


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("typed", [True, False])
def test_the_migration_seals_every_weight_and_leaves_none_behind(the_older_schema: None,
                                                                 typed: bool) -> None:
    athlete = Athlete.objects.create(email="move@example.invalid")
    BodyMeasurement.objects.bulk_create([BodyMeasurement(
        athlete=athlete, source="withings", source_id=number, kilograms=PLANTED,
        measured_at=MORNING - timedelta(days=number)) for number in range(1, 3001)])
    if typed:
        weight.type_in(athlete, date(2026, 12, 1), 72.0)
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE training_bodymeasurement")
    assert (b"87.654" in dumped(), on_disk(PLANTED) in table_file("training_bodymeasurement")) == (True, True)
    forward()
    assert (in_the_clear(athlete), ScaleWeight.objects.of(athlete).count()) == (0, 3000)
    assert set(stored(athlete).values()) == {87.654}
    assert BodyMeasurement.objects.of(athlete).count() == typed
    dump = dumped()
    assert b"training_scaleweight" in dump
    assert not [word for word in (b"87.654", b"\\x00015666", b"00015666") if word in dump]
    for table in ("training_bodymeasurement", "training_scaleweight"):
        raw = table_file(table)
        assert on_disk(PLANTED) not in raw, table
        assert GRAMS.to_bytes(4, "big") not in raw, table
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM pg_stats WHERE tablename = 'training_bodymeasurement' "
                       "AND most_common_vals::text LIKE '%%87.654%%'")
        assert cursor.fetchone() == (0,)


@pytest.mark.django_db(transaction=True)
def test_the_migration_stopped_before_its_last_step_leaves_none_behind_the_next_time(
        the_older_schema: None, monkeypatch: pytest.MonkeyPatch) -> None:
    athlete = Athlete.objects.create(email="stopped@example.invalid")
    clear(athlete, 1, "87.654")

    def stopped() -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr(sealing, "wipe_the_old_table", stopped)
        with pytest.raises(KeyboardInterrupt):
            forward()
    assert (in_the_clear(athlete), on_disk(PLANTED) in table_file("training_bodymeasurement")) == (0, True)
    forward()
    assert stored(athlete) == {1: 87.654}
    assert on_disk(PLANTED) not in table_file("training_bodymeasurement")


@pytest.mark.django_db(transaction=True)
def test_the_migration_without_a_key_loses_nothing(the_older_schema: None, settings: Settings) -> None:
    athlete = Athlete.objects.create(email="keyless@example.invalid")
    clear(athlete, 1, "87.654")
    key, settings.TRAILDEN_ENCRYPTION_KEY = settings.TRAILDEN_ENCRYPTION_KEY, None
    forward()
    assert (in_the_clear(athlete), ScaleWeight.objects.of(athlete).count()) == (1, 0)
    settings.TRAILDEN_ENCRYPTION_KEY = key
    sealing.move_all_clear()
    assert (in_the_clear(athlete), stored(athlete)) == (0, {1: 87.654})
    assert on_disk(PLANTED) not in table_file("training_bodymeasurement")


@pytest.mark.django_db(transaction=True)
def test_back_keeps_his_own_and_makes_the_next_fetch_read_everything(the_older_schema: None) -> None:
    athlete = Athlete.objects.create(email="back@example.invalid")
    clear(athlete, 1, "87.654")
    weight.type_in(athlete, date(2026, 12, 1), 72.0)
    older = MigrationExecutor(connection).loader.project_state([("training", "0020_home_cards")]).apps
    older.get_model("training", "WithingsLink").objects.create(
        athlete_id=athlete.pk, mark="made-up", changes_until=START, whole_at=START)
    forward()
    assert WithingsLink.objects.of(athlete).get().whole_at == START
    MigrationExecutor(connection).migrate([("training", "0020_home_cards")])
    assert BodyMeasurement.objects.of(athlete).get().day == date(2026, 12, 1)
    link = WithingsLink.objects.of(athlete).values_list("changes_until", "whole_at", "mark")
    assert link.get() == (None, None, "made-up")


@pytest.mark.django_db(transaction=True)
def test_a_table_somebody_reads_is_not_waited_for_long(monkeypatch: pytest.MonkeyPatch,
                                                       caplog: pytest.LogCaptureFixture) -> None:
    import psycopg

    monkeypatch.setattr(sealing, "LOCK_TIMEOUT", "100ms")
    found = {name: str(connection.settings_dict[name]) for name in ("HOST", "USER", "NAME")}
    with psycopg.connect(host=found["HOST"], user=found["USER"], dbname=found["NAME"]) as other:
        other.execute("SELECT count(*) FROM training_bodymeasurement")
        sealing.wipe_the_old_table()
    assert "could not be written anew: OperationalError" in caplog.text
    with connection.cursor() as cursor:
        cursor.execute("SHOW lock_timeout")
        assert cursor.fetchone() == ("0",)
