"""The backup and update fields of the report and the page: what is a problem, and how each is worded."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from status_helpers import assert_shapes, parse_report

from trailden_web.report import (
    BACKUP_STALE_HOURS,
    NEVER,
    RESTORE_TEST_STALE_DAYS,
    UNKNOWN,
    Problem,
    Stamped,
    Status,
    Tunnel,
    UpdateResult,
    WithingsReading,
    ago,
    build_report,
    is_newer,
    page_rows,
    problems,
    release_key,
    safe_newest,
    safe_stamped,
    safe_update_result,
    update_card,
)

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def healthy(**changes: Any) -> Status:
    base = Status(
        version="0.1.2",
        release="v0.1.0",
        now=NOW,
        database_ok=True,
        login_configured=True,
        migrations_unapplied=0,
        worker_minutes_ago=1,
        jobs_queued=0,
        jobs_failed=0,
        data_free_gb=900,
        tunnel=Tunnel.RUNNING,
        update_newest="v0.1.0",
        update_check=Stamped(60, "ok"),
        last_backup=Stamped(300, "ok"),
        backups_kept=15,
        last_restore_test=Stamped(3 * 1440, "ok"),
        withings=WithingsReading(0),
        encryption_key=True,
    )
    return replace(base, **changes)


def lines(status: Status) -> dict[str, str]:
    return parse_report(build_report(status))


def result(outcome: str, **changes: Any) -> UpdateResult:
    base = UpdateResult(5, outcome, "v0.1.0", "v0.2.0", "none", restored=False)
    return replace(base, **changes)


# --- release tags -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("v0.1.0", (0, 1, 0)),
        ("v10.20.30", (10, 20, 30)),
        ("v0.10.0", (0, 10, 0)),
        ("0.1.0", None),
        ("v1.2", None),
        ("v1.2.3.4", None),
        ("v1.2.3-rc1", None),
        ("V1.2.3", None),
        ("v\u0661.2.3", None),
        ("", None),
        (None, None),
        (5, None),
    ],
)
def test_release_key(tag: object, expected: tuple[int, int, int] | None) -> None:
    assert release_key(tag) == expected


@pytest.mark.parametrize(
    ("tag", "release", "newer"),
    [
        ("v0.10.0", "v0.2.0", True),  # by number, not by letters
        ("v0.2.0", "v0.10.0", False),
        ("v0.1.0", "v0.1.0", False),
        ("v1.0.0", "v0.99.99", True),
        ("v0.1.0", "unknown", True),  # a checkout that isn't on a tag is older than every release
        ("junk", "v0.1.0", False),
        ("junk", "unknown", False),
        ("", "unknown", False),
    ],
)
def test_is_newer(tag: str, release: str, newer: bool) -> None:
    assert is_newer(tag, release) is newer


# --- backups and restore tests are problems when they should be ---------------------------------------------


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, ()),
        ({"last_backup": NEVER}, (Problem.BACKUP_NEVER_RAN,)),
        ({"last_backup": UNKNOWN}, (Problem.BACKUP_UNREADABLE,)),
        ({"last_backup": Stamped(5, "dump_failed")}, (Problem.BACKUP_FAILED,)),
        ({"last_backup": Stamped(5, "write_failed")}, (Problem.BACKUP_FAILED,)),
        ({"last_backup": Stamped(BACKUP_STALE_HOURS * 60, "ok")}, ()),
        ({"last_backup": Stamped(BACKUP_STALE_HOURS * 60 + 1, "ok")}, (Problem.BACKUP_STALE,)),
        ({"backups_kept": 0}, (Problem.BACKUPS_NONE,)),  # the result says ok, but the folder is empty
        ({"backups_kept": 0, "last_backup": NEVER}, (Problem.BACKUP_NEVER_RAN,)),  # said once, not twice
        ({"backups_kept": None}, (Problem.BACKUPS_UNREADABLE,)),
        ({"last_restore_test": NEVER}, ()),  # the first one runs on the first of the month
        ({"last_restore_test": UNKNOWN}, ()),
        ({"last_restore_test": Stamped(5, "count_mismatch")}, (Problem.RESTORE_TEST_FAILED,)),
        ({"last_restore_test": Stamped(5, "restore_failed")}, (Problem.RESTORE_TEST_FAILED,)),
        ({"last_restore_test": Stamped(5, "no_backup")}, (Problem.RESTORE_TEST_FAILED,)),
        ({"last_restore_test": Stamped(RESTORE_TEST_STALE_DAYS * 1440, "ok")}, ()),
        (
            {"last_restore_test": Stamped(RESTORE_TEST_STALE_DAYS * 1440 + 1, "ok")},
            (Problem.RESTORE_TEST_STALE,),
        ),
        ({"update_result": result("rollback_failed")}, (Problem.UPDATE_ROLLBACK_FAILED,)),
        ({"update_result": result("rolled_back")}, ()),  # the app is on the old release and fine
        ({"update_result": result("refused")}, ()),
        ({"update_result": UNKNOWN}, ()),
        ({"update_check": UNKNOWN}, ()),
        (
            {
                "last_backup": Stamped(5, "dump_failed"),
                "last_restore_test": Stamped(5, "count_mismatch"),
                "update_result": result("rollback_failed"),
            },
            (Problem.BACKUP_FAILED, Problem.RESTORE_TEST_FAILED, Problem.UPDATE_ROLLBACK_FAILED),
        ),
    ],
)
def test_problems(changes: dict[str, Any], expected: tuple[Problem, ...]) -> None:
    assert problems(healthy(**changes)) == expected


def test_the_new_problems_come_after_the_old_ones() -> None:
    got = problems(healthy(login_configured=False, tunnel=Tunnel.NOT_RUNNING, last_backup=NEVER))
    assert got == (Problem.LOGIN_NOT_CONFIGURED, Problem.TUNNEL_NOT_RUNNING, Problem.BACKUP_NEVER_RAN)


# --- the words in the report ------------------------------------------------------------------------------


def test_a_healthy_report_for_the_new_fields() -> None:
    values = lines(healthy(update_newest="v0.3.0", update_result=result("updated")))
    assert (values["update_available"], values["last_update"], values["last_check_age"]) == (
        "v0.3.0",
        "updated",
        "1 h ago",
    )
    assert (values["last_backup"], values["backups_kept"], values["last_restore_test"]) == (
        "5 h ago (ok)",
        "15",
        "3 d ago (ok)",
    )
    assert values["problems"] == "none"
    assert_shapes(values)


@pytest.mark.parametrize(
    ("newest", "release", "expected"),
    [
        ("v0.2.0", "v0.1.0", "v0.2.0"),
        ("v0.1.0", "v0.1.0", "none"),
        ("v0.1.0", "v0.2.0", "none"),
        ("v0.1.0", "unknown", "v0.1.0"),
        ("none", "v0.1.0", "none"),
        ("unknown", "v0.1.0", "unknown"),
        ("garbage", "v0.1.0", "unknown"),
        ("/etc/training/secrets.env", "v0.1.0", "unknown"),
    ],
)
def test_update_available(newest: str, release: str, expected: str) -> None:
    assert lines(healthy(update_newest=newest, release=release))["update_available"] == expected


@pytest.mark.parametrize(
    ("backup", "expected"),
    [
        (NEVER, "never"),
        (UNKNOWN, "unknown"),
        (Stamped(0, "ok"), "0 h ago (ok)"),
        (Stamped(59, "ok"), "0 h ago (ok)"),
        (Stamped(60, "ok"), "1 h ago (ok)"),
        (Stamped(5000, "dump_failed"), "83 h ago (dump_failed)"),
        (Stamped(-5, "ok"), "0 h ago (ok)"),
        # Whatever is handed over is checked again on the way out.
        (Stamped(5, "MARKER /etc/passwd"), "unknown"),
        ("MARKER", "unknown"),
        (None, "unknown"),
        (5, "unknown"),
        (Stamped(True, "ok"), "unknown"),  # type: ignore[arg-type]
    ],
)
def test_last_backup_is_worded_and_re_checked(backup: object, expected: str) -> None:
    values = lines(healthy(last_backup=backup))  # type: ignore[arg-type]
    assert values["last_backup"] == expected
    assert_shapes(values)


@pytest.mark.parametrize(
    ("test", "expected"),
    [
        (NEVER, "never"),
        (Stamped(1440, "ok"), "1 d ago (ok)"),
        (Stamped(1439, "ok"), "0 d ago (ok)"),
        (Stamped(10 * 1440, "count_mismatch"), "10 d ago (count_mismatch)"),
        (Stamped(5, "great"), "unknown"),
    ],
)
def test_last_restore_test_is_worded(test: object, expected: str) -> None:
    assert lines(healthy(last_restore_test=test))["last_restore_test"] == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kept", "expected"), [(0, "0"), (19, "19"), (None, "unknown"), (-3, "0"), (True, "unknown")]
)
def test_backups_kept(kept: object, expected: str) -> None:
    assert lines(healthy(backups_kept=kept))["backups_kept"] == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("last", "expected"),
    [
        (result("running"), "running"),
        (result("rolled_back"), "rolled_back"),
        (NEVER, "never"),
        (UNKNOWN, "unknown"),
        (result("exploded"), "unknown"),
        (result("updated", step="format-the-disk"), "unknown"),
        (result("updated", from_tag="/etc/passwd"), "unknown"),
        (result("updated", to_tag="v1.2"), "unknown"),
        (result("updated", from_tag="none"), "unknown"),
        ("MARKER", "unknown"),
    ],
)
def test_last_update_is_one_of_the_fixed_words(last: object, expected: str) -> None:
    assert lines(healthy(update_result=last))["last_update"] == expected  # type: ignore[arg-type]


def test_the_readings_are_checked_by_the_safe_functions_too() -> None:
    assert safe_stamped(Stamped(3, "ok"), frozenset({"ok"})) == Stamped(3, "ok")
    assert safe_stamped(Stamped(3, "fine"), frozenset({"ok"})) == UNKNOWN
    assert safe_update_result(result("updated")) == result("updated")
    assert safe_update_result(result("updated", restored="yes")) == UNKNOWN  # type: ignore[arg-type]
    assert safe_newest("v0.1.0") == "v0.1.0"
    assert safe_newest("none") == "none"
    assert safe_newest("x") == UNKNOWN


def test_the_page_rows_have_the_three_backup_lines_and_mark_them() -> None:
    rows = {
        row.label: row
        for row in page_rows(
            healthy(
                last_backup=Stamped(5, "dump_failed"),
                backups_kept=0,
                last_restore_test=Stamped(5, "count_mismatch"),
            ),
            UTC,
        )
    }
    assert (rows["Last backup"].value, rows["Last backup"].good) == ("0 h ago (dump_failed)", False)
    assert (rows["Backups kept"].value, rows["Backups kept"].good) == ("0", False)
    assert (rows["Last restore test"].value, rows["Last restore test"].good) == (
        "0 d ago (count_mismatch)",
        False,
    )
    assert all(row.good for row in page_rows(healthy(), UTC))


# --- the box on the page ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("minutes", "words"),
    [
        (0, "just now"),
        (1, "just now"),
        (2, "2 minutes ago"),
        (119, "119 minutes ago"),
        (120, "2 hours ago"),
        (47 * 60, "47 hours ago"),
        (48 * 60, "2 days ago"),
        (-5, "just now"),
    ],
)
def test_ago(minutes: int, words: str) -> None:
    assert ago(minutes) == words


def test_the_card_for_a_newer_release() -> None:
    card = update_card(healthy(update_newest="v0.2.0"))
    assert (card.running, card.update_to, card.can_check, card.note, card.good) == (
        "v0.1.0",
        "v0.2.0",
        True,
        "",
        True,
    )
    assert card.newest == "v0.2.0 (newer than the one running)"
    assert card.last_check == "60 minutes ago"
    assert card.last_update == "none yet"


def test_the_card_when_a_request_waits_or_an_update_runs() -> None:
    waiting = update_card(healthy(update_newest="v0.2.0", update_request_waiting=True))
    assert (waiting.update_to, waiting.can_check) == (None, False)
    assert "waiting for the NAS" in waiting.note
    running = update_card(healthy(update_newest="v0.2.0", update_result=result("running")))
    assert (running.update_to, running.can_check) == (None, False)
    assert "An update is running" in running.note
    crashed = update_card(healthy(update_newest="v0.2.0", update_result=result("running", minutes_ago=500)))
    assert (crashed.update_to, crashed.can_check) == ("v0.2.0", True)


@pytest.mark.parametrize("step", ["restore", "rollback", "none"])
def test_the_card_offers_no_update_while_a_failed_rollback_is_on_record(step: str) -> None:
    card = update_card(healthy(update_newest="v0.2.0", update_result=result("rollback_failed", step=step)))
    assert (card.update_to, card.can_check, card.good) == (None, True, False)
    assert card.repair == ("The last update needs fixing on the NAS first (see \"If an update fails\" in "
                           "ops/README.md). Until then the NAS refuses an update from this page; \"Check for "
                           "updates\" still works.")
    assert update_card(healthy(update_newest="v0.2.0", update_result=result("rolled_back"))).repair == ""


@pytest.mark.parametrize(
    ("to_tag", "words"),
    [
        ("v0.2.0",
         "The update to v0.2.0 was cut off before it ended (5 minutes ago), and nothing was rolled back."),
        ("none", "An update was cut off before it ended (5 minutes ago), and nothing was rolled back."),
    ],
)
def test_an_update_that_was_cut_off_has_a_sentence_of_its_own(to_tag: str, words: str) -> None:
    cut_off = result("rollback_failed", step="none", to_tag=to_tag)
    said = update_card(healthy(update_result=cut_off)).last_update
    assert said.startswith(words)
    assert 'see "If an update fails" in ops/README.md, part "If an update was cut off".' in said
    assert "while  (" not in said


def test_the_card_right_after_a_press_shows_no_button() -> None:
    paced = update_card(healthy(update_newest="v0.2.0", update_pressed_just_now=True))
    assert (paced.update_to, paced.can_check) == (None, False)
    assert paced.note == "A button was pressed a moment ago. Reload this page in a few seconds."
    # Not a problem: it ends by itself.
    assert problems(healthy(update_pressed_just_now=True)) == ()


@pytest.mark.parametrize(
    ("changes", "stuck"),
    [
        ({"update_request_waiting": True, "update_request_minutes_ago": 4}, False),
        ({"update_request_waiting": True, "update_request_minutes_ago": 5}, True),
        ({"update_request_waiting": True, "update_request_minutes_ago": 500}, True),
        ({"update_request_waiting": True, "update_request_minutes_ago": None}, False),  # age not readable
        ({"update_request_waiting": False, "update_request_minutes_ago": 500}, False),
        # A request waits for the update that runs (the service runs one at a time): not stuck.
        ({"update_request_waiting": True, "update_request_minutes_ago": 30,
          "update_result": result("running")}, False),
        ({"update_request_waiting": True, "update_request_minutes_ago": 30,
          "update_result": result("running", minutes_ago=500)}, True),  # a crashed update: nothing runs
        ({"update_request_waiting": True, "update_request_minutes_ago": -3}, False),
        ({"update_request_waiting": True, "update_request_minutes_ago": True}, False),  # not a number
    ],
)
def test_a_request_nobody_picks_up_is_a_problem_after_five_minutes(changes: dict[str, Any],
                                                                    stuck: bool) -> None:
    status = healthy(**changes)
    assert (Problem.UPDATE_REQUEST_STUCK in problems(status)) is stuck
    assert ("update_request_stuck" in lines(status)["problems"]) is stuck
    note = update_card(status).note
    assert ("The NAS has not picked it up" in note) is stuck


def test_the_stuck_request_comes_last_in_the_problems() -> None:
    status = healthy(update_request_waiting=True, update_request_minutes_ago=9,
                     update_result=result("rollback_failed"), last_backup=NEVER)
    assert problems(status) == (Problem.BACKUP_NEVER_RAN, Problem.UPDATE_ROLLBACK_FAILED,
                                Problem.UPDATE_REQUEST_STUCK)


@pytest.mark.parametrize(
    ("check", "words"),
    [
        (NEVER, "never"),
        (UNKNOWN, "unknown (the file could not be read)"),
        (Stamped(30, "ok"), "30 minutes ago"),
        (Stamped(30, "fetch_failed"), "30 minutes ago - the repository could not be reached"),
        (Stamped(30, "no_tags"), "30 minutes ago - no release tag found"),
    ],
)
def test_the_card_words_the_last_check(check: object, words: str) -> None:
    assert update_card(healthy(update_check=check)).last_check == words  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("newest", "words"),
    [
        ("v0.1.0", "v0.1.0 (nothing newer)"),
        ("none", "no release yet"),
        ("unknown", "not known yet: check for updates"),
        ("MARKER", "not known yet: check for updates"),
    ],
)
def test_the_card_words_the_newest_release(newest: str, words: str) -> None:
    card = update_card(healthy(update_newest=newest))
    assert card.newest == words
    assert card.update_to is None


def test_the_card_never_offers_a_button_for_something_that_is_not_a_release_tag() -> None:
    assert update_card(healthy(update_newest="v0.2.0; rm -rf /")).update_to is None
    assert update_card(healthy(update_newest="v0.2.0", release="v0.2.0")).update_to is None
