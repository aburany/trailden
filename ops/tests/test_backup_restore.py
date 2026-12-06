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
NAME = re.compile(r"trailden-[0-9]{8}T[0-9]{6}Z(-pre-update)?\.dump")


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
    assert re.fullmatch(r"restore test \(trailden-\S+\.dump, [0-9]+ tables\):\s+ok\n", result.stdout), (
        result.stdout
    )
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


def test_a_manifest_entry_whose_file_is_gone_is_dropped(box: Sandbox) -> None:
    make_listed_dumps(box, days("20200120", 3))
    (box.backups / nightly("20200120")).unlink()
    assert box.run("backup.sh").returncode == 0
    assert nightly("20200120") not in manifest_of(box)
    assert state_file(box.state / "backup-result")["kept"] == "3"  # two old ones and the new one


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
