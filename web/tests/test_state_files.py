"""The strict readers of the files ops/ leaves for the status page, and the writer of the update request.

Nothing from a file is believed unless it is exactly the shape the scripts write: anything else is
"unknown", a file that isn't there is "never", and no text of a file ever comes back out.
"""

from __future__ import annotations

import os
import stat
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from trailden_web import statefiles
from trailden_web.report import NEVER, UNKNOWN, Stamped, UpdateResult

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)

CHECK = "time=2026-12-05T09:00:00Z\noutcome=ok\nstep=none\n"
UPDATE_RESULT = "time=2026-12-05T11:30:00Z\nfrom=v0.1.0\nto=v0.2.0\noutcome=updated\nstep=none\nrestored=no\n"
BACKUP = "time=2026-12-05T03:31:12Z\noutcome=ok\nkind=nightly\nsize_mb=12\nkept=19\nunlisted_files=0\n"
RESTORE_TEST = (
    "time=2026-12-01T05:02:00Z\noutcome=count_mismatch\ntables=6\nmismatched=2\n"
    "mismatched_tables=core_athlete,core_other\nmigrations=same\nunlisted_files=2\n"
)


def result_text(**changes: str) -> str:
    """An update-result file, from the usual values and the changes."""
    fields = {"time": "2026-12-05T11:30:00Z", "from": "v0.1.0", "to": "v0.2.0", "outcome": "updated",
              "step": "none", "restored": "no", **changes}
    return "".join(f"{key}={value}\n" for key, value in fields.items())


def put(tmp_path: Path, text: str | bytes, name: str = "file") -> Path:
    path = tmp_path / name
    path.write_bytes(text.encode() if isinstance(text, str) else text)
    return path


# --- what the scripts really write ------------------------------------------------------------------------


def test_a_check_result(tmp_path: Path) -> None:
    assert statefiles.read_update_check(put(tmp_path, CHECK), now=NOW) == Stamped(180, "ok")
    for outcome in ("fetch_failed", "no_tags"):
        text = CHECK.replace("outcome=ok", f"outcome={outcome}")
        assert statefiles.read_update_check(put(tmp_path, text), now=NOW) == Stamped(180, outcome, "none")


def test_an_update_result(tmp_path: Path) -> None:
    got = statefiles.read_update_result(put(tmp_path, UPDATE_RESULT), now=NOW)
    assert got == UpdateResult(30, "updated", "v0.1.0", "v0.2.0", "none", restored=False)
    rolled = result_text(
        **{"from": "unknown", "outcome": "rolled_back", "step": "bootstrap", "restored": "yes"}
    )
    assert statefiles.read_update_result(put(tmp_path, rolled), now=NOW) == UpdateResult(
        30, "rolled_back", "unknown", "v0.2.0", "bootstrap", restored=True
    )


def test_a_backup_result(tmp_path: Path) -> None:
    assert statefiles.read_backup_result(put(tmp_path, BACKUP), now=NOW) == Stamped(508, "ok")
    failed = BACKUP.replace("outcome=ok", "outcome=dump_failed")
    assert statefiles.read_backup_result(put(tmp_path, failed), now=NOW) == Stamped(508, "dump_failed")


def test_a_restore_test_result(tmp_path: Path) -> None:
    got = statefiles.read_restore_test_result(put(tmp_path, RESTORE_TEST), now=NOW)
    assert got == Stamped(4 * 24 * 60 + 6 * 60 + 58, "count_mismatch", "none", 2)


def test_the_update_available_file(tmp_path: Path) -> None:
    assert statefiles.read_update_available(put(tmp_path, "v0.10.0\n")) == "v0.10.0"


# --- everything else is "never" or "unknown" ---------------------------------------------------------------


def test_a_file_that_is_not_there_is_never(tmp_path: Path) -> None:
    missing = tmp_path / "nope"
    assert statefiles.read_update_check(missing, now=NOW) == NEVER
    assert statefiles.read_update_result(missing, now=NOW) == NEVER
    assert statefiles.read_backup_result(missing, now=NOW) == NEVER
    assert statefiles.read_restore_test_result(missing, now=NOW) == NEVER
    assert statefiles.read_update_available(missing) == NEVER


