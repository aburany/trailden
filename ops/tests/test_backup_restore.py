"""backup.sh, restore-test.sh and restore.sh, against a private PostgreSQL 16 with the app's own tables.

The database is filled by the app's real ``migrate`` (Procrastinate's types, functions and triggers
included), then with made-up rows, and owned by a plain role, the way bootstrap leaves it. ``runuser`` and
``setpriv`` are stand-ins that just run the command; ``systemctl``, ``systemd-run`` and ``curl`` are
recording stand-ins.
Everything else (pg_dump, pg_restore, psql, createdb, the scripts) is real.
"""

from __future__ import annotations

import re
import stat
import subprocess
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
    for name in names:
        (box.backups / name).write_bytes(b"made up")


# --- backup.sh ----------------------------------------------------------------------------------------------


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
    assert list(values) == ["time", "outcome", "kind", "size_mb", "kept"]
    assert (values["outcome"], values["kind"], values["size_mb"], values["kept"]) == (
        "ok",
        "nightly",
        "1",
        "1",
    )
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
    make_old_dumps(box, days("20200120", 20))  # all of them as new as "now" by file time, old by name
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


def test_a_dump_that_fails_leaves_the_old_dumps_alone(box: Sandbox) -> None:
    make_old_dumps(box, days("20200120", 20))
    write_script(box.bin / "pg_dump", "#!/bin/bash\necho 'half a dump'\necho MARKER-pg-error >&2\nexit 1\n")
    result = box.run("backup.sh")
    assert result.returncode == 1
    assert re.match(r"backup:\s+FAILED: pg_dump didn't finish", result.stdout)
    assert "MARKER" not in result.stdout + result.stderr  # the tool's own words go to the log only
    assert "MARKER-pg-error" in box.log.read_text()
    assert backup_files(box) == sorted(days("20200120", 20))  # nothing rotated, nothing added
    assert not [p for p in box.backups.iterdir() if p.name.startswith(".")]  # the partial file is removed
    values = state_file(box.state / "backup-result")
    assert (values["outcome"], values["size_mb"], values["kept"]) == ("dump_failed", "0", "20")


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


# --- restore-test.sh ---------------------------------------------------------------------------------------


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
    assert list(values) == ["time", "outcome", "tables", "mismatched", "mismatched_tables", "migrations"]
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
    (box.backups / name).write_bytes((box.backups / name).read_bytes()[:200])  # cut short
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
    make_old_dumps(box, [nightly("20200101"), pre_update("20991231")])  # unreadable fakes: never picked
    assert box.run("backup.sh").returncode == 0
    assert box.run("restore-test.sh").returncode == 0
    assert box.calls() == []  # no service was stopped, started or asked: the live app is untouched
    assert count(cluster, "core_athlete") == 2


# --- restore.sh --------------------------------------------------------------------------------------------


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
    assert statefiles.count_backups(box.backups) == 1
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
