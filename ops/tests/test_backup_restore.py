"""backup.sh, restore-test.sh and restore.sh, against a private PostgreSQL 16 with the app's own tables.

The database is filled by the app's real ``migrate`` (Procrastinate's types, functions and triggers
included), then with made-up rows, and owned by a plain role, the way bootstrap leaves it. ``runuser`` and
``setpriv`` are stand-ins that just run the command; ``systemctl``, ``systemd-run`` and ``curl`` are
recording stand-ins.
Everything else (pg_dump, pg_restore, psql, createdb, the scripts) is real.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from ops_helpers import (
    OPS,
    PG_BIN,
    PrivateCluster,
    Sandbox,
    hold_lock_file,
    state_file,
    stop_holder,
    write_script,
)

from trailden_web import statefiles
from trailden_web.report import Stamped

LIB = OPS / "lib.sh"
NAME = re.compile(r"trailden-[0-9]{8}T[0-9]{6}Z(-pre-update|-pre-import)?\.dump")


# --- the rotation rule, on fixed names (no database, no clock) -------------------------------------------


def bash_lines(snippet: str, *args: str) -> list[str]:
    reply = subprocess.run(
        ["bash", "-c", f"source {LIB}; {snippet}", "_", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return reply.stdout.splitlines()


def nightly(day: str) -> str:
    return f"trailden-{day}T033112Z.dump"


def pre_update(day: str) -> str:
    return f"trailden-{day}T101500Z-pre-update.dump"


def pre_import(day: str) -> str:
    return f"trailden-{day}T111500Z-pre-import.dump"


def deleted(names: list[str]) -> list[str]:
    return bash_lines('printf "%s\\n" "$1" | backup_names_to_delete', "\n".join(names))


def days(first: str, count: int) -> list[str]:
    """``count`` consecutive days ending on ``first`` (yyyymmdd), newest first, as nightly names."""
    day = datetime.strptime(first, "%Y%m%d").replace(tzinfo=UTC)
    return [nightly(datetime.fromordinal(day.toordinal() - i).strftime("%Y%m%d")) for i in range(count)]


def test_the_newest_14_nightly_dumps_are_kept() -> None:
    names = days("20261205", 20)  # 5 December back to 16 November
    assert deleted(names) == sorted(days("20261121", 6))  # 16 to 21 November: only the newest 14 stay
    assert deleted(names[:14]) == []


def test_the_newest_dump_of_each_of_the_12_newest_months_is_kept_too() -> None:
    recent = days("20261205", 14)  # 5 December back to 22 November
    older = [
        nightly(day)
        for day in (
            "20261110",
            "20261103",  # November: 30 November is the month's newest, so both of these go
            "20261031",
            "20261002",  # October: 31 October stays
            "20260915",
            "20260820",
            "20260718",
            "20260611",
            "20260509",
            "20260401",
            "20260306",
            "20260214",
            "20260131",
            "20260105",  # January 2026: two dumps, the newest stays
            "20251231",
            "20251201",  # December 2025 is the 13th month: both go
            "20240101",  # and so does everything older
        )
    ]
    assert deleted([*recent, *older]) == sorted(
        [
            nightly("20261110"),
            nightly("20261103"),
            nightly("20261002"),
            nightly("20260105"),
            nightly("20251231"),
            nightly("20251201"),
            nightly("20240101"),
        ]
    )


def test_months_are_counted_among_months_that_have_dumps_not_by_the_calendar() -> None:
    # Backups stopped for two years: the history before the gap must not be thrown away because of it.
    names = [
        *days("20261205", 14),
        nightly("20240815"),
        nightly("20240801"),
        nightly("20240701"),
        nightly("20240630"),
    ]
    # 15 August, 1 July and 30 June are the newest of their months and stay; only the second August one goes.
    assert deleted(names) == [nightly("20240801")]


def test_pre_update_dumps_have_their_own_five_and_never_count_as_nightly() -> None:
    pre = [
        pre_update(day)
        for day in ("20261201", "20261110", "20261015", "20260901", "20260815", "20260701", "20260601")
    ]
    assert deleted(pre) == sorted([pre_update("20260701"), pre_update("20260601")])
    # Alongside nightly ones they change nothing there, and nothing there changes them.
    mixed = [*pre, *days("20261205", 14)]
    assert deleted(mixed) == sorted([pre_update("20260701"), pre_update("20260601")])


def test_pre_import_dumps_have_their_own_three_and_the_oldest_and_count_as_nothing_else() -> None:
    """The dump ops/import.sh takes before the real import of both exports (importer part 4b): the newest 3,
    and the oldest one, the way back to before an import that took more than one run (final check 3, S1)."""
    taken = [pre_import(day) for day in ("20261210", "20261209", "20261208", "20261207", "20261101")]
    assert deleted(taken) == [pre_import("20261207")]
    pre = [pre_update(day) for day in ("20261201", "20261110", "20261015", "20260901", "20260815")]
    mixed = [*taken, *pre, *days("20261205", 14)]
    assert deleted(mixed) == [pre_import("20261207")]
    names = "\n".join(mixed)
    assert bash_lines('printf "%s\\n" "$1" | newest_backup pre-import', names) == [pre_import("20261210")]
    assert bash_lines('printf "%s\\n" "$1" | oldest_backup pre-import', names) == [pre_import("20261101")]
    # Never taken for a nightly dump (the restore test's pick) or for an update's.
    assert bash_lines('printf "%s\\n" "$1" | newest_backup nightly', names) == [nightly("20261205")]
    assert bash_lines('printf "%s\\n" "$1" | newest_backup pre-update', names) == [pre_update("20261201")]
    assert bash_lines('printf "%s\\n" "$1" | newest_backup nightly', "\n".join(taken)) == []
    assert bash_lines('printf "%s\\n" "$1" | oldest_backup pre-import', "\n".join(days("20261205", 3))) == []


def test_the_oldest_pre_import_dump_is_never_rotated_away() -> None:
    """Twelve real runs of the import, one a day, each rotating what the one before left: the first dump is
    kept every time, and never more than 4 pre-import dumps stay (the newest 3 and the oldest)."""
    kept: list[str] = []
    for day in range(1, 13):
        kept = [pre_import(f"202612{day:02d}"), *kept]
        gone = deleted(kept)
        kept = [name for name in kept if name not in gone]
        assert pre_import("20261201") in kept, day
        assert len(kept) <= 4
    assert kept == [pre_import(f"202612{day}") for day in ("12", "11", "10", "01")]


def test_names_that_are_not_ours_are_never_listed_for_deletion() -> None:
    odd = [
        "notes.txt",
        "trailden-2026.dump",
        f"{nightly('20261205')}.partial",
        ".partial.abc123",
        "x trailden-20261205T033112Z.dump",
        "trailden-20261205T033112Z.dump.bak",
        "TRAILDEN-20261205T033112Z.dump",
        "trailden-20261205T033112Z-pre.dump",
        "trailden-2026120T033112Z.dump",
        "trailden-20261205T03311Z.dump",
        "trailden-\u0662\u0660\u0662\u0666\u0661\u0662\u0660\u0665T033112Z.dump",
        "",
    ]
    assert deleted([*odd, *days("20261205", 20)]) == sorted(days("20261121", 6))


def test_the_rotation_goes_by_the_date_in_the_name_not_by_file_times(tmp_path: Path) -> None:
    # A file's own time is "now" for all of them: only the names say which are old.
    box = Sandbox(tmp_path)
    for name in days("20200120", 20):
        (box.backups / name).write_bytes(b"x")
    assert sorted(
        bash_lines('printf "%s\\n" "$@" | backup_names_to_delete', *(p.name for p in box.backups.iterdir()))
    ) == (sorted(days("20200106", 6)))


def test_newest_backup_picks_by_kind() -> None:
    names = "\n".join(
        [nightly("20261201"), nightly("20261204"), pre_update("20261205"), pre_update("20261103"), "junk"]
    )
    assert bash_lines('printf "%s\\n" "$1" | newest_backup nightly', names) == [nightly("20261204")]
    assert bash_lines('printf "%s\\n" "$1" | newest_backup pre-update', names) == [pre_update("20261205")]
    assert bash_lines('printf "%s\\n" "$1" | newest_backup nightly', "junk") == []


# --- the real thing ---------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def cluster() -> Iterator[PrivateCluster]:
    server = PrivateCluster()
    try:
        server.start()
        yield server
    finally:
        server.stop()


def seed(cluster: PrivateCluster) -> None:
    cluster.sql(
        "training",
        """
        INSERT INTO core_athlete (email, created_at) VALUES
            ('made-up-one@example.invalid', now()), ('made-up-two@example.invalid', now());
        INSERT INTO core_workerheartbeat (name, seen_at) VALUES ('worker', now());
        INSERT INTO procrastinate_jobs (queue_name, task_name, lock, args, status, abort_requested)
            VALUES ('default', 'made.up.task', 'lock-1', '{"note": "made up"}',
                    'todo'::procrastinate_job_status, false)""",
    )


@pytest.fixture
def box(tmp_path: Path, cluster: PrivateCluster) -> Sandbox:
    cluster.fresh_live_database()
    seed(cluster)
    return Sandbox(tmp_path, extra_path=[str(PG_BIN)], extra_env=cluster.sandbox_env)


def backup_files(box: Sandbox) -> list[str]:
    return sorted(p.name for p in box.backups.iterdir() if NAME.fullmatch(p.name))


def count(cluster: PrivateCluster, table: str, db: str = "training") -> int:
    return int(cluster.sql(db, f"SELECT count(*) FROM {table}"))


def make_old_dumps(box: Sandbox, names: list[str]) -> None:
    """Dump-shaped files that backup.sh did NOT make: in the folder, not in the manifest."""
    for name in names:
        (box.backups / name).write_bytes(b"made up")


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def record(box: Sandbox, name: str, data: bytes | None = None, kind: str | None = None) -> None:
    """Enter a dump that is already in the folder in the manifest, as backup.sh does (the sha256 of ``data``,
    or of the file as it is)."""
    content = (box.backups / name).read_bytes() if data is None else data
    kind = kind or ("pre-update" if name.endswith("-pre-update.dump") else "nightly")
    with (box.state / "backups").open("a") as handle:
        handle.write(f"{name} {len(content)} {sha256_of(content)} {kind} 2026-12-05T03:31:12Z\n")


def make_listed_dumps(box: Sandbox, names: list[str]) -> None:
    """Dumps that backup.sh made (as far as the manifest says): in the folder AND in the manifest."""
    for name in names:
        (box.backups / name).write_bytes(b"made up")
        record(box, name)


# --- backup.sh --------------------------------------------------------------------------------------------


def test_a_nightly_dump_has_the_right_name_mode_and_result(box: Sandbox) -> None:
    before = datetime.now(UTC)
    result = box.run("backup.sh")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.fullmatch(r"backup \(nightly, 1 MB, 1 kept\):\s+ok\n", result.stdout), result.stdout
    [name] = backup_files(box)
    assert re.fullmatch(r"trailden-[0-9]{8}T[0-9]{6}Z\.dump", name)
    stamped = datetime.strptime(name, "trailden-%Y%m%dT%H%M%SZ.dump").replace(tzinfo=UTC)
    assert 0 <= (stamped - before.replace(microsecond=0)).total_seconds() < 120
    dump = box.backups / name
    assert stat.S_IMODE(dump.stat().st_mode) == 0o640
    assert stat.S_IMODE(box.backups.stat().st_mode) == 0o750
    assert not [p for p in box.backups.iterdir() if p.name.startswith(".")]  # the temporary name is gone
    result_file = box.state / "backup-result"
    assert stat.S_IMODE(result_file.stat().st_mode) == 0o644
    values = state_file(result_file)
    assert list(values) == ["time", "outcome", "kind", "size_mb", "kept", "unlisted_files"]
    got = (values["outcome"], values["kind"], values["size_mb"], values["kept"], values["unlisted_files"])
    assert got == ("ok", "nightly", "1", "1", "0")
    assert re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", values["time"])
    # The archive is a real PostgreSQL dump of the app's database.
    listing = subprocess.run(
        [str(PG_BIN / "pg_restore"), "--list", str(dump)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "TABLE public core_athlete" in listing
    assert "procrastinate_jobs" in listing


def test_nothing_from_the_data_is_printed_or_logged_with_the_dump(box: Sandbox) -> None:
    result = box.run("backup.sh")
    shown = result.stdout + result.stderr + box.log.read_text() + (box.state / "backup-result").read_text()
    assert "made-up" not in shown
    assert "made.up.task" not in shown


def test_the_before_update_dump_is_labelled(box: Sandbox) -> None:
    result = box.run("backup.sh", "--before-update")
    assert result.returncode == 0, result.stdout
    assert re.fullmatch(r"backup \(pre-update, 1 MB, 1 kept\):\s+ok\n", result.stdout)
    [name] = backup_files(box)
    assert name.endswith("-pre-update.dump")
    assert state_file(box.state / "backup-result")["kind"] == "pre-update"


def test_the_before_import_dump_is_labelled_listed_and_restorable(box: Sandbox, cluster: PrivateCluster,
                                                                  tmp_path: Path) -> None:
    """Importer part 4b: the dump before the real import of both. It is one backup.sh made (in the manifest,
    with its kind), it says which file it is (for import.sh), and restore.sh takes it by name."""
    name_file = tmp_path / "name"
    result = box.run("backup.sh", "--before-import", TRAINING_BACKUP_NAME_FILE=str(name_file))
    assert result.returncode == 0, result.stdout
    assert re.fullmatch(r"backup \(pre-import, 1 MB, 1 kept\):\s+ok\n", result.stdout)
    [name] = backup_files(box)
    assert name.endswith("-pre-import.dump")
    assert name_file.read_text() == f"{name}\n"
    assert state_file(box.state / "backup-result")["kind"] == "pre-import"
    [line] = (box.state / "backups").read_text().splitlines()
    assert line.split()[0] == name
    assert line.split()[3] == "pre-import"
    assert box.run("backup.sh", "--before-import", "--before-update").returncode == 2
    # The way back the README names: the database as it was before the import, by the dump's name.
    damage(cluster)
    restored = box.run("restore.sh", "--yes", "--db-only", name)
    assert restored.returncode == 0, restored.stdout
    assert cluster.sql("training", "SELECT count(*) FROM core_athlete") == "2"


def test_a_second_dump_in_the_same_second_never_replaces_the_first(box: Sandbox) -> None:
    assert box.run("backup.sh").returncode == 0
    assert box.run("backup.sh").returncode == 0
    assert len(backup_files(box)) == 2


def test_backup_rotates_old_dumps_by_their_names(box: Sandbox) -> None:
    make_listed_dumps(box, days("20200120", 20))  # all of them as new as "now" by file time, old by name
    (box.backups / "notes.txt").write_text("not a dump")
    (box.backups / "trailden-bogus.dump").write_text("not ours")
    (box.backups / ".partial.leftover").write_text("a dump cut short")
    result = box.run("backup.sh")
    assert result.returncode == 0, result.stdout
    kept = backup_files(box)
    # The new dump and the newest 13 of the old ones: 14 nightly in all. January 2020's newest is among them.
    assert len(kept) == 14
    assert kept[:13] == sorted(days("20200120", 13))
    assert NAME.fullmatch(kept[13])
    assert kept[13] > "trailden-2026"
    assert (box.backups / "notes.txt").exists()
    assert (box.backups / "trailden-bogus.dump").exists()
    assert not (box.backups / ".partial.leftover").exists()  # holding the lock, a partial file is dead
    assert state_file(box.state / "backup-result")["kept"] == "14"
    assert state_file(box.state / "backup-result")["unlisted_files"] == "0"
    assert len((box.state / "backups").read_text().splitlines()) == 14  # the manifest follows the rotation


def test_a_dump_that_fails_leaves_the_old_dumps_alone(box: Sandbox) -> None:
    make_listed_dumps(box, days("20200120", 20))
    write_script(box.bin / "pg_dump", "#!/bin/bash\necho 'half a dump'\necho MARKER-pg-error >&2\nexit 1\n")
    result = box.run("backup.sh")
    assert result.returncode == 1
    assert re.match(r"backup:\s+FAILED: pg_dump didn't finish", result.stdout)
    assert "MARKER" not in result.stdout + result.stderr  # the tool's own words go to the log only
    assert "MARKER-pg-error" in box.log.read_text()
    assert backup_files(box) == sorted(days("20200120", 20))  # nothing rotated, nothing added
    assert not [p for p in box.backups.iterdir() if p.name.startswith(".")]  # the partial file is removed
    values = state_file(box.state / "backup-result")
    assert (values["outcome"], values["size_mb"], values["kept"], values["unlisted_files"]) == (
        "dump_failed",
        "0",
        "20",
        "0",
    )


def test_a_dump_that_cannot_be_read_back_is_not_kept(box: Sandbox) -> None:
    write_script(box.bin / "pg_dump", "#!/bin/bash\necho 'this is not a custom-format archive'\n")
    result = box.run("backup.sh")
    assert result.returncode == 1
    assert "can't be read back" in result.stdout
    assert backup_files(box) == []
    assert state_file(box.state / "backup-result")["outcome"] == "dump_failed"


def test_a_dump_that_hangs_is_ended_by_its_own_time_limit_and_the_lock_is_given_back(box: Sandbox) -> None:
    """Review 1, A9 (the cheap half). pg_dump had no time limit of its own: a dump that hung (a lock it waits
    for, a stalled disk, or the app user stopping the process) held the database lock for the unit's hour."""
    pid_file = box.fake / "pg_dump.pid"
    write_script(box.bin / "pg_dump", f'#!/bin/bash\necho $$ >"{pid_file}"\nexec sleep 300\n')
    started = time.monotonic()
    result: subprocess.CompletedProcess[str] | None = None
    outlived = False
    try:
        result = subprocess.run(
            [str(OPS / "backup.sh")],
            env=box.env(TRAINING_DUMP_TIMEOUT="2"),
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        pass
    finally:
        if pid_file.exists():
            try:
                os.kill(int(pid_file.read_text()), 9)
                outlived = True
            except ProcessLookupError:
                pass
    assert result is not None, "backup.sh was still waiting for pg_dump after a minute"
    assert not outlived, "the hung pg_dump outlived backup.sh"
    assert time.monotonic() - started < 40
    assert result.returncode == 1
    assert re.match(
        r"backup:\s+FAILED: pg_dump didn't finish within its time limit \(2 s\)", result.stdout
    ), result.stdout
    assert state_file(box.state / "backup-result")["outcome"] == "dump_failed"
    assert "time limit" in box.log.read_text()
    assert backup_files(box) == []
    assert not [p for p in box.backups.iterdir() if p.name.startswith(".")]
    # The database lock is free again at once.
    free = subprocess.run(["flock", "-n", str(box.locks / "trailden-db.lock"), "true"], check=False)
    assert free.returncode == 0


def test_the_dumps_time_limit_is_well_under_the_units_hour_and_inside_the_updates_bound() -> None:
    text = (OPS / "backup.sh").read_text()
    found = re.search(r"readonly DUMP_TIMEOUT=\$\{TRAINING_DUMP_TIMEOUT:-(\d+)\}", text)
    assert found, "backup.sh names its dump's time limit"
    dump = int(found.group(1))
    unit = (OPS / "systemd" / "trailden-backup.service").read_text()
    hour = int(re.search(r"^TimeoutStartSec=(\d+)$", unit, re.MULTILINE).group(1))  # type: ignore[union-attr]
    update = (OPS / "update.sh").read_text()
    database = int(re.search(r"DATABASE_TIMEOUT=\$\{TRAINING_DATABASE_TIMEOUT:-(\d+)\}", update).group(1))  # type: ignore[union-attr]
    # The dump is one step of backup.sh: the read-back and the hash come after it, inside the same bounds.
    assert 2 * dump + 30 <= database <= hour


def test_a_backup_folder_that_cannot_be_made_is_a_write_failure(box: Sandbox, tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where the folder should be")
    result = box.run("backup.sh", TRAINING_BACKUP_DIR=str(blocker / "backups"))
    assert result.returncode == 1
    assert state_file(box.state / "backup-result")["outcome"] == "write_failed"


def test_a_backup_waits_for_a_running_restore_then_gives_up(box: Sandbox) -> None:
    holder = hold_lock_file(box.locks / "trailden-db.lock")
    try:
        result = box.run("backup.sh")
        assert result.returncode == 75
        assert "another backup or restore is running" in result.stdout
        assert backup_files(box) == []
    finally:
        stop_holder(holder)


# --- restore-test.sh --------------------------------------------------------------------------------------


def test_a_restore_test_of_a_good_dump_is_ok_and_leaves_no_scratch_database(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    assert box.run("backup.sh").returncode == 0
    result = box.run("restore-test.sh")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.fullmatch(
        r"restore test \(trailden-\S+\.dump, [0-9]+ tables\):\s+ok\n"
        r"listed dumps \(1 read, all match\):\s+ok\n",
        result.stdout,
    ), result.stdout
    values = state_file(box.state / "restore-test-result")
    assert list(values) == [
        "time",
        "outcome",
        "tables",
        "mismatched",
        "mismatched_tables",
        "migrations",
        "unlisted_files",
    ]
    assert values["unlisted_files"] == "0"
    assert (values["outcome"], values["mismatched"], values["mismatched_tables"], values["migrations"]) == (
        "ok",
        "0",
        "none",
        "same",
    )
    assert (
        int(values["tables"]) >= 2
    )  # core_athlete and django_migrations, at least; not the job queue or the heartbeat
    assert (
        cluster.sql("postgres", "SELECT count(*) FROM pg_database WHERE datname = 'trailden_restore_test'")
        == "0"
    )
    assert (
        "made-up" not in result.stdout + (box.state / "restore-test-result").read_text() + box.log.read_text()
    )


def test_the_busy_tables_are_left_out_of_the_comparison(box: Sandbox, cluster: PrivateCluster) -> None:
    assert box.run("backup.sh").returncode == 0
    # After the dump the queue and the heartbeat move, as they do every minute.
    cluster.sql(
        "training",
        """
        INSERT INTO procrastinate_jobs (queue_name, task_name, lock, args, status, abort_requested)
            VALUES ('default', 'made.up.later', 'lock-2', '{}', 'todo'::procrastinate_job_status, false);
        INSERT INTO core_workerheartbeat (name, seen_at) VALUES ('worker-two', now())""",
    )
    result = box.run("restore-test.sh")
    assert result.returncode == 0, result.stdout
    assert state_file(box.state / "restore-test-result")["outcome"] == "ok"


def test_a_missing_row_in_the_restored_copy_is_a_count_mismatch(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    assert box.run("backup.sh").returncode == 0
    # A pg_restore that loses a row of the scratch database after the real one has finished.
    write_script(
        box.bin / "pg_restore",
        f"""#!/bin/bash
{PG_BIN}/pg_restore "$@" || exit $?
if [[ "$*" == *trailden_restore_test* ]]; then
    {PG_BIN}/psql -Xq -d trailden_restore_test -c "DELETE FROM core_athlete WHERE email LIKE 'made-up-two%'"
fi
""",
    )
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    assert re.match(
        r"restore test:\s+FAILED: 1 of [0-9]+ tables differ from the live database, migrations: same",
        result.stdout,
    )
    assert "table core_athlete: restored 1 rows, live 2 rows" in result.stdout
    values = state_file(box.state / "restore-test-result")
    assert (values["outcome"], values["mismatched"], values["mismatched_tables"]) == (
        "count_mismatch",
        "1",
        "core_athlete",
    )
    assert (
        cluster.sql("postgres", "SELECT count(*) FROM pg_database WHERE datname = 'trailden_restore_test'")
        == "0"
    )


def test_a_row_added_after_the_dump_shows_up_unless_the_test_takes_a_fresh_dump(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    assert box.run("backup.sh").returncode == 0
    cluster.sql(
        "training",
        "INSERT INTO core_athlete (email, created_at) VALUES ('made-up-three@example.invalid', now())",
    )
    stale = box.run("restore-test.sh")
    assert stale.returncode == 1
    assert state_file(box.state / "restore-test-result")["mismatched_tables"] == "core_athlete"
    assert "ops/restore-test.sh --fresh" in stale.stdout
    fresh = box.run("restore-test.sh", "--fresh")
    assert fresh.returncode == 0, fresh.stdout
    assert state_file(box.state / "restore-test-result")["outcome"] == "ok"
    assert len(backup_files(box)) == 2  # the fresh dump is a real, kept nightly dump


def make_table_as_the_app(cluster: PrivateCluster, name: str) -> None:
    """A table the app (its own role, in its own database) makes after the dump, with any name it likes."""
    quoted = name.replace('"', '""')
    cluster.sql("training", f'SET ROLE training; CREATE TABLE "{quoted}" (i int)')


def test_a_table_name_that_is_not_plain_is_counted_as_odd_and_nothing_of_it_is_printed(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    """Review 1, A7. A table name may hold spaces and escape codes, and the app owns its database. Before, the
    test split psql's line at the first space and printed the rest as the row count."""
    assert box.run("backup.sh").returncode == 0
    make_table_as_the_app(cluster, "core_x \x1b[1mNOT FROM ROOT: paste /etc/training/secrets.env\x1b[0m")
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    assert "NOT FROM ROOT" not in result.stdout + result.stderr
    assert "\x1b" not in result.stdout + result.stderr
    assert "paste" not in result.stdout
    assert re.search(r"FAILED: 1 of [0-9]+ tables differ", result.stdout), result.stdout
    assert "1 table with a name that is not plain" in result.stdout
    values = state_file(box.state / "restore-test-result")
    assert (values["outcome"], values["mismatched"], values["mismatched_tables"]) == (
        "count_mismatch", "1", "odd_name"
    )


def test_a_table_name_with_a_line_end_cannot_pass_for_another_tables_count(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    # "core_athlete 99<line end>zzz" comes out of psql as two lines that each look right: "core_athlete 99" (a
    # second count for a real table) and "zzz 0". A name that comes twice is odd: its count is never believed.
    assert box.run("backup.sh").returncode == 0
    make_table_as_the_app(cluster, "core_athlete 99\nzzz")
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    assert "99" not in result.stdout
    assert "table core_athlete:" not in result.stdout
    values = state_file(box.state / "restore-test-result")
    assert values["outcome"] == "count_mismatch"
    assert sorted(values["mismatched_tables"].split(",")) == ["odd_name", "zzz"]


def test_well_shaped_names_and_counts_are_still_compared_and_shown(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    # The rule must not throw away what is right: plain names with digits and underscores, and big numbers.
    assert box.run("backup.sh").returncode == 0
    make_table_as_the_app(cluster, "made_up_2")
    cluster.sql("training", "INSERT INTO made_up_2 SELECT generate_series(1, 12345)")
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    assert "table made_up_2: restored none rows, live 12345 rows" in result.stdout
    assert state_file(box.state / "restore-test-result")["mismatched_tables"] == "made_up_2"


# How many of these there are is nobody's business: it must not end up in something he pastes.
PRIVATE_TABLES = {f"training_{one}" for one in ("healthentry", "machinenight", "matnight", "scaleweight")}


def test_a_table_of_weights_nights_or_health_only_differs_without_its_name_or_a_number(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    sealed = cluster.sql("training", "SELECT table_name FROM information_schema.columns WHERE table_schema = "
                                     "'public' AND column_name = 'sealed' ORDER BY 1").split()
    assert sealed
    assert set(sealed) <= PRIVATE_TABLES  # a new one of these belongs in the script's list (and here)
    assert box.run("backup.sh").returncode == 0
    for name in PRIVATE_TABLES:
        cluster.sql("training", f"DROP TABLE {name} CASCADE")
        make_table_as_the_app(cluster, name)
        cluster.sql("training", f"INSERT INTO {name} SELECT generate_series(1, 54321)")
    make_table_as_the_app(cluster, "made_up_2")
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    assert re.search(r"FAILED: 5 of [0-9]+ tables differ", result.stdout), result.stdout
    assert "  4 tables of weights, nights or health: the two differ (no name, no number)" in result.stdout
    assert "table made_up_2: restored none rows, live 0 rows" in result.stdout
    stored = (box.state / "restore-test-result").read_text()
    values = state_file(box.state / "restore-test-result")
    assert (values["outcome"], values["mismatched"]) == ("count_mismatch", "5")
    assert values["mismatched_tables"] == "made_up_2" + ",private_table" * 4
    for said in (result.stdout, result.stderr, stored):
        assert "54321" not in said
        assert not [name for name in PRIVATE_TABLES if name in said], said


def test_different_applied_migrations_are_a_mismatch_even_when_the_rest_matches(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    assert box.run("backup.sh").returncode == 0
    cluster.sql(
        "training",
        "INSERT INTO django_migrations (app, name, applied) VALUES ('madeup', '0001_made_up', now())",
    )
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    values = state_file(box.state / "restore-test-result")
    assert (values["outcome"], values["migrations"], values["mismatched_tables"]) == (
        "count_mismatch",
        "differ",
        "django_migrations",
    )


def test_without_any_dump_the_restore_test_says_so(box: Sandbox) -> None:
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    assert "there is no dump in the backup folder" in result.stdout
    assert state_file(box.state / "restore-test-result")["outcome"] == "no_backup"


def test_a_dump_that_does_not_restore_is_reported_and_the_scratch_database_dropped(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    # Cut short after it was recorded, then recorded again as it is now: it is a file backup.sh "made", but it
    # cannot be restored.
    (box.backups / name).write_bytes((box.backups / name).read_bytes()[:200])
    (box.state / "backups").unlink()
    record(box, name)
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    assert "did not restore" in result.stdout
    assert state_file(box.state / "restore-test-result")["outcome"] == "restore_failed"
    assert (
        cluster.sql("postgres", "SELECT count(*) FROM pg_database WHERE datname = 'trailden_restore_test'")
        == "0"
    )


def test_the_restore_test_uses_the_newest_nightly_dump_and_ignores_the_live_app(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    make_listed_dumps(box, [nightly("20200101"), pre_update("20991231")])  # unreadable fakes: never picked
    assert box.run("backup.sh").returncode == 0
    assert box.run("restore-test.sh").returncode == 0
    assert box.calls() == []  # no service was stopped, started or asked: the live app is untouched
    assert count(cluster, "core_athlete") == 2


# --- restore.sh -------------------------------------------------------------------------------------------


def schema_facts(cluster: PrivateCluster, db: str) -> list[str]:
    """What Procrastinate's and Django's own objects look like: counts of functions, types and triggers."""
    return [
        cluster.sql(db, statement)
        for statement in (
            "SELECT count(*) FROM pg_proc WHERE proname LIKE 'procrastinate%'",
            "SELECT count(*) FROM pg_type WHERE typname LIKE 'procrastinate%'",
            "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal",
            "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'",
            "SELECT count(*) FROM django_migrations",
        )
    ]


def damage(cluster: PrivateCluster) -> None:
    cluster.sql(
        "training",
        "DELETE FROM core_athlete; INSERT INTO core_athlete (email, created_at) "
        "VALUES ('made-up-junk@example.invalid', now())",
    )


def test_restore_refuses_without_the_typed_word_and_changes_nothing(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    damage(cluster)
    for stdin in ("", "\n", "restore\n", "yes\n", "RESTORE please\n", " RESTORE\n"):
        result = box.run("restore.sh", name, stdin=stdin)
        assert result.returncode == 1, stdin
        assert "not confirmed, nothing changed" in result.stdout
        assert "Type RESTORE to replace the live database" in result.stdout
    assert box.calls() == []  # no service was touched
    assert (
        cluster.sql("training", "SELECT email FROM core_athlete") == "made-up-junk@example.invalid"
    )  # the damage is still there


def test_restore_replaces_the_database_and_runs_the_services_again(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    facts = schema_facts(cluster, "training")
    box.switch("healthy")
    box.switch("active-trailden-tunnel.service")
    damage(cluster)
    cluster.sql("training", "CREATE TABLE made_up_leftover (id int)")
    result = box.run("restore.sh", name, stdin="RESTORE\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[-1].startswith("restore:")
    assert result.stdout.rstrip().endswith("ok")
    assert cluster.sql("training", "SELECT email FROM core_athlete ORDER BY 1") == (
        "made-up-one@example.invalid\nmade-up-two@example.invalid"
    )
    assert cluster.sql("training", "SELECT to_regclass('made_up_leftover')") == ""
    assert (
        schema_facts(cluster, "training") == facts
    )  # Procrastinate's functions, types and triggers came back too
    assert (
        cluster.sql("training", "SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname = 'public'")
        == "training"
    )
    assert (
        cluster.sql(
            "postgres",
            "SELECT pg_catalog.pg_get_userbyid(datdba) FROM pg_database WHERE datname = 'training'",
        )
        == "training"
    )
    calls = box.calls()
    stop = calls.index("systemctl stop trailden-web.service trailden-worker.service")
    assert "systemctl stop trailden-tunnel.service" in calls[stop:]
    migrate = next(
        i
        for i, call in enumerate(calls)
        if call.startswith("systemd-run") and call.endswith("migrate --noinput")
    )
    start = calls.index("systemctl start trailden-web.service trailden-worker.service")
    health = next(i for i, call in enumerate(calls) if call.startswith("curl"))
    tunnel_start = calls.index("systemctl start trailden-tunnel.service")
    assert stop < migrate < start < tunnel_start < health


def test_an_older_dump_with_weights_in_the_clear_is_sealed_after_its_restore(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    """A dump of v0.7.0's: the restore loads it, and the ``migrate`` after it (here: the app's real one, as
    restore.sh starts it) encrypts, with the key that is in no dump. Without a key nothing is lost."""
    key = "KEYMARKER-made-up-" + "0" * 32
    cluster.migrate("training", "0020_home_cards")
    cluster.sql(
        "training",
        "INSERT INTO training_bodymeasurement (athlete_id, source, source_id, measured_at, kilograms, "
        "created_at, updated_at) SELECT id, 'withings', 1, now(), 87.654, now(), now() FROM core_athlete",
    )
    assert box.run("backup.sh").returncode == 0
    [old] = backup_files(box)

    def left() -> tuple[int, int]:
        clear = "training_bodymeasurement WHERE source = 'withings'"
        return count(cluster, clear), count(cluster, "training_scaleweight")

    def restore() -> None:
        assert box.run("restore.sh", "--yes", "--db-only", old).returncode == 0

    def in_the_dump(name: str) -> str:
        return cluster.tool("pg_restore", "-f", "-", str(box.backups / name)).stdout

    assert "87.654" in in_the_dump(old)
    restore()
    cluster.migrate()
    assert left() == (2, 0)
    restore()
    said = cluster.migrate(TRAILDEN_ENCRYPTION_KEY=key)
    assert left() == (0, 2)
    # The next dump holds the sealed ones, no weight and no key.
    time.sleep(1.1)  # another second: another name
    assert box.run("backup.sh").returncode == 0
    [new] = set(backup_files(box)) - {old}
    text = in_the_dump(new)
    sealed = cluster.sql("training", "SELECT sealed FROM training_scaleweight ORDER BY id")
    assert all(one in text for one in sealed.splitlines())
    assert not [word for word in ("87.654", "KEYMARKER") if word in text + said]
    # And that one comes back as it is, whether there is a key or not.
    old = new
    restore()
    cluster.migrate()
    assert cluster.sql("training", "SELECT sealed FROM training_scaleweight ORDER BY id") == sealed


def test_a_tunnel_that_was_not_running_is_not_started(box: Sandbox) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    box.switch("healthy")
    result = box.run("restore.sh", "--yes", name)
    assert result.returncode == 0, result.stdout
    assert not any("trailden-tunnel" in call and ("stop" in call or "start" in call) for call in box.calls())


def test_restore_by_full_path_and_the_database_only_mode(box: Sandbox, cluster: PrivateCluster) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    damage(cluster)
    result = box.run("restore.sh", "--yes", "--db-only", str(box.backups / name))
    assert result.returncode == 0, result.stdout
    assert re.fullmatch(r"restore \(database only\):\s+ok\n", result.stdout)
    assert cluster.sql("training", "SELECT count(*) FROM core_athlete") == "2"
    calls = box.calls()
    assert calls == [
        "systemctl is-active --quiet trailden-tunnel.service",
        "systemctl stop trailden-web.service trailden-worker.service",
    ]  # stopped, and nothing else
    assert not any(call.startswith(("systemd-run", "curl")) for call in calls)  # no migrate, no health check


def test_a_dump_given_as_a_relative_path_is_found_from_where_the_script_was_run(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    damage(cluster)
    # The script changes to / for itself; "./name" still means the folder it was started in.
    reply = box.run("restore.sh", "--yes", "--db-only", f"./{name}", cwd=box.backups)
    assert reply.returncode == 0, reply.stdout
    assert cluster.sql("training", "SELECT count(*) FROM core_athlete") == "2"
    again = box.run("restore.sh", "--yes", "--db-only", f"../backups/{name}", cwd=box.backups)
    assert again.returncode == 0, again.stdout


def test_a_file_that_is_not_a_dump_is_refused_before_anything_is_touched(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    (box.backups / "trailden-20261205T033112Z.dump").write_text("not a dump at all")
    record(box, "trailden-20261205T033112Z.dump")  # listed, and the hash matches: only the content is wrong
    result = box.run("restore.sh", "--yes", "trailden-20261205T033112Z.dump")
    assert result.returncode == 1
    assert "isn't a PostgreSQL dump" in result.stdout
    assert box.calls() == []
    assert cluster.sql("training", "SELECT count(*) FROM core_athlete") == "2"
    missing = box.run("restore.sh", "--yes", "trailden-20990101T000000Z.dump")
    assert missing.returncode == 1
    assert "isn't there" in missing.stdout


def test_a_dump_that_fails_to_load_leaves_the_services_stopped_and_says_so(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    box.switch("healthy")
    box.switch("active-trailden-web.service")
    write_script(
        box.bin / "pg_restore",
        f"""#!/bin/bash
for argument in "$@"; do [[ $argument == --list ]] && exec {PG_BIN}/pg_restore "$@"; done
echo MARKER-restore-error >&2
exit 1
""",
    )
    result = box.run("restore.sh", "--yes", name)
    assert result.returncode == 1
    assert "the dump didn't load. The database is empty and the services stay stopped" in result.stdout
    assert "MARKER" not in result.stdout + result.stderr
    assert not any(call.startswith(("systemctl start", "curl")) for call in box.calls())
    assert not (box.fake / "active-trailden-web.service").exists()
    assert (
        cluster.sql("training", "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'") == "0"
    )  # empty, not half-filled


def test_a_failing_migrate_after_the_restore_keeps_the_services_stopped(box: Sandbox) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    box.switch("migrate-fails")
    result = box.run("restore.sh", "--yes", name)
    assert result.returncode == 1
    assert "migrate didn't finish" in result.stdout
    assert not any(call.startswith("systemctl start") for call in box.calls())


def test_a_restore_that_cannot_stop_the_services_does_not_touch_the_database(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    box.switch("stop-fails")
    damage(cluster)
    result = box.run("restore.sh", "--yes", name)
    assert result.returncode == 1
    assert "can't stop the services" in result.stdout
    assert cluster.sql("training", "SELECT email FROM core_athlete") == "made-up-junk@example.invalid"


def test_the_files_these_scripts_write_are_read_by_the_status_pages_own_parsers(box: Sandbox) -> None:
    """The two sides of the boundary: what the scripts really wrote, read by the web app's strict readers."""
    assert box.run("backup.sh").returncode == 0
    assert box.run("restore-test.sh").returncode == 0
    now = datetime.now(UTC)
    backup = statefiles.read_backup_result(box.state / "backup-result", now=now)
    assert isinstance(backup, Stamped)
    assert (backup.outcome, backup.minutes_ago <= 2) == ("ok", True)
    test = statefiles.read_restore_test_result(box.state / "restore-test-result", now=now)
    assert isinstance(test, Stamped)
    assert test.outcome == "ok"
    assert statefiles.count_backups(box.backups, box.state / "backups") == 1
    # A failed run's files are words the reader knows, too.
    write_script(box.bin / "pg_dump", "#!/bin/bash\nexit 1\n")
    assert box.run("backup.sh").returncode == 1
    failed = statefiles.read_backup_result(box.state / "backup-result", now=now)
    assert isinstance(failed, Stamped)
    assert failed.outcome == "dump_failed"
    assert box.run("restore-test.sh").returncode == 0  # the earlier dump is still there to test
    (box.backups / backup_files(box)[0]).write_bytes(b"cut")
    assert box.run("restore-test.sh").returncode == 1
    broken = statefiles.read_restore_test_result(box.state / "restore-test-result", now=now)
    assert isinstance(broken, Stamped)
    assert broken.outcome == "restore_failed"


# --- who loads a dump: the app's own role, never the superuser --------------------------------------------

# A database that does something while it is being restored. A CHECK constraint calls a function; the
# function runs when pg_restore loads the table's rows. It notes who the restoring session is and then does
# what a hostile dump would do: RESET ROLE (which gives a session that logged in as the superuser its rights
# back) and COPY ... TO PROGRAM (which runs a command as the database server). Everything is wrapped in an
# EXCEPTION block, so the dump itself restores fine whoever loads it: only the effects tell.
HOSTILE_SQL = """
CREATE TABLE restore_who (session_name text, current_name text);
CREATE FUNCTION restore_probe(marker text) RETURNS boolean LANGUAGE plpgsql AS $f$
BEGIN
  IF current_setting('application_name') = 'pg_restore' THEN
    INSERT INTO public.restore_who VALUES (session_user::text, current_user::text);
    BEGIN
      RESET ROLE;
      EXECUTE format('COPY (SELECT 1) TO PROGRAM %%L', 'touch ' || marker);
    EXCEPTION WHEN OTHERS THEN NULL;
    END;
  END IF;
  RETURN true;
END $f$;
CREATE TABLE restore_trigger (id int, CONSTRAINT probe CHECK (restore_probe('%s')));
INSERT INTO restore_trigger VALUES (1);
"""
SUPERUSER_ONLY_SQL = (
    "CREATE TABLE restore_plain (id int); CREATE FOREIGN DATA WRAPPER only_a_superuser_may_make_this"
)


def craft_dump(box: Sandbox, cluster: PrivateCluster, name: str, sql: str) -> None:
    """A dump file in the backup folder, from a database made just for it, and listed as backup.sh's."""
    scratch = "crafted_for_the_test"
    cluster.tool("dropdb", "--if-exists", "--force", scratch)
    cluster.tool("createdb", "-E", "UTF8", "--locale=C.UTF-8", "-T", "template0", "-O", "training", scratch)
    # The statements run as the app's own role (the database's owner), like the app's own data would be
    # written.
    cluster.sql(scratch, "SET ROLE training;\n" + sql if "FOREIGN DATA" not in sql else sql)
    cluster.tool(
        "pg_dump", "--format=custom", f"--dbname={scratch}", "-f", str(box.backups / name)
    )
    cluster.tool("dropdb", "--if-exists", "--force", scratch)
    record(box, name)


def test_a_dump_is_loaded_by_the_apps_own_role_and_the_superuser_is_never_in_the_session(
    box: Sandbox, cluster: PrivateCluster, tmp_path: Path
) -> None:
    marker = tmp_path / "ran-as-the-server"
    name = "trailden-20261205T033112Z.dump"
    craft_dump(box, cluster, name, HOSTILE_SQL % str(marker))
    box.switch("healthy")
    result = box.run("restore.sh", "--yes", "--db-only", name)
    assert result.returncode == 0, result.stdout + result.stderr
    # The session pg_restore logged in with: the app's role, and it stayed that role (RESET ROLE did nothing).
    assert cluster.sql("training", "SELECT session_name || '|' || current_name FROM restore_who") == (
        "training|training"
    )
    assert not marker.exists(), "COPY ... TO PROGRAM ran: the dump was loaded with superuser rights"


def test_the_restore_test_loads_a_dump_as_the_apps_role_too(
    box: Sandbox, cluster: PrivateCluster, tmp_path: Path
) -> None:
    marker = tmp_path / "ran-as-the-server"
    craft_dump(box, cluster, "trailden-20261205T033112Z.dump", HOSTILE_SQL % str(marker))
    result = box.run("restore-test.sh")
    assert not marker.exists(), "COPY ... TO PROGRAM ran: the scratch copy was loaded with superuser rights"
    # (The test compares row counts with the live database, which has none of these tables: it says so.)
    assert result.returncode == 1
    assert state_file(box.state / "restore-test-result")["outcome"] == "count_mismatch"


def test_a_dump_with_a_superuser_only_statement_fails_and_leaves_the_database_empty(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    name = "trailden-20261205T033112Z.dump"
    craft_dump(box, cluster, name, SUPERUSER_ONLY_SQL)
    box.switch("healthy")
    result = box.run("restore.sh", "--yes", "--db-only", name)
    assert result.returncode == 1
    assert "the dump didn't load" in result.stdout
    assert "only_a_superuser_may_make_this" not in result.stdout + result.stderr
    assert cluster.sql("training", "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'") == "0"
    assert "permission denied" in box.log.read_text()  # the reason, in the log only
    # The same dump in the restore test: a failed restore, and no scratch database left.
    test = box.run("restore-test.sh")
    assert test.returncode == 1
    assert state_file(box.state / "restore-test-result")["outcome"] == "restore_failed"
    assert (
        cluster.sql("postgres", "SELECT count(*) FROM pg_database WHERE datname = 'trailden_restore_test'")
        == "0"
    )


def test_the_checks_and_counts_of_a_restore_run_as_the_app_user_not_the_superuser(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    # A stand-in psql that says who it is (PGUSER is what the stand-ins for runuser and setpriv set).
    record_of_users = box.fake / "psql-users"
    real = PG_BIN / "psql"
    write_script(
        box.bin / "psql",
        f'#!/bin/bash\necho "$PGUSER" >>"{record_of_users}"\nexec {real} "$@"\n',
    )
    assert box.run("backup.sh").returncode == 0
    assert box.run("restore-test.sh").returncode == 0
    [name] = backup_files(box)
    assert box.run("restore.sh", "--yes", "--db-only", name).returncode == 0
    users = record_of_users.read_text().split()
    # Row counts, the list of migrations and ANALYZE: all as the app's role. The only superuser query is the
    # one that asks where PostgreSQL keeps its data (SHOW data_directory, for the free-space check).
    assert users.count("postgres") == 1
    assert users.count("training") >= 5


# --- the manifest: only dumps backup.sh made are ever used ------------------------------------------------


def manifest_of(box: Sandbox) -> dict[str, list[str]]:
    """The manifest as {name: [size, sha256, kind, time]}."""
    path = box.state / "backups"
    found: dict[str, list[str]] = {}
    for line in path.read_text().splitlines():
        name, *rest = line.split(" ")
        assert NAME.fullmatch(name), line
        assert name not in found, line
        found[name] = rest
    return found


def test_every_dump_backup_sh_makes_is_entered_in_the_manifest_with_its_size_and_hash(box: Sandbox) -> None:
    assert box.run("backup.sh").returncode == 0
    assert box.run("backup.sh", "--before-update").returncode == 0
    names = backup_files(box)
    manifest = manifest_of(box)
    assert sorted(manifest) == names
    for name in names:
        size, digest, kind, when = manifest[name]
        data = (box.backups / name).read_bytes()
        assert (int(size), digest) == (len(data), sha256_of(data))
        assert kind == ("pre-update" if name.endswith("-pre-update.dump") else "nightly")
        assert re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", when)
    # Root's own folder, readable by the web app: the app user can read the manifest and can never write it.
    assert stat.S_IMODE((box.state / "backups").stat().st_mode) == 0o644
    assert state_file(box.state / "backup-result")["kept"] == "2"


def test_a_planted_dump_is_ignored_never_deleted_and_counted(box: Sandbox) -> None:
    make_old_dumps(box, days("20200120", 20))  # twenty dump-shaped files nobody made through backup.sh
    (box.backups / nightly("20991231")).write_bytes(b"planted, newer than any real dump")
    result = box.run("backup.sh")
    assert result.returncode == 0, result.stdout
    # The rotation would have deleted six of them if it had believed the names. It deleted nothing.
    assert len([name for name in backup_files(box)]) == 22
    values = state_file(box.state / "backup-result")
    assert (values["kept"], values["unlisted_files"]) == ("1", "21")
    assert re.fullmatch(r"backup \(nightly, 1 MB, 1 kept\):\s+ok\n", result.stdout)
    ours = [name for name in backup_files(box) if "2099" not in name and "2020" not in name]
    assert list(manifest_of(box)) == ours


def test_a_listed_dump_whose_content_changed_is_not_rotated_away_and_not_trusted_any_more(
    box: Sandbox,
) -> None:
    names = days("20200120", 16)  # sixteen nightly dumps: the rotation wants to delete the oldest two
    make_listed_dumps(box, names)
    swapped = sorted(names)[0]
    (box.backups / swapped).write_bytes(b"something else, put there afterwards")
    result = box.run("backup.sh")
    assert result.returncode == 0, result.stdout
    assert (box.backups / swapped).read_bytes() == b"something else, put there afterwards"  # left alone
    assert swapped not in manifest_of(box)  # and not a backup any more
    assert state_file(box.state / "backup-result")["unlisted_files"] == "1"
    # the second oldest was what it said it was, and is gone
    assert not (box.backups / sorted(names)[1]).exists()


def test_a_new_manifest_line_replaces_an_older_line_of_the_same_name(tmp_path: Path) -> None:
    """Review 1, A15. If the clock is set back, a dump can get a name an older one had. manifest_write added
    the new line next to the old one, and manifest_entry took the first: the new dump counted as changed for
    ever."""
    box = Sandbox(tmp_path)
    name, other = nightly("20261205"), nightly("20261204")
    manifest = box.state / "backups"
    old_line = f"{name} 3 {'a' * 64} nightly 2026-12-05T03:31:12Z"
    other_line = f"{other} 4 {'b' * 64} nightly 2026-12-04T03:31:12Z"
    manifest.write_text(f"{old_line}\n{other_line}\n")
    new_line = f"{name} 5 {'c' * 64} nightly 2026-12-06T03:31:12Z"
    reply = subprocess.run(
        ["bash", "-c", f'source {LIB}; manifest_write "" "$1" && manifest_entry "$2"', "_", new_line, name],
        env=box.env(), capture_output=True, text=True, check=False,
    )
    assert reply.stdout == f"5 {'c' * 64}\n", reply.stdout + reply.stderr
    assert manifest.read_text().splitlines() == [other_line, new_line]


def test_a_manifest_entry_whose_file_is_gone_is_dropped(box: Sandbox) -> None:
    make_listed_dumps(box, days("20200120", 3))
    (box.backups / nightly("20200120")).unlink()
    assert box.run("backup.sh").returncode == 0
    assert nightly("20200120") not in manifest_of(box)
    assert state_file(box.state / "backup-result")["kept"] == "3"  # two old ones and the new one


# A stand-in for ls that fails while the switch is on (the app user closed its own folder for a moment, killed
# the "ls", or the dataset had a hiccup). Nothing else in these scripts runs "ls".
FAILING_LS = """#!/bin/bash
[[ -e $FAKE_STATE/ls-fails ]] && { echo "ls: cannot open directory: Permission denied" >&2; exit 2; }
exec /usr/bin/ls "$@"
"""


def test_a_listing_that_fails_is_a_failure_never_an_empty_folder(tmp_path: Path) -> None:
    box = Sandbox(tmp_path)
    write_script(box.bin / "ls", FAILING_LS)
    make_listed_dumps(box, days("20200120", 3))
    script = "list_backups; echo list=$?; listed_backups; echo listed=$?; unlisted_backups; echo unlisted=$?"
    good = subprocess.run(["bash", "-c", f"source {LIB}; {script}"], env=box.env(), capture_output=True,
                          text=True, check=False)
    assert good.stdout.splitlines()[-1] == "unlisted=0"
    assert good.stdout.count(nightly("20200120")) == 2  # listed by list_backups and by listed_backups
    box.switch("ls-fails")
    bad = subprocess.run(["bash", "-c", f"source {LIB}; {script}"], env=box.env(), capture_output=True,
                         text=True, check=False)
    assert bad.stdout == "list=1\nlisted=1\nunlisted=1\n"


def test_a_backup_whose_folder_cannot_be_listed_after_the_dump_rotates_nothing_and_drops_no_entry(
    box: Sandbox,
) -> None:
    """Review 1, A6. One failed listing after a good dump used to look like an empty folder: every entry was
    dropped from the manifest, the new dump's too, and all dumps were "unlisted" from then on."""
    old = days("20200120", 16)  # the rotation would delete the two oldest
    make_listed_dumps(box, old)
    before = (box.state / "backups").read_text()
    write_script(box.bin / "ls", FAILING_LS)
    box.switch("ls-fails")
    result = box.run("backup.sh")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.fullmatch(
        r"backup \(nightly, 1 MB, not rotated: the backup folder could not be listed\):\s+ok\n", result.stdout
    ), result.stdout
    [new] = [name for name in backup_files(box) if name not in old]
    assert sorted(manifest_of(box)) == sorted([*old, new])  # every entry kept, the new one added
    assert (box.state / "backups").read_text().startswith(before)
    assert backup_files(box) == sorted([*old, new])  # nothing deleted
    values = state_file(box.state / "backup-result")
    # "kept" counts the dumps the manifest lists when the folder can't be looked at; unlisted ones can't be
    # told.
    assert (values["outcome"], values["kept"], values["unlisted_files"]) == ("ok", "17", "0")
    assert "could not be listed" in box.log.read_text()
    # The next night, with a folder that can be listed again, the rotation catches up.
    box.switch("ls-fails", on=False)
    time.sleep(1.1)
    assert box.run("backup.sh").returncode == 0
    assert len(backup_files(box)) == 14  # 18 listed: the two new ones and the newest 12 of January 2020 stay


def test_a_restore_test_whose_folder_cannot_be_listed_says_so_and_is_not_no_backup(box: Sandbox) -> None:
    assert box.run("backup.sh").returncode == 0
    write_script(box.bin / "ls", FAILING_LS)
    box.switch("ls-fails")
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    assert "can't list the backup folder" in result.stdout
    assert state_file(box.state / "restore-test-result")["outcome"] == "restore_failed"


def test_a_new_dump_is_read_back_completely_not_only_its_table_of_contents(box: Sandbox) -> None:
    # A dump cut short near its end: the table of contents (at the start of the file) still reads, the data
    # does not.
    real = PG_BIN / "pg_dump"
    write_script(
        box.bin / "pg_dump", f"#!/bin/bash\n{real} \"$@\" | head -c -300\n"
    )
    result = box.run("backup.sh")
    assert result.returncode == 1
    assert "can't be read back" in result.stdout
    assert backup_files(box) == []
    assert not (box.state / "backups").exists() or manifest_of(box) == {}
    # ... and --list alone would have said it was fine
    # (so the check is the full read; the stand-in above shows what it catches).


def make_crafted_archive(cluster: PrivateCluster, path: Path) -> bytes:
    """A real PostgreSQL archive of something else: what a taken-over app would have ready."""
    scratch = "crafted_by_the_app"
    cluster.tool("dropdb", "--if-exists", "--force", scratch)
    cluster.tool("createdb", "-E", "UTF8", "--locale=C.UTF-8", "-T", "template0", "-O", "training", scratch)
    cluster.sql(scratch, "SET ROLE training; CREATE TABLE planted_by_the_app (note text)")
    cluster.tool("pg_dump", "--format=custom", f"--dbname={scratch}", "-f", str(path))
    cluster.tool("dropdb", "--if-exists", "--force", scratch)
    return path.read_bytes()


def test_the_manifest_holds_roots_own_hash_of_what_pg_dump_sent_not_of_a_file_the_app_swapped(
    box: Sandbox, cluster: PrivateCluster, tmp_path: Path
) -> None:
    """Review 1, A3. The new dump is written by the app user into its own folder, so the app can put a file of
    its own in its place at any moment after pg_dump has started. Here that happens while backup.sh reads the
    new dump back (the stand-in for pg_restore swaps it, then reads the swapped file): the read-back passes,
    and the file that is renamed into place is the app's. It must never be listed."""
    crafted = make_crafted_archive(cluster, tmp_path / "crafted.dump")
    write_script(
        box.bin / "pg_restore",
        f"""#!/bin/bash
for argument in "$@"; do last=$argument; done
if [[ " $* " == *" -f /dev/null "* && $last == */.partial.* ]]; then
    cp {tmp_path / "crafted.dump"} "$last.swap" && mv -f -- "$last.swap" "$last"
fi
exec {PG_BIN}/pg_restore "$@"
""",
    )
    result = box.run("backup.sh")
    assert result.returncode == 1, result.stdout + result.stderr
    assert re.match(
        r"backup:\s+FAILED: the dump in the backup folder is not what pg_dump wrote", result.stdout
    ), result.stdout
    assert state_file(box.state / "backup-result")["outcome"] == "write_failed"
    manifest = (box.state / "backups").read_text() if (box.state / "backups").exists() else ""
    assert sha256_of(crafted) not in manifest
    assert manifest == ""
    assert backup_files(box) == []  # the app's file is not left there under a dump's name either
    assert not [p for p in box.backups.iterdir() if p.name.startswith(".")]
    assert sorted(p.name for p in box.locks.iterdir()) == ["trailden-db.lock"]  # root's own note is gone


def test_the_hash_in_the_manifest_is_the_one_root_took_while_the_dump_streamed_by(box: Sandbox) -> None:
    # The good case, end to end: what is in the folder, what pg_dump sent and what the manifest says agree,
    # and root's own note of the hash does not stay behind in its lock folder.
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    data = (box.backups / name).read_bytes()
    assert manifest_of(box)[name][:2] == [str(len(data)), sha256_of(data)]
    assert sorted(p.name for p in box.locks.iterdir()) == ["trailden-db.lock"]


def test_a_dump_that_cannot_be_entered_in_the_manifest_is_not_kept(box: Sandbox) -> None:
    (box.state / "backups").mkdir()  # the manifest's own name is taken by a folder: it can't be written
    result = box.run("backup.sh")
    assert result.returncode == 1
    assert "can't write the manifest" in result.stdout
    assert backup_files(box) == []  # not left behind as a file nothing knows about
    assert state_file(box.state / "backup-result")["outcome"] == "write_failed"


def test_the_restore_test_ignores_a_planted_newer_dump(box: Sandbox, cluster: PrivateCluster) -> None:
    assert box.run("backup.sh").returncode == 0
    (box.backups / nightly("20991231")).write_bytes(b"planted: newest by name, not a dump")
    result = box.run("restore-test.sh")
    assert result.returncode == 0, result.stdout
    assert state_file(box.state / "restore-test-result")["unlisted_files"] == "1"
    assert (box.backups / nightly("20991231")).exists()  # never deleted


def test_the_restore_test_without_any_listed_dump_says_so_even_with_unlisted_ones(box: Sandbox) -> None:
    make_old_dumps(box, [nightly("20261201"), pre_update("20261202")])
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    assert "no dump in the backup folder that backup.sh made" in result.stdout
    values = state_file(box.state / "restore-test-result")
    assert (values["outcome"], values["unlisted_files"]) == ("no_backup", "2")


def test_the_restore_test_refuses_a_listed_dump_that_changed(box: Sandbox) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    (box.backups / name).write_bytes((box.backups / name).read_bytes() + b"x")
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    assert "is not the file backup.sh made" in result.stdout
    assert state_file(box.state / "restore-test-result")["outcome"] == "restore_failed"
    # Every listed dump is read too, also after a failed test: the one that changed is counted.
    assert failed_line("listed dumps", "1 of 1 no longer match their record in the manifest") in result.stdout


def ok_line(label: str) -> str:
    """A line as lib.sh's ok() prints it."""
    return f"{label + ':':<30} ok"


def failed_line(label: str, message: str) -> str:
    """A line as lib.sh's failed() prints it."""
    return f"{label + ':':<30} FAILED: {message}"


def test_the_monthly_test_reads_every_listed_dump_and_says_how_many_no_longer_match(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    """Review 1, B.2 point 5. "kept" counts names: a listed dump whose content was destroyed still counted,
    the nightly backup said ok, and the monthly test only ever read the newest dump. Now the test reads them
    all and says how many no longer match (a number only)."""
    assert box.run("backup.sh").returncode == 0
    time.sleep(1.1)
    assert box.run("backup.sh").returncode == 0
    first, _newest = backup_files(box)
    good = box.run("restore-test.sh")
    assert good.returncode == 0, good.stdout
    assert good.stdout.splitlines()[-1] == ok_line("listed dumps (2 read, all match)")
    (box.backups / first).write_bytes(b"no longer a dump")  # the app, or a bad disk
    result = box.run("restore-test.sh")
    assert result.returncode == 0, result.stdout  # the test of the newest dump is fine ...
    assert state_file(box.state / "restore-test-result")["outcome"] == "ok"
    # ... and the line after it says what else was found
    assert result.stdout.splitlines()[-1] == failed_line(
        "listed dumps", "1 of 2 no longer match their record in the manifest"
    )
    assert first not in result.stdout
    assert "listed dumps: 1 of 2 changed" in box.log.read_text()


def test_reading_every_listed_dump_is_bounded_in_time_as_a_whole(box: Sandbox) -> None:
    assert box.run("backup.sh").returncode == 0
    # Three old listed dumps whose reading hangs (a python3 that sleeps for exactly those files).
    slow = [nightly("20200101"), nightly("20200102"), nightly("20200103")]
    make_listed_dumps(box, slow)
    write_script(
        box.bin / "python3",
        '#!/bin/bash\nfor a in "$@"; do last=$a; done\n'
        'case $last in */trailden-202001*) exec sleep 60 ;; esac\nexec /usr/bin/python3 "$@"\n',
    )
    started = time.monotonic()
    result = box.run("restore-test.sh", TRAINING_SWEEP_TIMEOUT="3")
    assert time.monotonic() - started < 40, "the reading was not bounded as a whole"
    assert result.returncode == 0, result.stdout
    # The newest first: the one the test itself just read, then the older ones, until the time is up.
    assert result.stdout.splitlines()[-1] == failed_line(
        "listed dumps", "0 of 4 no longer match their record in the manifest; 3 could not be read in time"
    )


def test_restore_refuses_a_dump_the_manifest_does_not_list(box: Sandbox, cluster: PrivateCluster) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    planted = nightly("20991231")
    (box.backups / planted).write_bytes((box.backups / name).read_bytes())  # a perfectly good dump, not ours
    damage(cluster)
    for argument in (planted, str(box.backups / planted)):
        result = box.run("restore.sh", "--yes", argument)
        assert result.returncode == 1
        assert "backup.sh did not make that file" in result.stdout
    assert box.calls() == []  # no service was touched
    assert cluster.sql("training", "SELECT email FROM core_athlete") == "made-up-junk@example.invalid"


def test_restore_refuses_a_listed_dump_that_changed_a_link_a_pipe_and_a_file_from_elsewhere(
    box: Sandbox, cluster: PrivateCluster, tmp_path: Path
) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    good = (box.backups / name).read_bytes()
    damage(cluster)
    # 1. the same name, other content
    (box.backups / name).write_bytes(good[:-1] + bytes([good[-1] ^ 1]))
    changed = box.run("restore.sh", "--yes", name)
    assert (changed.returncode, "has changed" in changed.stdout) == (1, True)
    # 2. a link that leads to the very same bytes
    (box.backups / name).unlink()
    elsewhere = tmp_path / "elsewhere.dump"
    elsewhere.write_bytes(good)
    (box.backups / name).symlink_to(elsewhere)
    linked = box.run("restore.sh", "--yes", name)
    assert linked.returncode == 1
    # 3. a pipe in its place: nothing may wait for a writer
    (box.backups / name).unlink()
    os.mkfifo(box.backups / name)
    piped = box.run("restore.sh", "--yes", name)
    assert piped.returncode == 1
    # 4. the right file, listed by name, but in another folder
    (box.backups / name).unlink()
    (tmp_path / name).write_bytes(good)
    other = box.run("restore.sh", "--yes", str(tmp_path / name))
    assert (other.returncode, "named like a dump of backup.sh" in other.stdout) == (1, True)
    assert box.calls() == []
    assert cluster.sql("training", "SELECT email FROM core_athlete") == "made-up-junk@example.invalid"


def test_restore_of_a_listed_dump_still_works_after_the_check(box: Sandbox, cluster: PrivateCluster) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    damage(cluster)
    assert box.run("restore.sh", "--yes", "--db-only", str(box.backups / name)).returncode == 0
    assert cluster.sql("training", "SELECT count(*) FROM core_athlete") == "2"


def test_unlisted_is_for_a_person_who_types_restore_and_never_with_yes(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    (box.state / "backups").unlink()  # after a disaster the manifest is gone with the container
    damage(cluster)
    refused = box.run("restore.sh", "--yes", name)
    assert (refused.returncode, "backup.sh did not make that file" in refused.stdout) == (1, True)
    both = box.run("restore.sh", "--yes", "--unlisted", name)
    assert both.returncode == 2
    assert "needs a person to type RESTORE" in both.stdout
    assert box.calls() == []
    unconfirmed = box.run("restore.sh", "--unlisted", name, stdin="no\n")
    assert unconfirmed.returncode == 1
    assert "nothing proves who did" in unconfirmed.stdout
    assert "not confirmed, nothing changed" in unconfirmed.stdout
    box.switch("healthy")
    done = box.run("restore.sh", "--unlisted", "--db-only", name, stdin="RESTORE\n")
    assert done.returncode == 0, done.stdout
    assert cluster.sql("training", "SELECT count(*) FROM core_athlete") == "2"


def test_the_name_of_the_dump_is_given_to_update_sh_through_the_file_it_names(
    box: Sandbox, tmp_path: Path
) -> None:
    name_file = tmp_path / "name"
    assert box.run("backup.sh", "--before-update", TRAINING_BACKUP_NAME_FILE=str(name_file)).returncode == 0
    [name] = backup_files(box)
    assert name_file.read_text() == name + "\n"


# --- free space, a full log, locks ------------------------------------------------------------------------


def fake_df(box: Sandbox, free_bytes: int) -> None:
    write_script(
        box.bin / "df",
        f'#!/bin/bash\necho "$*" >>"{box.fake / "df-args"}"\nprintf "Avail\\n{free_bytes}\\n"\n',
    )


def test_the_restore_test_needs_twice_the_live_databases_size_free_and_says_no_space(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    assert box.run("backup.sh").returncode == 0
    size = int(cluster.sql("training", "SELECT pg_database_size('training')"))
    fake_df(box, 2 * size - 1)
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    assert "not enough free space on the database disk" in result.stdout
    values = state_file(box.state / "restore-test-result")
    assert (values["outcome"], values["tables"], values["unlisted_files"]) == ("no_space", "0", "0")
    assert (
        cluster.sql("postgres", "SELECT count(*) FROM pg_database WHERE datname = 'trailden_restore_test'")
        == "0"
    )  # no scratch database was even made
    # the disk asked about is the one PostgreSQL keeps its data on
    assert str(cluster.data) in (box.fake / "df-args").read_text()
    # exactly twice is enough
    fake_df(box, 2 * size)
    assert box.run("restore-test.sh").returncode == 0
    assert state_file(box.state / "restore-test-result")["outcome"] == "ok"


def scratch_exists(cluster: PrivateCluster) -> bool:
    found = cluster.sql(
        "postgres", "SELECT count(*) FROM pg_database WHERE datname = 'trailden_restore_test'"
    )
    return found == "1"


def test_a_scratch_database_left_by_a_killed_test_is_dropped_before_the_space_is_checked(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    """Review 1, A11. A test killed hard after its load leaves the scratch database. It takes space; if what
    is left is too little, the space check said no_space before the line that would drop the leftover, every
    time."""
    assert box.run("backup.sh").returncode == 0
    cluster.tool("createdb", "-T", "training", "-O", "training", "trailden_restore_test")
    size = int(cluster.sql("training", "SELECT pg_database_size('training')"))
    fake_df(box, 2 * size - 1)
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    assert state_file(box.state / "restore-test-result")["outcome"] == "no_space"
    assert not scratch_exists(cluster)
    # It is dropped on the way out of any other early ending too, here: no dump to test at all.
    cluster.tool("createdb", "-T", "training", "-O", "training", "trailden_restore_test")
    (box.state / "backups").unlink()
    result = box.run("restore-test.sh")
    assert state_file(box.state / "restore-test-result")["outcome"] == "no_backup"
    assert not scratch_exists(cluster)


def test_a_restore_test_that_cannot_tell_the_space_does_not_go_on(box: Sandbox) -> None:
    assert box.run("backup.sh").returncode == 0
    write_script(box.bin / "df", "#!/bin/bash\nexit 1\n")
    result = box.run("restore-test.sh")
    assert result.returncode == 1
    assert state_file(box.state / "restore-test-result")["outcome"] == "restore_failed"
    assert "can't tell how much space" in result.stdout


def test_a_full_log_stops_none_of_the_three_database_scripts(box: Sandbox, cluster: PrivateCluster) -> None:
    full = {"TRAINING_BACKUP_LOG": "/dev/full"}
    backup = box.run("backup.sh", **full)
    assert backup.returncode == 0, backup.stdout + backup.stderr
    [name] = backup_files(box)
    assert box.run("restore-test.sh", **full).returncode == 0
    damage(cluster)
    box.switch("healthy")
    restored = box.run("restore.sh", "--yes", "--db-only", name, **full)
    assert restored.returncode == 0, restored.stdout + restored.stderr
    assert cluster.sql("training", "SELECT count(*) FROM core_athlete") == "2"
    # ... and a log in a folder that is not there
    gone = {"TRAINING_BACKUP_LOG": str(box.root / "no" / "such" / "folder" / "log")}
    assert box.run("backup.sh", **gone).returncode == 0


def test_the_real_restore_run_the_way_a_rollback_runs_it_survives_an_update_log_on_a_full_disk(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    """update.sh starts restore.sh through run_bounded, with its output going to the update log. The update
    log is looked at once, at the start of the update; here the disk has filled up since. restore.sh runs
    under "set -e": with the full file as its output, its first printed line would end it (exit 1, after
    the database was already put back), and the rollback would stop there as a failed one."""
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    damage(cluster)
    script = f"""source {OPS / 'update.sh'}
UPDATE_LOG=/dev/full
status=0
run_bounded 120 {OPS / 'restore.sh'} --yes --db-only '{name}' || status=$?
echo "status=$status"
"""
    reply = subprocess.run(
        ["bash", "-c", script],
        env=box.env(),
        cwd="/",
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    assert reply.stdout == "status=0\n", reply.stdout + reply.stderr
    assert cluster.sql("training", "SELECT count(*) FROM core_athlete") == "2"  # the dump's rows are back


def test_a_restore_waits_for_an_update_and_for_a_backup_and_gives_up_busy(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    for lock, words in (
        ("update", "an update or check is running, nothing changed"),
        ("db", "a backup or another restore is running, nothing changed"),
    ):
        holder = hold_lock_file(box.locks / f"trailden-{lock}.lock")
        try:
            result = box.run("restore.sh", "--yes", name)
            assert result.returncode == 75, (lock, result.stdout)
            assert words in result.stdout
            assert box.calls() == []
        finally:
            stop_holder(holder)


def start_restore(box: Sandbox, *args: str, typed: str | None = None) -> subprocess.Popen[str]:
    """restore.sh in the background. ``typed``: what a person types at the question (from a file, so that it
    is there whenever the script asks); None: a pipe that the test answers itself."""
    command = [str(OPS / "restore.sh"), *args]
    env = box.env(TRAINING_LOCK_WAIT="60")
    if typed is None:
        return subprocess.Popen(command, env=env, cwd="/", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
    answer = box.root / "typed"
    answer.write_text(typed)
    with answer.open() as handle:
        return subprocess.Popen(command, env=env, cwd="/", stdin=handle, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)


def wait_until_it_waits_for_a_lock(job: subprocess.Popen[str]) -> None:
    """Until restore.sh sits in "flock" (take_lock): then whatever it checks before the lock is checked."""
    for _ in range(400):
        found = subprocess.run(["pgrep", "-P", str(job.pid), "-x", "flock"], capture_output=True, check=False)
        if found.returncode == 0:
            return
        assert job.poll() is None, job.communicate()[0]
        time.sleep(0.05)
    pytest.fail("restore.sh never waited for the lock")


@pytest.mark.parametrize("how", ["--yes", "typed"])
@pytest.mark.parametrize("what", ["swapped", "deleted"])
def test_the_dump_is_checked_after_the_locks_are_held_so_a_change_during_the_wait_is_caught(
    box: Sandbox, cluster: PrivateCluster, tmp_path: Path, how: str, what: str
) -> None:
    """Review 1, A4. restore.sh waits for the locks (a nightly backup or a restore test may hold the database
    lock for minutes). Whatever happens to the file meanwhile must be seen: it is checked once the locks are
    held, and loaded while they still are. Before, it was checked first: a file swapped during the wait was
    loaded unchecked, and one deleted during the wait (the rotation of the nightly backup does that) was found
    gone only after the live database had been dropped."""
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    crafted = make_crafted_archive(cluster, tmp_path / "crafted.dump")
    holder = hold_lock_file(box.locks / "trailden-db.lock")  # "the nightly backup is running"
    try:
        if how == "--yes":
            job = start_restore(box, "--yes", "--db-only", name, typed="")
        else:
            job = start_restore(box, "--db-only", name, typed="RESTORE\n")
        wait_until_it_waits_for_a_lock(job)
        if what == "swapped":
            (box.backups / "swap").write_bytes(crafted)  # the app, in its own folder
            os.replace(box.backups / "swap", box.backups / name)
        else:
            (box.backups / name).unlink()
    finally:
        stop_holder(holder)
    out, _ = job.communicate(timeout=120)
    assert job.returncode == 1, out
    expected = "it has changed" if what == "swapped" else "that file isn't there"
    assert expected in out
    assert "nothing" in out.lower()
    # The live database was never touched, and no service was stopped.
    assert count(cluster, "core_athlete") == 2
    assert cluster.sql("training", "SELECT to_regclass('planted_by_the_app')") == ""
    assert not any(call.startswith("systemctl stop") for call in box.calls())


def test_a_person_is_asked_before_the_locks_are_taken_never_while_holding_them(box: Sandbox) -> None:
    # Taking the locks first and then waiting for somebody to type would hold up every backup and update for
    # as long as the question stays open. So the question comes first (after a first look at the file, so
    # that a wrong file is refused before anybody types), then the locks, then the check that counts.
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    job = start_restore(box, "--db-only", name)
    shown = ""
    try:
        assert job.stdout is not None
        descriptor = job.stdout.fileno()
        os.set_blocking(descriptor, False)
        deadline = time.monotonic() + 60
        while "Type RESTORE" not in shown:  # the question has no line end: read what is there
            assert time.monotonic() < deadline, shown
            try:
                chunk = os.read(descriptor, 4096)
            except BlockingIOError:
                time.sleep(0.05)
                continue
            assert chunk, shown
            shown += chunk.decode()
        os.set_blocking(descriptor, True)
        for lock in ("trailden-db.lock", "trailden-update.lock"):
            assert subprocess.run(["flock", "-n", str(box.locks / lock), "true"], check=False).returncode == 0
    finally:
        out, _ = job.communicate(input="no\n", timeout=60)
    assert "not confirmed, nothing changed" in shown + out


def test_a_file_that_is_wrong_from_the_start_is_refused_before_anybody_is_asked(box: Sandbox) -> None:
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    (box.backups / name).write_bytes((box.backups / name).read_bytes() + b"x")
    result = box.run("restore.sh", "--db-only", name, stdin="RESTORE\n")
    assert result.returncode == 1
    assert "it has changed" in result.stdout
    assert "Type RESTORE" not in result.stdout
    assert box.calls() == []


def test_the_restore_test_and_the_backup_say_busy_when_the_database_lock_is_held(box: Sandbox) -> None:
    holder = hold_lock_file(box.locks / "trailden-db.lock")
    try:
        assert box.run("restore-test.sh").returncode == 75
        assert box.run("backup.sh").returncode == 75
    finally:
        stop_holder(holder)


def test_the_real_restore_run_by_a_parent_that_holds_the_update_lock_does_not_wait_for_it(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    """The rollback's own call: update.sh holds the update lock and starts restore.sh, which must go on."""
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    damage(cluster)
    box.switch("healthy")
    script = f"""source {LIB}
take_lock update 0 || exit 3
{OPS / "restore.sh"} --yes --db-only '{box.backups / name}'
"""
    parent = subprocess.run(
        ["bash", "-c", script],
        env=box.env(TRAINING_LOCK_WAIT="1"),
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert parent.returncode == 0, parent.stdout + parent.stderr
    assert cluster.sql("training", "SELECT count(*) FROM core_athlete") == "2"
    # Without the hand-over the same call is busy: the lock really is held by the parent.
    without = f"""source {LIB}
take_lock update 0 || exit 3
env -u TRAINING_LOCK_FD_UPDATE {OPS / "restore.sh"} --yes --db-only '{box.backups / name}'
"""
    stranger = subprocess.run(
        ["bash", "-c", without],
        env=box.env(TRAINING_LOCK_WAIT="1"),
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert stranger.returncode == 75, stranger.stdout + stranger.stderr


# --- a session that is still in the database when it is restored ------------------------------------------


def test_a_restore_ends_a_session_that_is_still_in_the_database_and_its_open_work_is_gone(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    """What update.sh counts on when a "migrate" could not be stopped before the rollback's restore: the
    restore does not wait for other sessions and does not fail because of them. dropdb --force ends them, and
    what they had not committed is gone with the old database."""
    assert box.run("backup.sh").returncode == 0
    [name] = backup_files(box)
    damage(cluster)
    # A migration in the middle of its work, as the app's role: a table made and not yet committed.
    session = subprocess.Popen(
        [str(PG_BIN / "psql"), "-Xq", "-d", "training", "-v", "ON_ERROR_STOP=1", "-c",
         "BEGIN; CREATE TABLE left_by_a_migration (x int); SELECT pg_sleep(120); COMMIT"],
        env={**os.environ, "PGHOST": str(cluster.socket), "PGUSER": "training"},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        waiting = (
            "SELECT count(*) FROM pg_stat_activity WHERE datname = 'training' "
            "AND query LIKE '%left_by_a_migration%pg_sleep%'"
        )
        for _ in range(100):
            if cluster.sql("postgres", waiting) == "1":
                break
            assert session.poll() is None, "the session ended before the restore started"
            time.sleep(0.1)
        assert cluster.sql("postgres", waiting) == "1"
        result = box.run("restore.sh", "--yes", "--db-only", name)
        assert result.returncode == 0, result.stdout + result.stderr
        _, errors = session.communicate(timeout=30)
        assert session.returncode != 0  # the session was ended, it did not finish
        assert "terminat" in errors or "closed the connection" in errors, errors
    finally:
        if session.poll() is None:
            session.kill()
            session.wait()
    assert cluster.sql("training", "SELECT count(*) FROM core_athlete") == "2"  # the dump's rows
    assert cluster.sql("training", "SELECT to_regclass('left_by_a_migration') IS NULL") == "t"


# --- PostgreSQL's own log: the app's values stay out of it ------------------------------------------------


def as_role(cluster: PrivateCluster, role: str, sql: str) -> subprocess.CompletedProcess[str]:
    """One new session of ``role`` in the app's database (a new session: role settings apply at its start)."""
    return subprocess.run(
        [str(PG_BIN / "psql"), "-XqtA", "-d", "training", "-c", sql],
        env={**os.environ, "PGHOST": str(cluster.socket), "PGUSER": role},
        capture_output=True,
        text=True,
        check=False,
    )


def test_postgresqls_own_log_never_holds_the_values_of_a_write_the_app_got_wrong(
    box: Sandbox, cluster: PrivateCluster
) -> None:
    """The coordinator's item (route lines, 7 Dec). A failed write (a unique or a check violation) put the
    row's values into PostgreSQL's server log: the STATEMENT line has them inline (Django binds parameters on
    the client) and a check violation adds "Failing row contains (...)". bootstrap's step "database" turns
    both off for the app's role. The real step runs here, against the private PostgreSQL."""
    cluster.sql("postgres", "ALTER ROLE training RESET ALL")  # what a role made by an older release has
    try:
        check_what_postgresql_logs_for_the_app(box, cluster)
    finally:
        # The role is shared by the other tests of this module: back to what PrivateCluster made.
        cluster.sql("postgres", "ALTER ROLE training RESET ALL")


def check_what_postgresql_logs_for_the_app(box: Sandbox, cluster: PrivateCluster) -> None:
    step = subprocess.run(
        ["bash", "-c", f"source {OPS / 'bootstrap.sh'}; step_database"],
        env=box.env(TRAINING_LOG=str(box.root / "bootstrap.log")),
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert step.returncode == 0, step.stdout + step.stderr + (box.root / "bootstrap.log").read_text()
    assert re.fullmatch(r"database:\s+ok\n", step.stdout), step.stdout
    # What the README's check prints (the query it gives, as the superuser).
    stored = cluster.sql(
        "postgres", "SELECT setconfig FROM pg_db_role_setting WHERE setrole = 'training'::regrole"
    )
    assert stored == "{log_min_error_statement=panic,log_error_verbosity=terse}"
    # A table with a unique key and a check, owned by the app's role, like the app's own.
    cluster.sql("training", "CREATE TABLE log_probe (key text UNIQUE, note text CHECK (length(note) < 5))")
    cluster.sql("training", "ALTER TABLE log_probe OWNER TO training")
    log = cluster.socket / "pg.log"
    before = log.stat().st_size
    for role, marker in (("training", "MARKER"), ("postgres", "CONTROL")):
        # a check violation, and a unique violation whose key is the marker
        too_long = f"INSERT INTO log_probe VALUES ('k-{role}', '{marker}-12.3456789')"
        assert as_role(cluster, role, too_long).returncode
        assert as_role(cluster, role, f"INSERT INTO log_probe VALUES ('{marker}-key', 'ok')").returncode == 0
        assert as_role(cluster, role, f"INSERT INTO log_probe VALUES ('{marker}-key', 'ok')").returncode
    with log.open() as handle:
        handle.seek(before)
        added = handle.read()
    # The control: a session without the settings (the superuser's) puts its values into the log ...
    assert "CONTROL-12.3456789" in added
    assert "Failing row contains" in added
    assert "STATEMENT:" in added
    # ... the app's role puts in the error itself, and no value.
    app_lines = [line for line in added.splitlines() if "CONTROL" not in line]
    assert any("violates check constraint" in line for line in app_lines)
    assert any("violates unique constraint" in line for line in app_lines)
    assert "MARKER" not in added, [line for line in added.splitlines() if "MARKER" in line]
    # A new session of the app's role has both settings, and can't put them back itself.
    shown = as_role(cluster, "training", "SHOW log_min_error_statement; SHOW log_error_verbosity")
    assert shown.stdout.split() == ["panic", "terse"], shown.stdout + shown.stderr
    for setting in ("log_min_error_statement = error", "log_error_verbosity = verbose"):
        refused = as_role(cluster, "training", f"SET {setting}")
        assert refused.returncode != 0, setting
        assert "permission denied" in refused.stderr, setting