BAD_TEXTS = [
    "",
    "\n",
    "garbage\n",
    "MARKER-text\n",
    BACKUP.rstrip("\n"),  # no line end: the scripts always write one
    BACKUP + "extra=1\n",  # an extra key
    BACKUP + "\n",  # an empty line at the end
    BACKUP.replace("outcome=ok", "outcome=ok\noutcome=ok"),  # twice
    BACKUP.replace("kind=nightly\n", ""),  # a key missing
    # the wrong order
    "outcome=ok\ntime=2026-12-05T03:31:12Z\nkind=nightly\nsize_mb=12\nkept=19\nunlisted_files=0\n",
    BACKUP.replace("outcome=ok", "outcome=great"),  # an outcome nobody writes
    BACKUP.replace("outcome=ok", "outcome=OK"),
    BACKUP.replace("outcome=ok", "outcome=ok "),
    BACKUP.replace("outcome=ok", "outcome= ok"),
    BACKUP.replace("nightly", "weekly"),
    BACKUP.replace("size_mb=12", "size_mb=-1"),
    BACKUP.replace("size_mb=12", "size_mb=1e3"),
    BACKUP.replace("size_mb=12", "size_mb=" + "9" * 10),
    BACKUP.replace("2026-12-05T03:31:12Z", "2026-12-05 03:31:12"),
    BACKUP.replace("2026-12-05T03:31:12Z", "2026-13-05T03:31:12Z"),  # no such month
    BACKUP.replace("2026-12-05T03:31:12Z", "2026-02-30T03:31:12Z"),
    BACKUP.replace("2026-12-05T03:31:12Z", "2026-12-05T03:31:12+00:00"),
    BACKUP.replace("12", "\u0661\u0662"),  # Arabic-Indic digits
    BACKUP.replace("ok", "ók"),  # not ASCII
    BACKUP.replace("\n", "\r\n"),
    BACKUP.replace("=", " = ", 1),
    BACKUP + "x" * 600,  # too big
    "time=2026-12-05T03:31:12Z\noutcome=ok\nkind=nightly\nsize_mb=12\nkept=19\nunlisted_files=0\x00\n",
]


@pytest.mark.parametrize("text", BAD_TEXTS)
def test_a_file_that_is_not_exactly_right_is_unknown(tmp_path: Path, text: str) -> None:
    path = put(tmp_path, text)
    assert statefiles.read_backup_result(path, now=NOW) == UNKNOWN


@pytest.mark.parametrize(
    "changes",
    [
        {"from": "v1.2"},
        {"to": "unknown"},  # "to" is a tag or none
        {"from": "none"},  # "from" is a tag or unknown
        {"step": "format-the-disk"},
        {"restored": "maybe"},
        {"outcome": "exploded"},
        {"to": "../../etc"},
    ],
)
def test_an_update_result_with_a_word_nobody_writes_is_unknown(
    tmp_path: Path, changes: dict[str, str]
) -> None:
    assert statefiles.read_update_result(put(tmp_path, result_text(**changes)), now=NOW) == UNKNOWN



@pytest.mark.parametrize(
    "text",
    [
        RESTORE_TEST.replace("core_athlete,core_other", "core_athlete;core_other"),
        RESTORE_TEST.replace("core_athlete,core_other", "Core_Athlete"),
        RESTORE_TEST.replace("core_athlete,core_other", "../etc/passwd"),
        RESTORE_TEST.replace(
            "core_athlete,core_other", ",".join(f"t{i}" for i in range(21))
        ),  # more than 20 names
        RESTORE_TEST.replace("core_athlete,core_other", "x" * 64),
        RESTORE_TEST.replace("migrations=same", "migrations=maybe"),
        RESTORE_TEST.replace("outcome=count_mismatch", "outcome=ok\noutcome=ok"),
    ],
)
def test_a_restore_test_with_odd_names_is_unknown(tmp_path: Path, text: str) -> None:
    assert statefiles.read_restore_test_result(put(tmp_path, text), now=NOW) == UNKNOWN


