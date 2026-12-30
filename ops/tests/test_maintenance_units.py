"""The update path and the three timers: the unit files, and the bootstrap step that installs them.

The step runs here with stand-ins for systemctl, setpriv and runuser (see ops_helpers.py). What only the NAS
can show is listed in ops/README.md.
"""

from __future__ import annotations

import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from ops_helpers import OPS, ROOT, Sandbox

UNITS = OPS / "systemd"
SERVICES = [
    "trailden-update.service",
    "trailden-update-check.service",
    "trailden-backup.service",
    "trailden-restore-test.service",
]
TIMERS = ["trailden-update-check.timer", "trailden-backup.timer", "trailden-restore-test.timer"]
PATH_UNIT = "trailden-update.path"
MAINTENANCE = [PATH_UNIT, *TIMERS]


def parse_unit(path: Path) -> dict[str, dict[str, list[str]]]:
    sections: dict[str, dict[str, list[str]]] = {}
    current: dict[str, list[str]] | None = None
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        assert not line.endswith("\\"), f"line continuation in {path.name}"
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1], {})
            continue
        key, separator, value = line.partition("=")
        assert separator, f"{path.name}: {line}"
        assert current is not None
        current.setdefault(key, []).append(value)
    return sections


def lib(*names: str) -> list[str]:
    """Values from lib.sh with no test overrides, so they are the NAS's own."""
    import os

    env = {key: value for key, value in os.environ.items() if not key.startswith("TRAINING_")}
    reply = subprocess.run(
        ["bash", "-c", f"source {OPS / 'lib.sh'}; " + "; ".join(f'echo "${name}"' for name in names)],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return reply.stdout.splitlines()


# --- the unit files ---------------------------------------------------------------------------------------


def test_the_new_unit_files_are_the_ones_bootstrap_installs() -> None:
    on_disk = {path.name for path in UNITS.iterdir()} - {
        "trailden-web.service",
        "trailden-worker.service",
        "trailden-tunnel.service",
    }
    assert on_disk == {*SERVICES, *MAINTENANCE}
    text = (OPS / "bootstrap.sh").read_text()
    for name in (*SERVICES, *MAINTENANCE):
        assert name in text, name


def test_the_path_unit_watches_the_request_file_the_web_app_writes() -> None:
    unit = parse_unit(UNITS / PATH_UNIT)
    [request_file] = lib("UPDATE_REQUEST_FILE")
    assert unit["Path"]["PathExists"] == [request_file] == ["/var/lib/training/update-request"]
    assert unit["Path"]["Unit"] == ["trailden-update.service"]
    assert unit["Install"]["WantedBy"] == ["multi-user.target"]


# --- how often the path unit may start the service ----------------------------------------------------------
# Two limits can stop the watching for good, both from systemd.path(5):
#   - the path unit's own TriggerLimitIntervalSec= / TriggerLimitBurst= ("If the limit is hit, the unit is
#     placed into a failure mode, and will not watch the paths anymore until restarted");
#   - the start limit of the service it starts, StartLimitIntervalSec= / StartLimitBurst= in systemd.unit(5)
#     ("the error condition that the start rate limit is hit is propagated from the service unit to the path
#     unit and causes the path unit to fail as well"). Its defaults are 5 starts in 10 s
#     (systemd-system.conf(5)).
# Nothing here runs systemd. The rule is modelled the way the man pages state it ("Units which are started
# more than burst times within an interval time span are not permitted to start any more"): a window opens
# with a start, holds at most BURST starts, and the next start after INTERVAL opens a new one.

OLD_LIMITS = {"path": (60, 5), "service": (10, 5)}  # what the unit files gave before, the service by default


def update_limits() -> dict[str, tuple[int, int]]:
    path = parse_unit(UNITS / PATH_UNIT)["Path"]
    service = parse_unit(UNITS / "trailden-update.service")["Unit"]
    [path_interval], [path_burst] = path["TriggerLimitIntervalSec"], path["TriggerLimitBurst"]
    # Left out of the service file, systemd's defaults apply.
    [service_interval] = service.get("StartLimitIntervalSec", ["10"])
    [service_burst] = service.get("StartLimitBurst", ["5"])
    return {
        "path": (int(path_interval), int(path_burst)),
        "service": (int(service_interval), int(service_burst)),
    }


def first_start_refused(starts: list[float], interval: int, burst: int) -> float | None:
    """The time of the first start one limit refuses, or None. 0 switches a limit off."""
    if interval == 0 or burst == 0:
        return None
    opened, count = None, 0
    for at in starts:
        if opened is None or at - opened > interval:
            opened, count = at, 1
        elif count < burst:
            count += 1
        else:
            return at
    return None


def watching_stops(starts: list[float], limits: dict[str, tuple[int, int]]) -> bool:
    return any(first_start_refused(starts, *limit) is not None for limit in limits.values())


SIX_IN_A_MINUTE = [0.0, 9.0, 18.0, 27.0, 36.0, 45.0]  # review 3, A1: a press, a reload, a press ...
EVERY_SECOND_FOR_TEN_MINUTES = [float(second) for second in range(600)]  # faster than a person keeps up
A_PROGRAM = [number * 0.035 for number in range(2000)]  # a junk request is dropped in about 35 ms


def test_the_old_limits_were_reached_by_six_presses_in_a_minute() -> None:
    assert watching_stops(SIX_IN_A_MINUTE, OLD_LIMITS)  # the model shows the finding


def test_no_pressing_of_buttons_can_stop_the_watching_for_requests() -> None:
    limits = update_limits()
    assert not watching_stops(SIX_IN_A_MINUTE, limits)
    assert not watching_stops(EVERY_SECOND_FOR_TEN_MINUTES, limits)
    # Both limits are written into the unit files, with the same numbers: neither is left to a default.
    assert limits["path"] == limits["service"]
    service = parse_unit(UNITS / "trailden-update.service")
    assert "StartLimitBurst" in service["Unit"]  # systemd reads these two in [Unit] only
    assert "StartLimitIntervalSec" in service["Unit"]


def test_a_limit_is_still_there_for_a_request_that_is_never_removed() -> None:
    # Neither limit is switched off (0 would do that: "Set either to 0 to disable any form of trigger rate
    # limiting"; "may be set to 0 to disable any kind of rate limiting"). A request that can't be removed, an
    # update.sh that can't start, or a program that writes requests in a loop must not start root's script
    # for ever, as fast as it goes: that still ends with the watching stopped.
    limits = update_limits()
    for interval, burst in limits.values():
        assert interval > 0
        assert burst > 0
        assert burst / interval <= 2  # at most two starts a second, for ever, whatever writes the requests
    assert watching_stops(A_PROGRAM, limits)




@pytest.mark.parametrize(
    ("name", "script"),
    [
        ("trailden-update.service", "update.sh --from-request"),
        ("trailden-update-check.service", "update.sh --check"),
        ("trailden-backup.service", "backup.sh"),
        ("trailden-restore-test.service", "restore-test.sh --fresh"),
    ],
)
def test_each_service_is_a_oneshot_that_runs_one_script_as_root(name: str, script: str) -> None:
    unit = parse_unit(UNITS / name)
    service = unit["Service"]
    assert service["Type"] == ["oneshot"]
    assert service["ExecStart"] == [f"/opt/training/app/ops/{script}"]
    assert (
        "User" not in service
    )
    assert (
        "Group" not in service
    )
    assert "Restart" not in service
    assert "Install" not in unit  # never enabled: the path or the timer starts it
    assert (
        "EnvironmentFile" not in service
    )
    assert (
        "Environment" not in service
    )
    file = OPS / script.split()[0]
    assert file.is_file(), file
    assert file.stat().st_mode & stat.S_IXUSR, file
    assert "TimeoutStartSec" in service  # a hung job must end


def test_the_scripts_the_services_run_live_where_lib_sh_says_the_code_is() -> None:
    [code_dir] = lib("CODE_DIR")
    for name in SERVICES:
        [command] = parse_unit(UNITS / name)["Service"]["ExecStart"]
        assert command.startswith(code_dir + "/ops/")


@pytest.mark.parametrize(
    ("name", "calendar", "delay"),
    [
        ("trailden-update-check.timer", "*-*-* 06:00:00", "1h"),
        ("trailden-backup.timer", "*-*-* 03:30:00", "15min"),
        ("trailden-restore-test.timer", "*-*-01 05:00:00", "15min"),
    ],
)
def test_each_timer_runs_at_its_time_and_catches_up(name: str, calendar: str, delay: str) -> None:
    unit = parse_unit(UNITS / name)
    assert unit["Timer"]["OnCalendar"] == [calendar]
    assert unit["Timer"]["RandomizedDelaySec"] == [delay]
    assert unit["Install"]["WantedBy"] == ["timers.target"]
    assert (
        UNITS / name.replace(".timer", ".service")
    ).is_file()  # the service of the same name is what it starts
    assert "Unit" not in unit["Timer"]


def test_every_timer_that_can_be_missed_is_persistent() -> None:
    for name in TIMERS:
        assert parse_unit(UNITS / name)["Timer"]["Persistent"] == ["true"], name


def test_the_restore_test_comes_after_the_nightly_backup_and_takes_its_own_dump() -> None:
    backup = parse_unit(UNITS / "trailden-backup.timer")["Timer"]["OnCalendar"][0]
    test = parse_unit(UNITS / "trailden-restore-test.timer")["Timer"]["OnCalendar"][0]
    assert backup.endswith("03:30:00")
    assert test.endswith("05:00:00")
    assert parse_unit(UNITS / "trailden-restore-test.service")["Service"]["ExecStart"][0].endswith("--fresh")


def test_the_backup_services_reach_the_database_after_it_is_up() -> None:
    for name in ("trailden-backup.service", "trailden-restore-test.service"):
        assert "postgresql.service" in parse_unit(UNITS / name)["Unit"]["After"][0]


@pytest.mark.parametrize(
    "name", ["trailden-backup.service", "trailden-restore-test.service", "trailden-update-check.service"]
)
def test_a_job_that_only_ever_steps_down_to_another_user_can_never_gain_privileges(name: str) -> None:
    # The scripts switch to the app user and to postgres with setpriv and runuser: a system call that root
    # makes, not a set-uid program. NoNewPrivileges only stops gaining rights through execve
    # (systemd.exec(5)), so it takes nothing from them. (The update service is left without it: it runs apt.)
    assert parse_unit(UNITS / name)["Service"]["NoNewPrivileges"] == ["yes"]
    assert "NoNewPrivileges" not in parse_unit(UNITS / "trailden-update.service")["Service"]


def test_the_units_hold_no_secret() -> None:
    for name in (*SERVICES, *MAINTENANCE):
        text = (UNITS / name).read_text()
        assert not re.search(r"[A-Za-z0-9_-]{40,}", text), name
        assert not re.search(r"SECRET|TOKEN|PASSWORD", text), name


@pytest.mark.skipif(shutil.which("systemd-analyze") is None, reason="systemd-analyze is not installed")
def test_systemd_knows_every_directive_and_every_calendar_expression() -> None:
    command = [
        "systemd-analyze",
        "verify",
        "--man=no",
        *(str(UNITS / name) for name in (*SERVICES, *MAINTENANCE, *APP_UNITS)),
    ]
    reply = subprocess.run(command, capture_output=True, text=True, check=False)
    unexpected = [
        line
        for line in (reply.stdout + reply.stderr).splitlines()
        if line.strip() and "is not executable: No such file or directory" not in line
    ]
    assert unexpected == []
    for name in TIMERS:
        [calendar] = parse_unit(UNITS / name)["Timer"]["OnCalendar"]
        answer = subprocess.run(
            ["systemd-analyze", "calendar", calendar], capture_output=True, text=True, check=False
        )
        assert answer.returncode == 0, answer.stderr
        assert "Next elapse" in answer.stdout


# --- the bootstrap step -----------------------------------------------------------------------------------


@pytest.fixture
def box(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path)


def run_step(box: Sandbox, name: str, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", f"source {OPS / 'bootstrap.sh'}; {name}"],
        cwd=ROOT,
        env=box.env(TRAINING_LOG=str(box.root / "log"), **extra),
        capture_output=True,
        text=True,
        check=False,
    )


def installed(box: Sandbox) -> list[str]:
    return sorted(path.name for path in (box.root / "units").iterdir())


def touching_a_service(calls: list[str]) -> list[str]:
    """Calls that start, stop or restart a oneshot service (the step must never make one)."""
    return [
        call
        for call in calls
        if re.match(r"systemctl (restart|start|stop|try-restart|reload-or-restart|kill)\b", call)
        and re.search(r"trailden-[a-z-]+\.service", call)
    ]


def test_the_step_installs_enables_and_starts_the_path_and_the_timers(box: Sandbox) -> None:
    reply = run_step(box, "step_timers")
    assert reply.returncode == 0, reply.stdout + reply.stderr
    assert re.fullmatch(r"timers:\s+ok\n", reply.stdout)
    assert installed(box) == sorted([*SERVICES, *MAINTENANCE])
    for name in (*SERVICES, *MAINTENANCE):
        copy = box.root / "units" / name
        assert copy.read_bytes() == (UNITS / name).read_bytes()
        assert stat.S_IMODE(copy.stat().st_mode) == 0o644
    assert stat.S_IMODE(box.backups.stat().st_mode) == 0o750  # the dump folder, made by the app user
    calls = box.calls()
    assert calls[0] == "systemctl daemon-reload"
    assert calls[1] == f"systemctl enable {' '.join(MAINTENANCE)}"
    assert sorted(call for call in calls if call.startswith("systemctl restart")) == sorted(
        f"systemctl restart {name}" for name in MAINTENANCE
    )
    assert touching_a_service(calls) == []


APP_UNITS = ["trailden-web.service", "trailden-worker.service"]


@pytest.mark.parametrize("name", APP_UNITS)
def test_the_app_and_the_worker_are_started_again_whatever_ended_them(name: str) -> None:
    """Review M3 of the Garmin sync: when PostgreSQL is restarted the worker ends with exit code 0
    (``test_training_lost_jobs`` shows it), and ``Restart=on-failure`` left it down. And systemd must not give
    up while the database is away for minutes."""
    unit = parse_unit(UNITS / name)
    assert unit["Service"]["Restart"] == ["always"]
    assert 5 <= int(unit["Service"]["RestartSec"][0]) <= 30
    assert unit["Unit"]["StartLimitIntervalSec"] == ["0"]  # systemd reads it in [Unit] only


def test_an_update_brings_a_changed_unit_to_the_running_worker(box: Sandbox, tmp_path: Path) -> None:
    """``update.sh`` runs the new release's ``bootstrap.sh`` (``test_update``), and this is its step: the new
    file is put in place, systemd reads it, and both services start again with it."""
    deployed = {"TRAINING_DEPLOYED_FILE": str(tmp_path / "deployed-rev")}
    assert run_step(box, "step_services", **deployed).returncode == 0
    for name in APP_UNITS:
        box.switch(f"active-{name}")
    box.clear_calls()
    assert run_step(box, "step_services", **deployed).returncode == 0  # nothing new: nothing is restarted
    assert not [call for call in box.calls() if "restart" in call or "daemon-reload" in call]
    old = (UNITS / "trailden-worker.service").read_text().replace("Restart=always", "Restart=on-failure")
    (box.root / "units" / "trailden-worker.service").write_text(old)  # what v0.3.10 left there
    box.clear_calls()
    reply = run_step(box, "step_services", **deployed)
    assert re.fullmatch(r"services:\s+ok \(restarted\)\n|services \(restarted\):\s+ok\n", reply.stdout)
    calls = box.calls()
    reload = calls.index("systemctl daemon-reload")
    assert calls.index(f"systemctl restart {' '.join(APP_UNITS)}") > reload
    assert "Restart=always" in (box.root / "units" / "trailden-worker.service").read_text()


def test_the_app_starts_again_with_an_encryption_key_made_now(box: Sandbox, tmp_path: Path) -> None:
    """The app reads its secrets when it starts. The code may be the same: bootstrap.sh run by hand."""
    deployed = {"TRAINING_DEPLOYED_FILE": str(tmp_path / "deployed-rev")}
    assert run_step(box, "step_services", **deployed).returncode == 0
    for name in APP_UNITS:
        box.switch(f"active-{name}")
    for restarts in (1, 0):  # the key is made once
        box.clear_calls()
        assert run_step(box, "step_encryption_key", **deployed).returncode == 0
        assert run_step(box, "step_services", **deployed).returncode == 0
        assert sum("systemctl restart" in call for call in box.calls()) == restarts


def test_a_second_run_changes_nothing(box: Sandbox) -> None:
    run_step(box, "step_timers")
    for name in MAINTENANCE:
        box.switch(f"active-{name}")  # the stand-in has them running now
    box.clear_calls()
    before = {path.name: path.stat().st_mtime_ns for path in (box.root / "units").iterdir()}
    reply = run_step(box, "step_timers")
    assert reply.returncode == 0
    assert {path.name: path.stat().st_mtime_ns for path in (box.root / "units").iterdir()} == before
    calls = box.calls()
    assert "systemctl daemon-reload" not in calls
    assert not [
        call for call in calls if call.startswith(("systemctl restart", "systemctl start", "systemctl stop"))
    ]


def test_a_changed_timer_is_reloaded_and_restarted_alone(box: Sandbox) -> None:
    run_step(box, "step_timers")
    for name in MAINTENANCE:
        box.switch(f"active-{name}")
    box.clear_calls()
    (box.root / "units" / "trailden-backup.timer").write_text("# changed on the NAS\n")
    assert run_step(box, "step_timers").returncode == 0
    calls = box.calls()
    assert "systemctl daemon-reload" in calls
    assert [call for call in calls if call.startswith("systemctl restart")] == [
        "systemctl restart trailden-backup.timer"
    ]
    assert (box.root / "units" / "trailden-backup.timer").read_bytes() == (
        UNITS / "trailden-backup.timer"
    ).read_bytes()


def test_a_changed_service_file_is_reloaded_but_the_service_is_never_restarted(box: Sandbox) -> None:
    # This step runs inside trailden-update.service during an update: restarting it would kill the update.
    run_step(box, "step_timers")
    for name in MAINTENANCE:
        box.switch(f"active-{name}")
    box.switch("active-trailden-update.service")
    box.clear_calls()
    for name in SERVICES:
        (box.root / "units" / name).write_text("# changed on the NAS\n")
    assert run_step(box, "step_timers").returncode == 0
    calls = box.calls()
    assert "systemctl daemon-reload" in calls
    assert touching_a_service(calls) == []
    assert not [
        call for call in calls if call.startswith("systemctl restart")
    ]  # and no timer either: they didn't change


def test_a_stopped_path_unit_is_started_again(box: Sandbox) -> None:
    run_step(box, "step_timers")
    for name in TIMERS:
        box.switch(f"active-{name}")
    box.switch(f"active-{PATH_UNIT}", on=False)  # the path unit stopped
    box.clear_calls()
    assert run_step(box, "step_timers").returncode == 0
    assert [call for call in box.calls() if call.startswith("systemctl restart")] == [
        f"systemctl restart {PATH_UNIT}"
    ]


def test_a_unit_that_cannot_be_started_is_reported_with_its_codes(box: Sandbox) -> None:
    box.switch("start-fails")
    reply = run_step(box, "step_timers")
    assert reply.returncode == 1
    assert re.match(r"timers:\s+FAILED: can't start trailden-update\.path, see ", reply.stdout)
    assert "ActiveState=failed" in reply.stdout  # codes only, from systemctl show


def test_a_backup_folder_that_cannot_be_made_stops_the_step(box: Sandbox, tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where the folder should be")
    reply = run_step(box, "step_timers", TRAINING_BACKUP_DIR=str(blocker / "backups"))
    assert reply.returncode == 1
    assert "can't make" in reply.stdout
    assert box.calls() == []


# --- --non-interactive ------------------------------------------------------------------------------------


def test_without_a_terminal_the_garmin_prompt_is_skipped_when_asked(box: Sandbox) -> None:
    reply = run_step(box, "NON_INTERACTIVE=1; step_secrets")
    assert reply.returncode == 0, reply.stdout
    assert reply.stdout == "Garmin key: not set. Later: ops/set-secret.sh garmin\n"
    assert not (box.conf / "secrets.env").read_text().count("GARMIN")  # nothing was asked, nothing saved


def test_a_key_that_is_there_is_still_reported_when_not_asking(box: Sandbox) -> None:
    (box.conf / "secrets.env").write_text("GARMIN_API_KEY='x1234567'\n")
    reply = run_step(box, "NON_INTERACTIVE=1; step_secrets")
    assert re.fullmatch(r"Garmin key:\s+ok\n", reply.stdout)


def test_the_flag_is_understood_and_nothing_else_is() -> None:
    text = (OPS / "bootstrap.sh").read_text()
    assert "--non-interactive) NON_INTERACTIVE=1 ;;" in text
    for flags in (["--bogus"], ["--non-interactive", "--bogus"], ["preflight"]):
        reply = subprocess.run(
            [str(OPS / "bootstrap.sh"), *flags], capture_output=True, text=True, check=False
        )
        assert reply.returncode == 2
        assert reply.stdout == "Usage: ops/bootstrap.sh [--preflight] [--non-interactive]\n"


def test_the_garmin_prompt_still_comes_last_and_only_without_the_flag() -> None:
    text = (OPS / "bootstrap.sh").read_text()
    start = text.index("step_secrets() {")
    body = text[start : text.index("\n}\n", start)]
    assert body.index("((NON_INTERACTIVE))") < body.index("set-secret.sh")


# --- the docs ---------------------------------------------------------------------------------------------


def test_the_readme_says_what_the_scripts_really_do_about_rollbacks_backups_and_the_tunnel() -> None:
    """Review 1, claims 1, 2, 4 and 5: sentences that were not true must not come back, and the true ones are
    there. (What the scripts do is tested where the scripts are tested; this only keeps the words in step.)"""
    text = " ".join((OPS / "README.md").read_text().split())  # where a line breaks does not matter
    for not_true in (
        "only if the list of applied migrations changed",  # claim 5: also when unreadable, or cut off
        "bootstrap never upgrades it afterwards",  # claim 2: it does when the program says it is too old
        "another bootstrap is running, nothing done",  # the line the script prints has changed
        "TriggerLimitBurst=5",
        "Nothing runs or fakes `cloudflared`",
    ):
        assert not_true not in text, not_true
    for true in (
        # claim 4: what rolls an update back is not only the health check
        "### What rolls an update back, and what does not",
        "any core step of the new release's `bootstrap.sh` fails",
        "does not end within 15 minutes",
        # claim 1: a tunnel step that hangs; where the warning can be seen
        "A tunnel step that **hangs**",
        "the page that shows the warning is reached through that very tunnel",
        # claim 5: when the database is restored, and what the three numbers of the rotation mean
        "the list of names in `django_migrations`",
        "can't be read, before the update or after it",
        "was cut off",
        "the current month is one of them",
        "counts among the 14",
        # what the fixes of this round added
        "### If an update was cut off",
        "trailden-migrate.service",
        "100 times in a minute",
    ):
        assert true in text, true


def test_the_readme_describes_the_new_scripts_units_and_files() -> None:
    text = (OPS / "README.md").read_text()
    for part in (
        "update.sh",
        "backup.sh",
        "restore.sh",
        "restore-test.sh",
        "trailden-update.path",
        "trailden-update-check.timer",
        "trailden-backup.timer",
        "trailden-restore-test.timer",
        "/var/lib/training/update-request",
        "/var/lib/trailden-state",
        "/var/lib/trailden-state/update-result",
        "/var/lib/trailden-state/backup-result",
        "/var/lib/trailden-state/backups",
        "/run/trailden",
        "/srv/training/data/backups",
        "## If a release tag was moved",
        "updated_with_warning",
        "unlisted_files",
        "--unlisted",
        "no_space",
        "tag_moved",
        "/var/log/training-update.log",
        "## After a disaster",
        "--non-interactive",
        "timers",
    ):
        assert part in text, part
    # The files root writes are not in the app's home any more.
    # (The one place the old path is named is the note about the first update to this release.)
    assert "| `/var/lib/training/update-result`" not in text
    assert "/var/lib/training/backup-result" not in text
    assert "/run/lock/" not in text
