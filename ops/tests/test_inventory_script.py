"""ops/inventory.sh: the inbox listing, the name checks, the sandbox it asks systemd for, and a real run of
the engine's inventory command through it (the program is real; systemd-run is a stand-in that runs it)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from ops_helpers import OPS, ROOT, Sandbox, hold_lock_file, stop_holder, write_script

from trailden_engine.testing import archives

# systemd-run as a stand-in that runs the program after the options (every option is --name=value), so the
# real engine does the work, as the current user, without a sandbox: the options are only recorded.
SYSTEMD_RUN = """#!/bin/bash
echo "systemd-run $*" >>"$FAKE_STATE/calls"
[[ -e $FAKE_STATE/run-fails ]] && exit 3
while [[ $1 == --* ]]; do shift; done
exec "$@"
"""
MARKERS = ["Zorbald", "Quixley", "zorbald.quixley", "Pfeffernussville"]


class Box:
    def __init__(self, root: Path) -> None:
        self.sandbox = Sandbox(root)
        self.inbox = root / "inbox"
        self.unpacked = root / "data" / "unpacked"
        self.inbox.mkdir()
        (root / "data").mkdir()
        write_script(self.sandbox.bin / "systemd-run", SYSTEMD_RUN)
        self.sandbox.extra_env.update({
            "TRAINING_INBOX_DIR": str(self.inbox),
            "TRAINING_UNPACKED_DIR": str(self.unpacked),
            "TRAINING_VENV": str(ROOT / ".venv"),
        })

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self.sandbox.run("inventory.sh", *args)

    def calls(self) -> list[str]:
        return [line for line in self.sandbox.calls() if line.startswith("systemd-run")]

    def put(self, name: str, data: bytes = b"x" * 1500) -> Path:
        path = self.inbox / name
        path.write_bytes(data)
        return path


@pytest.fixture
def box(tmp_path: Path) -> Box:
    return Box(tmp_path)


def test_the_script_is_there_and_is_root_only() -> None:
    text = (OPS / "inventory.sh").read_text()
    assert "require_root" in text
    for sandbox_line in ("--property=NoNewPrivileges=yes", "--property=ProtectSystem=strict",
                         '--property=ReadWritePaths="$UNPACKED_DIR"', '--property=ReadOnlyPaths="$INBOX_DIR"',
                         "--property=PrivateNetwork=yes", '--uid="$APP_UID" --gid="$APP_UID"',
                         '--property=MemoryMax="${memory_gb}G"', "--property=TasksMax=64"):
        assert sandbox_line in text.replace("\\\n        ", " "), sandbox_line


# ------------------------------------------------------------------ the listing


def test_the_listing_has_a_part_without_names_and_a_part_with_a_warning(box: Box) -> None:
    box.put("export_Zorbald_Quixley.zip", b"z" * 2_600_000)
    box.put("small.ZIP", b"z" * 200)
    box.put("notes.Smith", b"x")
    (box.inbox / "folder_Pfeffernussville").mkdir()
    (box.inbox / "link.zip").symlink_to(box.inbox / "small.ZIP")
    result = box.run()
    assert result.returncode == 0, result.stderr
    safe, divider, names = result.stdout.partition("FILE NAMES BELOW")
    assert divider
    assert "FOR YOUR EYES ONLY, DO NOT PASTE" in divider + names
    for marker in MARKERS:
        assert marker not in safe
    lines = [" ".join(line.split()) for line in safe.splitlines() if line.strip().startswith("#")]
    assert lines == ["#1 3 MB .zip", "#2 <1 MB (other)", "#3 <1 MB .zip"]  # sorted by name
    assert "export_Zorbald_Quixley.zip" in names
    assert "link.zip" not in names  # links and folders are not listed
    assert "folder_Pfeffernussville" not in names
    assert not box.calls()


def test_an_empty_inbox_says_so(box: Box) -> None:
    result = box.run()
    assert result.returncode == 0
    assert "inbox is empty" in result.stdout


def test_a_name_with_a_control_character_cannot_reach_the_terminal(box: Box) -> None:
    box.put("evil\x1b[31m.zip")
    names = box.run().stdout.partition("FILE NAMES BELOW")[2]
    assert "\x1b" not in names


# ------------------------------------------------------------------ what may be picked


@pytest.mark.parametrize("argument", [
    "../x.zip", "a/b.zip", "/etc/passwd", ".", "..", "", "--max-ratio", "-rf", "-x.zip",
    "missing.zip", "folder", "link.zip", "0", "5", "99999999999999999999", "name\nwith newline.zip",
    "Zorbald Quixley.zip",
])
def test_anything_but_a_plain_file_directly_in_the_inbox_is_refused(box: Box, argument: str) -> None:
    box.put("one.zip")
    (box.inbox / "folder").mkdir()
    (box.inbox / "link.zip").symlink_to(box.inbox / "one.zip")
    (box.inbox / "sub").mkdir()
    (box.inbox / "sub" / "deep.zip").write_bytes(b"x")
    result = box.run(argument)
    assert result.returncode == 2, (result.stdout, result.stderr)
    assert not box.calls()
    assert not box.unpacked.exists()
    assert "Zorbald" not in result.stdout + result.stderr  # a refusal never says what was typed


@pytest.mark.parametrize("flags", [
    ["--max-ratio"], ["--max-ratio", "abc"], ["--max-ratio", "0"], ["--max-ratio", "-5"],
    ["--max-ratio", "1000000000"], ["--max-total-gb", "1.5"], ["--unknown", "1"], ["--max-ratio", "5", "x"],
    ["--max-members", "5; rm -rf /"], ["--lenient-headers"],  # the flag is gone
    ["--memory-gb"], ["--memory-gb", "0"], ["--memory-gb", "1000"], ["--memory-gb", "abc"],
    ["--memory-gb", "-3"],
    ["--memory-gb", "2G"], ["--memory-gb", "3", "4"],
])
def test_a_limit_flag_must_be_a_whole_number(box: Box, flags: list[str]) -> None:
    box.put("one.zip")
    result = box.run("1", *flags)
    assert result.returncode == 2
    assert not box.calls()


def test_the_memory_flag_is_for_the_script_alone_and_defaults_to_three_gigabytes(box: Box) -> None:
    archives.build_strava_archive(box.inbox / "export.zip")
    assert box.run("1", "--max-ratio", "300").returncode == 0
    default = box.calls()[0]
    assert "--property=MemoryMax=3G" in default.split()
    assert "--property=TasksMax=64" in default.split()
    box.sandbox.clear_calls()
    shutil.rmtree(box.unpacked)  # the next run unpacks into a new folder anyway; keep the listing short
    assert box.run("1", "--memory-gb", "6", "--max-ratio", "300").returncode == 0
    call = box.calls()[0]
    assert "--property=MemoryMax=6G" in call.split()
    assert "--memory-gb" not in call.split("trailden-engine")[1]  # not passed on to the program
    assert call.endswith(" --max-ratio 300")


def test_no_selection_with_flags_only_is_a_usage_error(box: Box) -> None:
    box.put("one.zip")
    assert box.run("--max-ratio", "5").returncode == 2
    assert box.run("--help").returncode == 0


# ------------------------------------------------------------------ a real run


def make_archive(box: Box, name: str) -> None:
    archives.build_strava_archive(box.inbox / name)


def test_a_run_asks_for_the_sandbox_and_saves_the_report(box: Box) -> None:
    make_archive(box, "export_Zorbald_Quixley_zorbald.quixley.zip")
    box.put("a_first.zip", b"PK")  # so that the archive is #2 in the sorted list
    result = box.run("export_Zorbald_Quixley_zorbald.quixley.zip", "--max-ratio", "500")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stderr == ""
    call = box.calls()[0]
    for part in ("--uid=568", "--gid=568", "--unit=trailden-inventory", "--property=NoNewPrivileges=yes",
                 "--property=MemoryMax=3G", "--property=TasksMax=64",
                 "--property=ProtectSystem=strict", f"--property=ReadWritePaths={box.unpacked}",
                 f"--property=ReadOnlyPaths={box.inbox}", "--property=PrivateNetwork=yes",
                 "--property=PrivateTmp=yes", "--property=ProtectHome=yes", "--wait", "--pipe"):
        assert part in call.split(), part
    assert call.endswith(" --max-ratio 500")
    assert " --number 2 " in call
    runs = sorted(path for path in box.unpacked.iterdir() if re.fullmatch(r"\d{8}T\d{6}Z", path.name))
    assert len(runs) == 1
    stamp = runs[0]
    assert (stamp / "activities.csv").is_file()
    assert (box.unpacked / f"{stamp.name}.inventory.txt").read_text().startswith("TRAILDEN INVENTORY")
    assert json.loads((box.unpacked / f"{stamp.name}.inventory.json").read_text())["archive"]["number"] == 2
    assert "archive #2," in result.stdout
    assert f"{stamp}.inventory.txt" in result.stdout
    # The report and the lines around it never carry the archive's name or the person's values.
    for marker in [*MARKERS, "Gravelhawk", "mailzz"]:
        assert marker not in result.stdout, marker
    assert [path.name for path in box.unpacked.iterdir() if path.name.startswith(".")] == []


def test_a_refusal_is_shown_in_fixed_words_and_leaves_nothing(box: Box) -> None:
    archives.HOSTILE["traversal"](box.inbox / "evil_Zorbald.zip")
    result = box.run("1")
    assert result.returncode == 2
    report = result.stdout.split("...\n", 1)[1].split("\n\n", 1)[0]  # what the program printed
    assert json.loads(report)["error"] == "path_traversal"
    assert "FAILED" in result.stdout
    assert "--max-total-gb" in result.stdout  # tells which flag raises a limit
    assert "Zorbald" not in result.stdout + result.stderr
    assert [path.name for path in box.unpacked.iterdir()] == []


KILLED_AFTER_UNPACKING = """#!/bin/bash
echo "systemd-run $*" >>"$FAKE_STATE/calls"
while [[ $# -gt 0 ]]; do
    [[ $1 == --into ]] && mkdir -p "$2"
    shift
done
exit 137
"""


def test_a_run_killed_after_unpacking_says_where_the_files_are_and_how_to_delete_them(box: Box) -> None:
    make_archive(box, "export_Zorbald.zip")
    write_script(box.sandbox.bin / "systemd-run", KILLED_AFTER_UNPACKING)
    result = box.run("1")
    assert result.returncode == 137
    [stamp] = [path for path in box.unpacked.iterdir() if re.fullmatch(r"\d{8}T\d{6}Z", path.name)]
    assert f"still in {stamp}: delete them when you are done: rm -r {stamp}" in result.stdout
    assert "--memory-gb 6" in result.stdout  # the way to give a run more memory
    assert "Zorbald" not in result.stdout + result.stderr


def test_a_refusal_before_anything_is_unpacked_has_no_files_to_delete(box: Box) -> None:
    archives.HOSTILE["traversal"](box.inbox / "evil.zip")
    result = box.run("1")
    assert result.returncode == 2
    assert "still in" not in result.stdout


def test_a_run_that_systemd_cannot_start_is_a_failure(box: Box) -> None:
    box.put("one.zip")
    box.sandbox.switch("run-fails")
    result = box.run("1")
    assert result.returncode == 3
    assert "FAILED" in result.stdout


def test_stale_partial_folders_are_cleaned_but_nothing_else(box: Box) -> None:
    make_archive(box, "export.zip")
    (box.unpacked / ".partial-abc123" / "tree").mkdir(parents=True)
    (box.unpacked / ".partial-abc123" / "tree" / "half.bin").write_bytes(b"x")
    keep = box.unpacked / "20260101T000000Z"
    keep.mkdir()
    (keep / "mine.txt").write_text("an earlier run")
    (box.unpacked / ".hidden-other").mkdir()
    assert box.run("1").returncode == 0
    names = sorted(path.name for path in box.unpacked.iterdir())
    assert ".partial-abc123" not in names
    assert ".hidden-other" in names
    assert "20260101T000000Z" in names
    assert (keep / "mine.txt").read_text() == "an earlier run"


def test_one_inventory_at_a_time(box: Box) -> None:
    make_archive(box, "export.zip")
    holder = hold_lock_file(box.sandbox.locks / "trailden-inventory.lock")
    try:
        result = box.run("1")
    finally:
        stop_holder(holder)
    assert result.returncode == 75
    assert not box.calls()
    box.sandbox.switch("active-trailden-inventory.service")  # a unit left running by a closed terminal
    result = box.run("1")
    assert result.returncode == 75
    assert not box.calls()


def test_the_engine_gets_the_inbox_path_but_the_script_never_prints_it(box: Box) -> None:
    make_archive(box, "export_Zorbald.zip")
    result = box.run("1")
    assert result.returncode == 0
    assert str(box.inbox) not in result.stdout
    assert "export_Zorbald" not in result.stdout + result.stderr
    assert os.fspath(box.inbox / "export_Zorbald.zip") in box.calls()[0]  # the program was given the path