@pytest.mark.parametrize(
    "text",
    [
        "",
        "\n",
        "v0.10.0",
        "v0.10.0\n\n",
        "v0.10.0\nv0.2.0\n",
        "v0.10",
        "V0.10.0\n",
        "v0.10.0 \n",
        " v0.10.0\n",
        "v0.10.0-rc1\n",
        "v\u0663.0.0\n",
        "unknown\n",
        "v0.10.0\x00\n",
        "MARKER-tag\n",
    ],
)
def test_update_available_is_one_release_tag_or_unknown(tmp_path: Path, text: str) -> None:
    assert statefiles.read_update_available(put(tmp_path, text)) == UNKNOWN


def test_a_link_is_never_followed(tmp_path: Path) -> None:
    target = put(tmp_path, BACKUP, "real")
    link = tmp_path / "link"
    link.symlink_to(target)
    assert statefiles.read_backup_result(link, now=NOW) == UNKNOWN
    assert statefiles.read_update_available(link) == UNKNOWN
    dangling = tmp_path / "dangling"
    dangling.symlink_to(tmp_path / "gone")
    assert statefiles.read_backup_result(dangling, now=NOW) == UNKNOWN


def test_a_folder_or_a_pipe_is_not_a_file(tmp_path: Path) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    assert statefiles.read_backup_result(folder, now=NOW) == UNKNOWN
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    assert statefiles.read_backup_result(pipe, now=NOW) == UNKNOWN  # and it does not wait for a writer


def test_a_huge_file_is_not_read_whole(tmp_path: Path) -> None:
    path = put(tmp_path, BACKUP + "x" * 10_000_000)
    assert statefiles.read_backup_result(path, now=NOW) == UNKNOWN


def test_a_time_in_the_future_is_age_zero_not_negative(tmp_path: Path) -> None:
    future = (NOW + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    text = BACKUP.replace("2026-12-05T03:31:12Z", future)
    assert statefiles.read_backup_result(put(tmp_path, text), now=NOW) == Stamped(0, "ok")


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read a file whatever its mode")
def test_a_file_that_cannot_be_opened_is_unknown(tmp_path: Path) -> None:
    path = put(tmp_path, BACKUP)
    path.chmod(0)
    assert statefiles.read_backup_result(path, now=NOW) == UNKNOWN


# --- the backup folder -------------------------------------------------------------------------------------


SHA = "a" * 64


def manifest_line(name: str, kind: str = "nightly") -> str:
    return f"{name} 7 {SHA} {kind} 2026-12-05T03:31:12Z\n"


def test_only_dumps_named_exactly_like_the_script_names_them_and_listed_are_counted(tmp_path: Path) -> None:
    good = [
        "trailden-20261205T033112Z.dump",
        "trailden-20261204T033112Z.dump",
        "trailden-20261203T101500Z-pre-update.dump",
        "trailden-20261203T111500Z-pre-import.dump",  # before the real import of both exports (part 4b)
    ]
    odd = [
        "notes.txt",
        "trailden-2026.dump",
        "trailden-20261205T033112Z.dump.partial",
        ".partial.abc",
        "trailden-20261205T033112Z.dump.bak",
        "TRAILDEN-20261205T033112Z.dump",
        "MARKER-backup-file.dump",
        "trailden-\u0662\u0660\u0662\u0666\u0661\u0662\u0660\u0665T033112Z.dump",
        " trailden-20261205T033112Z.dump",
    ]
    folder = tmp_path / "backups"
    folder.mkdir()
    for name in [*good, *odd]:
        (folder / name).write_bytes(b"made up")
    (folder / "trailden-20261202T033112Z.dump.d").mkdir()
    (folder / "trailden-20261201T033112Z.dump").mkdir()  # a folder with the right name is not a dump
    (folder / "trailden-20261130T033112Z.dump").symlink_to(folder / good[0])  # nor is a link
    # In the folder with a perfect name, but not in the manifest (somebody else put it there): no backup.
    (folder / "trailden-20261129T033112Z.dump").write_bytes(b"planted")
    listed = [*good, "trailden-20261202T033112Z.dump", "trailden-20261201T033112Z.dump",
              "trailden-20261130T033112Z.dump", "trailden-20261128T033112Z.dump"]  # the last one is gone
    kinds = {good[2]: "pre-update", good[3]: "pre-import"}
    manifest = put(tmp_path, "".join(manifest_line(name, kinds.get(name, "nightly")) for name in listed),
                   "backups-manifest")
    assert statefiles.count_backups(folder, manifest) == 4
    # The last backup's result, of each kind the script writes.
    for kind in ("nightly", "pre-update", "pre-import"):
        result = put(tmp_path, BACKUP.replace("kind=nightly", f"kind={kind}"), f"result-{kind}")
        assert statefiles.read_backup_result(result, now=NOW) == Stamped(508, "ok")


def test_a_dump_counts_only_when_the_manifest_lists_it(tmp_path: Path) -> None:
    (tmp_path / "trailden-20261205T033112Z.dump").write_bytes(b"made up")
    assert statefiles.count_backups(tmp_path, tmp_path / "no-manifest") == 0  # nothing was ever recorded
    empty = put(tmp_path, "", "empty")
    assert statefiles.count_backups(tmp_path, empty) == 0


@pytest.mark.parametrize(
    "line",
    [
        f"trailden-20261205T033112Z.dump 7 {'a' * 63} nightly 2026-12-05T03:31:12Z",  # a short hash
        f"trailden-20261205T033112Z.dump 7 {'A' * 64} nightly 2026-12-05T03:31:12Z",
        f"trailden-20261205T033112Z.dump 7 {SHA} weekly 2026-12-05T03:31:12Z",
        f"trailden-20261205T033112Z.dump 7 {SHA} nightly 2026-12-05 03:31:12",
        f"trailden-20261205T033112Z.dump -7 {SHA} nightly 2026-12-05T03:31:12Z",
        f"x trailden-20261205T033112Z.dump 7 {SHA} nightly 2026-12-05T03:31:12Z",
        f"trailden-20261205T033112Z.dump  7 {SHA} nightly 2026-12-05T03:31:12Z",
        "trailden-20261205T033112Z.dump",
    ],
)
def test_a_manifest_line_that_is_not_exactly_right_lists_nothing(tmp_path: Path, line: str) -> None:
    (tmp_path / "trailden-20261205T033112Z.dump").write_bytes(b"made up")
    manifest = put(tmp_path, line + "\n", "manifest")
    assert statefiles.count_backups(tmp_path, manifest) == 0


def test_an_unreadable_manifest_is_unknown_and_a_link_to_one_is_not_followed(tmp_path: Path) -> None:
    real = put(tmp_path, manifest_line("trailden-20261205T033112Z.dump"), "real")
    (tmp_path / "trailden-20261205T033112Z.dump").write_bytes(b"made up")
    link = tmp_path / "link"
    link.symlink_to(real)
    assert statefiles.count_backups(tmp_path, link) is None
    assert statefiles.count_backups(tmp_path, tmp_path) is None  # a folder
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    assert statefiles.count_backups(tmp_path, pipe) is None  # and it does not wait for a writer
    assert statefiles.count_backups(tmp_path, put(tmp_path, b"x" * 20_000, "big")) is None


def test_a_missing_backup_folder_holds_none_and_an_unreadable_one_is_unknown(tmp_path: Path) -> None:
    manifest = put(tmp_path, manifest_line("trailden-20261205T033112Z.dump"), "manifest")
    assert statefiles.count_backups(tmp_path / "nope", manifest) == 0
    plain = put(tmp_path, "a file, not a folder")
    assert statefiles.count_backups(plain, manifest) is None


# --- the request -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["check", "update v0.2.0", "update v10.20.30"])
def test_a_request_is_one_exact_line_with_the_right_mode(tmp_path: Path, text: str) -> None:
    target = tmp_path / "update-request"
    statefiles.write_update_request(target, text)
    assert target.read_bytes() == text.encode() + b"\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert [p.name for p in tmp_path.iterdir()] == ["update-request"]  # no temporary file left behind


@pytest.mark.parametrize(
    "text",
    [
        "",
        "check\n",
        "Check",
        "update",
        "update v1",
        "update  v0.2.0",
        "update v0.2.0\n",
        "update v0.2.0-rc1",
        "update ../x",
        "check\ncheck",
        "update v\u0663.0.0",
        "x" * 100,
    ],
)
def test_anything_else_is_refused_and_nothing_is_written(tmp_path: Path, text: str) -> None:
    with pytest.raises(ValueError, match="not a request"):
        statefiles.write_update_request(tmp_path / "update-request", text)
    assert list(tmp_path.iterdir()) == []


def test_a_request_while_one_waits_is_refused_and_the_waiting_one_is_kept(tmp_path: Path) -> None:
    # Review 3, A5: the check before and the write were two steps, and the write replaced what was there.
    target = tmp_path / "update-request"
    statefiles.write_update_request(target, "update v0.2.0")
    with pytest.raises(FileExistsError):
        statefiles.write_update_request(target, "check")
    assert target.read_bytes() == b"update v0.2.0\n"
    assert [p.name for p in tmp_path.iterdir()] == ["update-request"]  # no temporary file left behind


def test_a_link_where_the_request_goes_is_never_replaced_or_followed(tmp_path: Path) -> None:
    target = tmp_path / "update-request"
    target.symlink_to(tmp_path / "elsewhere")
    with pytest.raises(FileExistsError):
        statefiles.write_update_request(target, "check")
    assert target.is_symlink()
    assert not (tmp_path / "elsewhere").exists()


def test_of_two_requests_written_at_the_same_moment_exactly_one_is_kept(tmp_path: Path) -> None:
    target = tmp_path / "update-request"
    def write(text: str, start: threading.Barrier, results: dict[str, str]) -> None:
        start.wait()
        try:
            statefiles.write_update_request(target, text)
            results[text] = "written"
        except FileExistsError:
            results[text] = "refused"

    for _ in range(40):
        results: dict[str, str] = {}
        start = threading.Barrier(2)
        threads = [threading.Thread(target=write, args=(text, start, results))
                   for text in ("update v0.2.0", "check")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert sorted(results.values()) == ["refused", "written"]
        winner = next(text for text, what in results.items() if what == "written")
        assert target.read_bytes() == winner.encode() + b"\n"  # the one told "written" is the one there
        target.unlink()
    assert list(tmp_path.iterdir()) == []


def test_a_request_appears_all_at_once_or_not_at_all(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "update-request"
    seen: list[bool] = []
    real_link = os.link

    def watch(source: str | Path, destination: str | Path) -> None:
        seen.append(target.exists())  # before the link the real name is not there yet ...
        assert Path(source).read_bytes() == b"check\n"  # ... and the file that is linked is already complete
        real_link(source, destination)

    monkeypatch.setattr(os, "link", watch)
    statefiles.write_update_request(target, "check")
    assert seen == [False]
    assert target.read_bytes() == b"check\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o640


def test_a_failed_write_leaves_neither_a_temporary_file_nor_a_half_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "update-request"

    def fail(source: str | Path, destination: str | Path) -> None:
        raise OSError("MARKER-disk-error")

    monkeypatch.setattr(os, "link", fail)
    with pytest.raises(OSError, match="MARKER"):
        statefiles.write_update_request(target, "update v0.2.0")
    assert list(tmp_path.iterdir()) == []


def test_a_folder_that_is_not_there_is_an_error_not_a_crash_in_the_page(tmp_path: Path) -> None:
    with pytest.raises(OSError, match=r"No such file"):
        statefiles.write_update_request(tmp_path / "nope" / "update-request", "check")


def test_a_waiting_request_is_seen_even_when_it_is_a_link(tmp_path: Path) -> None:
    target = tmp_path / "update-request"
    assert statefiles.request_waiting(target) is False
    target.symlink_to(tmp_path / "gone")
    assert statefiles.request_waiting(target) is True


def test_the_newest_release_is_none_only_after_a_check_that_found_no_tag() -> None:
    assert statefiles.newest_release("v0.2.0", Stamped(1, "ok")) == "v0.2.0"
    assert statefiles.newest_release(NEVER, Stamped(1, "no_tags")) == "none"
    assert statefiles.newest_release(NEVER, Stamped(1, "ok")) == UNKNOWN
    assert statefiles.newest_release(NEVER, NEVER) == UNKNOWN
    assert statefiles.newest_release(UNKNOWN, Stamped(1, "no_tags")) == UNKNOWN
