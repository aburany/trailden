"""ops/import.sh: the inbox listing, the name checks, one export alone never imported for real, the
inventory's sandbox for the unpacking (the same properties, a test holds the two lists equal), a run of both
steps, the Garmin dry run with its compare (two archives, each unpacked the same way), the refusal of an
archive of the wrong kind, and the real import of both exports (importer part 4b): its arguments, the backup
first (the real backup.sh, with stand-ins for pg_dump and pg_restore), a failed backup that stops it, the
wait passed on, a run of it twice.

Step 1 is real: the engine's ``unpack`` runs through a stand-in for systemd-run that runs the program as the
current user (its options are only recorded). Step 2 goes through ops/manage.sh to systemd-run too; there the
stand-in only records the call and prints a made-up report, so no web app and no database is started here (the
web command is tested in web/tests/training/test_training_strava_import.py).
"""

from __future__ import annotations

import contextlib
import os
import re
import signal
import subprocess
import time
from pathlib import Path

import pytest
from ops_helpers import OPS, ROOT, Sandbox, hold_lock_file, stop_holder, write_script

from trailden_engine.testing import archives, cards

# Step 1 (trailden-engine): run it. Step 2 (trailden-web): record it, say whether the folder is there, print a
# made-up report. "web-fails" in $FAKE_STATE makes step 2 fail.
SYSTEMD_RUN = r"""#!/bin/bash
echo "systemd-run $*" >>"$FAKE_STATE/calls"
[[ -e $FAKE_STATE/run-fails ]] && exit 3
while [[ $1 == --* ]]; do shift; done
if [[ $1 == */trailden-web ]]; then
    [[ -d $3 ]] && echo "folder there" >>"$FAKE_STATE/web"
    for word in "$@"; do
        [[ $word == */unpacked/* && -d $word ]] && echo "there: ${word##*/}" >>"$FAKE_STATE/web-folders"
    done
    name=${2#import_}
    if [[ $name == card && " $* " == *" --import-for-real "* ]]; then
        echo "TRAILDEN CARD IMPORT, REAL: made up for the test"
    elif [[ " $* " == *" --import-for-real "* ]]; then
        echo "TRAILDEN BOTH IMPORTS, REAL: made up for the test"
    else
        echo "TRAILDEN ${name^^} IMPORT, DRY RUN: made up for the test"
    fi
    [[ -e $FAKE_STATE/web-fails ]] && exit 1
    exit 0
fi
# The n-th unpacking fails when $FAKE_STATE/unpack-fails-<n> is there.
count=$(( $(cat "$FAKE_STATE/unpacks" 2>/dev/null || echo 0) + 1 ))
echo "$count" >"$FAKE_STATE/unpacks"
[[ -e $FAKE_STATE/unpack-fails-$count ]] && exit 2
tee -a "$FAKE_STATE/stdin" | "$@"
"""
MARKERS = ["Zorbald", "Quixley", "zorbald.quixley", "Pfeffernussville"]


def _block(script: str, program: str) -> list[str]:
    """The systemd-run call of ``script`` that starts ``program``: its words, in order."""
    text = (OPS / script).read_text().replace("\\\n", " ")
    line = next(line for line in text.splitlines() if "systemd-run" in line and program in line)
    return line.split()


def _properties(words: list[str]) -> list[str]:
    return [word for word in words if word.startswith("--property")]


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
        return self.sandbox.run("import.sh", *args)

    def calls(self) -> list[str]:
        return [line for line in self.sandbox.calls() if line.startswith("systemd-run")]

    def put(self, name: str, data: bytes = b"x" * 1500) -> Path:
        path = self.inbox / name
        path.write_bytes(data)
        return path

    def export(self, name: str = "export_Zorbald_Quixley_zorbald.quixley.zip") -> Path:
        path = self.inbox / name
        archives.build_strava_export(path)
        return path

    def garmin(self, name: str = "a_garmin_zorbald.quixley@mailzz.example.zip") -> Path:
        path = self.inbox / name
        archives.build_garmin_export(path)
        return path

    def card(self, name: str = "m_card_zorbald.quixley.zip") -> Path:
        path = self.inbox / name
        cards.build_card_archive(path, nights=1)
        return path

    def stamps(self) -> list[Path]:
        if not self.unpacked.exists():
            return []
        return sorted(p for p in self.unpacked.iterdir() if re.fullmatch(r"\d{8}T\d{6}Z", p.name))


@pytest.fixture
def box(tmp_path: Path) -> Box:
    return Box(tmp_path)


# ------------------------------------------------------------------ the script and its sandbox


def test_the_unpacking_has_the_inventorys_sandbox_property_for_property() -> None:
    # import.sh's folder is "$into" (so that a stop handled inside unpack_into sees main's "$target"):
    # the same word.
    mine = [word.replace('"$into"', '"$target"') for word in _block("import.sh", "trailden-engine")]
    inventory = _block("inventory.sh", "trailden-engine")
    assert _properties(mine) == _properties(inventory)  # the same lines, in the same order
    # The rest of the call too, but the unit's name, its description and the program's own words.
    def plain(words: list[str]) -> list[str]:
        return [w for w in words if not w.startswith(("--unit=", "--description=", "Trailden", "\"$VENV"))
                and w not in ("inventory", "unpack", "of", "an", "export\"", "import:", "unpacking")]
    assert plain(mine) == plain(inventory)
    assert "--unit=\"${UNIT%.service}\"" in mine
    assert "unpack" in mine
    assert "--archive-from-stdin" in mine


@pytest.mark.skipif(os.geteuid() == 0, reason="checks the refusal for non-root users")
def test_the_script_is_root_only() -> None:
    env = {key: value for key, value in os.environ.items() if key != "TRAINING_CONF_DIR"}
    result = subprocess.run(["ops/import.sh", "strava", "1", "--dry-run"], cwd=ROOT,  # noqa: S607
                            capture_output=True, env=env, text=True, check=False)
    assert result.returncode == 2
    assert "as root" in result.stdout


def test_the_listing_has_a_part_without_names(box: Box) -> None:
    box.put("export_Zorbald_Quixley.zip", b"z" * 2_600_000)
    box.put("small.ZIP", b"z" * 200)
    result = box.run()
    assert result.returncode == 0, result.stderr
    safe, divider, names = result.stdout.partition("FILE NAMES BELOW")
    assert divider
    for marker in MARKERS:
        assert marker not in safe
    assert "export_Zorbald_Quixley.zip" in names
    assert "ops/import.sh strava 1 --dry-run" in result.stdout
    assert not box.calls()


@pytest.mark.parametrize("argument", [
    "../x.zip", "a/b.zip", "/etc/passwd", ".", "..", "", "-rf", "-x.zip", "missing.zip", "folder", "link.zip",
    "0", "5", "99999999999999999999", "name\nwith newline.zip", "Zorbald Quixley.zip",
])
def test_anything_but_a_plain_file_directly_in_the_inbox_is_refused(box: Box, argument: str) -> None:
    box.put("one.zip")
    (box.inbox / "folder").mkdir()
    (box.inbox / "link.zip").symlink_to(box.inbox / "one.zip")
    result = box.run("strava", argument, "--dry-run")
    assert result.returncode == 2, (result.stdout, result.stderr)
    assert not box.calls()
    assert not box.unpacked.exists()
    assert "Zorbald" not in result.stdout + result.stderr


@pytest.mark.parametrize("flags", [
    ["strava"], ["strava", "1", "--max-ratio"], ["strava", "1", "--dry-run", "--max-ratio", "0"],
    ["strava", "1", "--dry-run", "--memory-gb", "1000"], ["strava", "1", "--dry-run", "--unknown"],
    ["strava", "1", "--dry-run", "--real-import-before-the-merge"], ["fitbit", "1", "--dry-run"],
    ["--dry-run"], ["strava", "1", "--dry-run", "x"], ["strava", "1", "--dry-run", "--athlete-id"],
    ["strava", "1", "--dry-run", "--athlete-id", "0"], ["strava", "1", "--dry-run", "--athlete-id", "a; b"],
])
def test_usage_errors_change_nothing(box: Box, flags: list[str]) -> None:
    box.export()
    result = box.run(*flags)
    assert result.returncode == 2
    assert not box.calls()
    assert not box.unpacked.exists()


@pytest.mark.parametrize("source", ["strava", "garmin"])
def test_nothing_runs_without_a_mode(box: Box, source: str) -> None:
    box.export()
    result = box.run(source, "1")
    assert result.returncode == 2
    assert "a mode is needed" in result.stdout
    assert f"ops/import.sh {source} 1 --dry-run" in result.stdout
    assert "One export alone is never imported for real" in result.stdout
    assert not box.calls()
    assert not box.unpacked.exists()


@pytest.mark.parametrize("flags", [
    ["strava", "1", "--import-for-real"], ["garmin", "1", "--import-for-real"],
    ["strava", "1", "--real-import-before-the-merge"], ["garmin", "1", "--real-import-before-the-merge"],
    ["both", "--strava", "2", "--garmin", "1", "--real-import-before-the-merge"],
])
def test_one_export_alone_is_never_imported_for_real_and_the_old_switch_is_refused(box: Box,
                                                                                    flags: list[str]) -> None:
    """Importer part 4b (Ákos: both go in together): the single-export real mode is gone."""
    box.garmin()  # #1
    box.export()  # #2
    result = box.run(*flags)
    assert result.returncode == 2, result.stdout
    assert "one export alone is never imported for real: both go in together." in result.stdout
    assert "ops/import.sh both --strava NUMBER --garmin NUMBER --import-for-real" in result.stdout
    assert not box.sandbox.calls()
    assert not box.unpacked.exists()


@pytest.mark.parametrize("flags", [
    ["strava", "1", "--dry-run", "--compare", "2"],  # the compare is Garmin's
    ["garmin", "1", "--real-import-before-the-merge", "--compare", "2"],  # and the dry run's
    ["garmin", "1", "--dry-run", "--compare"], ["garmin", "1", "--dry-run", "--compare", "--keep"],
    ["garmin", "1", "--dry-run", "--compare", "2", "--compare", "2"],
])
def test_compare_usage_errors_change_nothing(box: Box, flags: list[str]) -> None:
    box.garmin()
    box.export()
    result = box.run(*flags)
    assert result.returncode == 2, result.stdout
    assert not box.calls()
    assert not box.unpacked.exists()


def test_compare_with_the_same_archive_is_refused(box: Box) -> None:
    box.garmin()
    result = box.run("garmin", "1", "--dry-run", "--compare", "1")
    assert result.returncode == 2
    assert "the same archive" in result.stdout
    assert not box.calls()


def test_the_garmin_dry_run_with_its_compare_unpacks_both_in_the_sandbox(box: Box) -> None:
    garmin = box.garmin()  # #1 (by name)
    strava = box.export()  # #2
    result = box.run("garmin", "1", "--dry-run", "--compare", "2")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stderr == ""
    first, second, web_call = box.calls()
    # Both unpackings in the same sandbox, the one the test above holds equal to the inventory's.
    for call, number in ((first, 1), (second, 2)):
        words = call.split()
        assert "--unit=trailden-import" in words
        assert f"--property=ReadWritePaths={box.unpacked}" in words
        assert " unpack --archive-from-stdin --into " in call
        assert call.endswith(f" --number {number}")
    found = re.search(r"import_garmin (\S+) --dry-run --number 1 --compare (\S+) --compare-number 2$",
                      web_call)
    assert found is not None, web_call
    stamps = [Path(found.group(1)), Path(found.group(2))]
    assert stamps[0] != stamps[1]
    for stamp in stamps:
        assert re.fullmatch(re.escape(str(box.unpacked)) + r"/\d{8}T\d{6}Z", str(stamp))
    assert (box.sandbox.fake / "web-folders").read_text().splitlines() == [f"there: {s.name}" for s in stamps]
    assert "TRAILDEN GARMIN IMPORT, DRY RUN" in result.stdout
    assert "everything from TRAILDEN GARMIN IMPORT on" in result.stdout
    # Both folders are gone afterwards, and the ZIPs' names were on no command line and in nothing printed.
    assert box.stamps() == []
    # Step 2 read both archives: its line names both; that they were removed is said once.
    assert re.search(r"^import, step 2 \(#1 and #2\): +ok$", result.stdout, re.MULTILINE), result.stdout
    assert result.stdout.count("The unpacked files were removed.") == 1
    for marker in [*MARKERS, "mailzz", f"{box.inbox}/"]:
        assert marker not in first + second + web_call, marker
        assert marker not in result.stdout + result.stderr, marker
    assert (box.sandbox.fake / "stdin").read_bytes() == os.fsencode(garmin) + os.fsencode(strava)


def test_a_failed_step_two_of_a_compare_names_both_archives_and_says_removed_once(box: Box) -> None:
    box.garmin()
    box.export()
    (box.sandbox.fake / "web-fails").touch()
    result = box.run("garmin", "1", "--dry-run", "--compare", "2")
    assert result.returncode == 1
    assert re.search(r"^import, step 2 \(#1 and #2\): +FAILED", result.stdout, re.MULTILINE), result.stdout
    assert result.stdout.count("The unpacked files were removed.") == 1
    assert box.stamps() == []


def test_a_garmin_dry_run_without_a_compare(box: Box) -> None:
    box.garmin()
    result = box.run("garmin", "1", "--dry-run", "--athlete-id", "3")
    assert result.returncode == 0, result.stdout
    _unpack_call, web_call = box.calls()
    assert re.search(r"import_garmin \S+ --dry-run --number 1 --athlete-id 3$", web_call), web_call
    assert box.stamps() == []


@pytest.mark.parametrize(("args", "said", "unpacked"), [
    (["garmin", "2", "--dry-run"], "archive #2: this looks like a Strava export", 1),
    (["strava", "1", "--dry-run"], "archive #1: this looks like a Garmin export", 1),
    (["garmin", "1", "--dry-run", "--compare", "1x"], "", 0),  # no such file: refused before anything
    (["garmin", "1", "--dry-run", "--compare", "3"], "archive #3: this looks like neither a Garmin nor a "
                                                     "Strava export", 2),
    (["garmin", "3", "--dry-run"], "archive #3: this looks like neither", 1),
])
def test_an_archive_of_the_wrong_kind_is_refused_right_after_unpacking(box: Box, args: list[str], said: str,
                                                                      unpacked: int) -> None:
    box.garmin()  # 1
    box.export("b_strava.zip")  # 2
    archives.FINE["headerless_csv"](box.inbox / "c_other_Zorbald.zip")  # 3
    result = box.run(*args)
    assert result.returncode == (4 if unpacked else 2), result.stdout
    assert said in result.stdout
    if unpacked:
        assert "Nothing was read." in result.stdout
    calls = box.calls()
    assert len(calls) == unpacked  # no step 2, and no second unpacking after a wrong first archive
    assert not any("trailden-web" in call for call in calls)
    assert box.stamps() == []  # what was unpacked is removed
    assert "Zorbald" not in result.stdout + result.stderr


def test_a_failed_second_unpacking_removes_the_first_folder_too(box: Box) -> None:
    box.garmin()
    box.export()
    (box.sandbox.fake / "unpack-fails-2").touch()
    result = box.run("garmin", "1", "--dry-run", "--compare", "2")
    assert result.returncode == 2
    assert "import, step 1 (#2)" in result.stdout
    assert len(box.calls()) == 2
    assert box.stamps() == []


# ------------------------------------------------------------------ a run


def test_a_dry_run_unpacks_in_the_sandbox_reads_as_the_app_user_and_cleans_up(box: Box) -> None:
    box.put("a_first.zip", b"PK")  # so that the export is #2 in the sorted list
    box.export()
    result = box.run("strava", "2", "--dry-run")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stderr == ""
    unpack_call, web_call = box.calls()
    assert "--unit=trailden-import" in unpack_call.split()
    assert " --description=Trailden import: unpacking an export " in unpack_call
    assert "--uid=568" in unpack_call.split()
    assert f"--property=ReadWritePaths={box.unpacked}" in unpack_call.split()
    assert " unpack --archive-from-stdin --into " in unpack_call
    assert unpack_call.endswith(" --number 2")
    # Step 2: the app user, the app's settings, the dry run of the folder step 1 made, which was there then.
    words = web_call.split()
    assert "--uid=568" in words
    assert "--setenv=DJANGO_SETTINGS_MODULE=trailden_web.settings" in words
    stamp = re.search(r"import_strava (\S+) --dry-run --number 2$", web_call)
    assert stamp is not None
    assert re.fullmatch(re.escape(str(box.unpacked)) + r"/\d{8}T\d{6}Z", stamp.group(1))
    assert (box.sandbox.fake / "web").read_text() == "folder there\n"
    assert "TRAILDEN STRAVA IMPORT, DRY RUN" in result.stdout
    # The folder is gone afterwards, and nothing is left beside it.
    assert box.stamps() == []
    assert [p.name for p in box.unpacked.iterdir()] == []
    assert "The unpacked files were removed." in result.stdout
    # The ZIP's name is on no command line and in nothing printed.
    for marker in [*MARKERS, f"{box.inbox}/"]:
        assert marker not in unpack_call + web_call, marker
        assert marker not in result.stdout + result.stderr, marker
    assert (box.sandbox.fake / "stdin").read_bytes() == os.fsencode(
        box.inbox / "export_Zorbald_Quixley_zorbald.quixley.zip")


def test_the_athlete_id_is_passed_on(box: Box) -> None:
    box.export()
    assert box.run("strava", "1", "--dry-run", "--athlete-id", "7").returncode == 0
    assert box.calls()[1].endswith(" --dry-run --number 1 --athlete-id 7")


# Step 2 as a command that is still reading when the script is stopped.
SLOW_WEB = r"""#!/bin/bash
echo "systemd-run $*" >>"$FAKE_STATE/calls"
while [[ $1 == --* ]]; do shift; done
if [[ $1 == */trailden-web ]]; then
    touch "$FAKE_STATE/web-started"
    sleep 30
    exit 0
fi
"$@" <&0
"""


def test_a_stop_during_step_two_keeps_the_folder_and_says_where(box: Box) -> None:
    box.export()
    write_script(box.sandbox.bin / "systemd-run", SLOW_WEB)
    process = subprocess.Popen([str(OPS / "import.sh"), "strava", "1", "--dry-run"],  # noqa: S603
                               env=box.sandbox.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, start_new_session=True)
    try:
        deadline = time.monotonic() + 60
        while not (box.sandbox.fake / "web-started").exists():
            assert time.monotonic() < deadline, "step 2 never started"
            time.sleep(0.05)
        os.killpg(process.pid, signal.SIGINT)  # Ctrl-C: the terminal sends it to the whole group
        out, _ = process.communicate(timeout=30)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
    assert process.returncode == 130
    [stamp] = box.stamps()
    assert f"the unpacked files are in {stamp}: delete them when it has ended" in out


def test_a_stop_during_step_two_of_a_compare_names_both_folders(box: Box) -> None:
    box.garmin()
    box.export()
    write_script(box.sandbox.bin / "systemd-run", SLOW_WEB)
    process = subprocess.Popen([str(OPS / "import.sh"), "garmin", "1", "--dry-run", "--compare", "2"],  # noqa: S603
                               env=box.sandbox.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, start_new_session=True)
    try:
        deadline = time.monotonic() + 60
        while not (box.sandbox.fake / "web-started").exists():
            assert time.monotonic() < deadline, "step 2 never started"
            time.sleep(0.05)
        os.killpg(process.pid, signal.SIGINT)
        out, _ = process.communicate(timeout=30)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
    assert process.returncode == 130
    first, second = box.stamps()
    assert f"the unpacked files are in {first} and {second}: delete them when it has ended: " \
           f"rm -r {first} {second}" in out


# A clock that always says the same second: the second folder's name is taken, so the script waits in
# new_target (sleep 1, look again) between the two unpackings, where the test stops it.
FROZEN_DATE = r"""#!/bin/bash
if [[ $* == "-u +%Y%m%dT%H%M%SZ" ]]; then
    echo x >>"$FAKE_STATE/stamps"
    echo 20990101T000000Z
    exit 0
fi
exec /usr/bin/date "$@"
"""


@pytest.mark.parametrize("keep", [False, True])
@pytest.mark.parametrize("args", [["both", "--strava", "2", "--garmin", "1", "--dry-run"],
                                  ["garmin", "1", "--dry-run", "--compare", "2"]])
def test_a_stop_between_the_two_unpackings_removes_the_first_folder(box: Box, args: list[str],
                                                                    keep: bool) -> None:
    """Review of part 4a, C8: a Ctrl-C after the first archive is unpacked and before the second one's
    unpacking starts (its kind checked, the second folder's name picked) removes the first folder, or says
    where it is with --keep, as every other exit does."""
    box.garmin()
    box.export()
    write_script(box.sandbox.bin / "date", FROZEN_DATE)
    process = subprocess.Popen([str(OPS / "import.sh"), *args, *(["--keep"] if keep else [])],  # noqa: S603
                               env=box.sandbox.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, start_new_session=True)
    stamps = box.sandbox.fake / "stamps"
    try:
        deadline = time.monotonic() + 60
        while not (stamps.exists() and len(stamps.read_text().splitlines()) >= 2):
            assert time.monotonic() < deadline, "the second folder's name was never picked"
            assert process.poll() is None, process.communicate()
            time.sleep(0.05)
        # Ctrl-C: the terminal sends it to the whole group. Bash itself misses one now and then, when it comes
        # in the moment a $(command) starts (5 of 150 in a script of three lines). Pressed again, as he would.
        for _ in range(10):
            os.killpg(process.pid, signal.SIGINT)
            try:
                out, _ = process.communicate(timeout=6)
                break
            except subprocess.TimeoutExpired:
                continue
        else:
            pytest.fail("ten Ctrl-C and still running")
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
    assert process.returncode == 130, out
    assert "import: stopped." in out
    assert len(box.calls()) == 1  # one unpacking, no second one, no step 2
    if keep:
        [stamp] = box.stamps()
        assert f"The unpacked files are kept in {stamp}" in out
    else:
        assert box.stamps() == []
        assert "The unpacked files were removed." in out


def test_keep_keeps_the_unpacked_files_and_says_where(box: Box) -> None:
    box.export()
    result = box.run("strava", "1", "--dry-run", "--keep")
    assert result.returncode == 0, result.stdout
    [stamp] = box.stamps()
    assert (stamp / "activities.csv").is_file()
    assert f"kept in {stamp}" in result.stdout


def test_a_refused_unpacking_says_so_in_fixed_words_and_reads_nothing(box: Box) -> None:
    archives.HOSTILE["traversal"](box.inbox / "evil_Zorbald.zip")
    result = box.run("strava", "1", "--dry-run")
    assert result.returncode == 2
    assert '"error": "path_traversal"' in result.stdout
    assert "FAILED" in result.stdout
    assert len(box.calls()) == 1  # no step 2
    assert [p.name for p in box.unpacked.iterdir()] == []
    assert "Zorbald" not in result.stdout + result.stderr


def test_a_failed_step_two_is_a_failure_and_still_cleans_up(box: Box) -> None:
    box.export()
    (box.sandbox.fake / "web-fails").touch()
    result = box.run("strava", "1", "--dry-run")
    assert result.returncode == 1
    assert "import, step 2 (#1)" in result.stdout
    assert "FAILED" in result.stdout
    assert box.stamps() == []


def test_one_at_a_time_and_never_beside_an_inventory(box: Box) -> None:
    box.export()
    holder = hold_lock_file(box.sandbox.locks / "trailden-inventory.lock")  # the inventory's own lock
    try:
        result = box.run("strava", "1", "--dry-run")
    finally:
        stop_holder(holder)
    assert result.returncode == 75
    assert not box.calls()
    for unit in ("trailden-inventory.service", "trailden-import.service"):
        box.sandbox.switch(f"active-{unit}")
        result = box.run("strava", "1", "--dry-run")
        assert result.returncode == 75, unit
        assert not box.calls()
        (box.sandbox.fake / f"active-{unit}").unlink()


def test_stale_partial_folders_are_cleaned_but_nothing_else(box: Box) -> None:
    box.export()
    (box.unpacked / ".partial-abc123").mkdir(parents=True)
    keep = box.unpacked / "20260101T000000Z"
    keep.mkdir()
    (keep / "mine.txt").write_text("an earlier run")
    assert box.run("strava", "1", "--dry-run").returncode == 0
    names = sorted(path.name for path in box.unpacked.iterdir())
    assert names == ["20260101T000000Z"]
    assert (keep / "mine.txt").read_text() == "an earlier run"


# ------------------------------------------------------------------ both exports together (importer part 4a)


@pytest.mark.parametrize("flags", [
    ["both", "--dry-run"], ["both", "--strava", "2", "--dry-run"], ["both", "--garmin", "1", "--dry-run"],
    ["both", "1", "--strava", "2", "--garmin", "1", "--dry-run"],  # a number without its name
    ["both", "--strava", "2", "--garmin", "1", "--dry-run", "--compare", "2"],
    ["both", "--strava", "--garmin", "1", "--dry-run"], ["both", "--strava", "2", "--garmin"],
    ["both", "--strava", "2", "--strava", "2", "--garmin", "1", "--dry-run"],
    ["both", "--strava", "2", "--garmin", "1", "--garmin", "1", "--dry-run"],
    ["strava", "1", "--dry-run", "--strava", "2"], ["garmin", "1", "--dry-run", "--garmin", "1"],
    ["garmin", "1", "--dry-run", "--strava", "2"],
])
def test_both_usage_errors_change_nothing(box: Box, flags: list[str]) -> None:
    box.garmin()
    box.export()
    result = box.run(*flags)
    assert result.returncode == 2, result.stdout
    assert not box.calls()
    assert not box.unpacked.exists()


def test_both_needs_a_mode(box: Box) -> None:
    box.garmin()  # #1
    box.export()  # #2
    result = box.run("both", "--strava", "2", "--garmin", "1")
    assert result.returncode == 2, result.stdout
    assert "both exports together needs a mode" in result.stdout
    assert "ops/import.sh both --strava 2 --garmin 1 --dry-run" in result.stdout
    assert "ops/import.sh both --strava 2 --garmin 1 --import-for-real" in result.stdout
    assert not box.sandbox.calls()
    assert not box.unpacked.exists()


# ------------------------------------------------------------------ the real import of both (part 4b)

# Stand-ins for the two PostgreSQL programs the real ops/backup.sh runs (as the app user): a dump of made-up
# bytes (another one each time), read back as whole. "dump-fails" in $FAKE_STATE makes the dump fail.
PG_DUMP = r"""#!/bin/bash
echo "pg_dump" >>"$FAKE_STATE/calls"
[[ -e $FAKE_STATE/dump-fails ]] && exit 1
count=$(( $(cat "$FAKE_STATE/dumps" 2>/dev/null || echo 0) + 1 ))
echo "$count" >"$FAKE_STATE/dumps"
echo "a made-up dump, number $count"
"""
PG_RESTORE = r"""#!/bin/bash
echo "pg_restore" >>"$FAKE_STATE/calls"
exit 0
"""
REAL = ["both", "--strava", "2", "--garmin", "1", "--import-for-real"]
PRE_IMPORT = r"trailden-\d{8}T\d{6}Z-pre-import\.dump"


@pytest.fixture
def real_box(box: Box) -> Box:
    """The inbox with Garmin's export (#1) and Strava's (#2), and the stand-ins the backup needs."""
    box.garmin()
    box.export()
    write_script(box.sandbox.bin / "pg_dump", PG_DUMP)
    write_script(box.sandbox.bin / "pg_restore", PG_RESTORE)
    return box


def manifest(box: Box) -> list[str]:
    path = box.sandbox.state / "backups"
    return path.read_text().splitlines() if path.exists() else []


@pytest.mark.parametrize("flags", [
    [*REAL, "--dry-run"], [*REAL, "--wait-minutes"], [*REAL, "--wait-minutes", "0"],
    [*REAL, "--wait-minutes", "10", "--wait-minutes", "10"], [*REAL, "--wait-minutes", "99999"],
    [*REAL, "--compare", "2"], ["both", "--strava", "2", "--import-for-real"],
    ["both", "--strava", "2", "--garmin", "1", "--dry-run", "--wait-minutes", "10"],
    ["both", "2", "--garmin", "1", "--import-for-real"],
])
def test_the_real_imports_usage_errors_change_nothing(real_box: Box, flags: list[str]) -> None:
    result = real_box.run(*flags)
    assert result.returncode == 2, result.stdout
    assert not real_box.sandbox.calls()
    assert not real_box.unpacked.exists()
    assert manifest(real_box) == []


def test_the_real_import_unpacks_both_backs_up_the_database_then_imports_and_waits(real_box: Box) -> None:
    box = real_box
    result = box.run(*REAL, "--athlete-id", "3")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stderr == ""
    # The order: Strava's unpacking, Garmin's, the dump (read back), and only then the import.
    calls = [call for call in box.sandbox.calls() if not call.startswith("systemctl")]
    assert [call.split()[0] for call in calls] == ["systemd-run", "systemd-run", "pg_dump", "pg_restore",
                                                   "systemd-run"]
    web_call = calls[-1]
    assert "--unit=trailden-import-both" in web_call.split()  # a second one can't start while it runs
    found = re.search(r"import_both --strava (\S+) --garmin (\S+) --import-for-real --strava-number 2 "
                      r"--garmin-number 1 --wait-minutes 60 --athlete-id 3$", web_call)
    assert found is not None, web_call
    assert (box.sandbox.fake / "web-folders").read_text().splitlines() == [
        f"there: {Path(found.group(1)).name}", f"there: {Path(found.group(2)).name}"]
    out = result.stdout
    steps = [line for line in out.splitlines() if line.startswith("Step ")]
    assert [line[:12] for line in steps] == ["Step 1 of 3:", "Step 1 of 3:", "Step 2 of 3:", "Step 3 of 3:"]
    assert re.search(r"^backup \(pre-import, 1 MB, 1 kept\): +ok$", out, re.MULTILINE), out
    assert re.search(r"^import, step 2 \(the backup\): +ok$", out, re.MULTILINE), out
    assert re.search(r"^import, step 3 \(#2 and #1\): +ok$", out, re.MULTILINE), out
    assert out.index("import, step 2 (the backup)") < out.index("TRAILDEN BOTH IMPORTS, REAL")
    assert "everything from TRAILDEN BOTH IMPORTS on" in out
    # The dump is one backup.sh made: in the folder, in the manifest (so restore.sh takes it), named.
    [line] = manifest(box)
    name, _, _, kind, _ = line.split()
    assert re.fullmatch(PRE_IMPORT, name)
    assert kind == "pre-import"
    assert (box.sandbox.backups / name).read_text() == "a made-up dump, number 1\n"
    assert f"The database as it was before this import is the dump {name}" in out
    assert "kind=pre-import" in (box.sandbox.state / "backup-result").read_text().splitlines()
    assert not list(box.sandbox.locks.glob("import-backup.*"))
    assert box.stamps() == []
    assert out.count("The unpacked files were removed.") == 1
    for marker in [*MARKERS, "mailzz", f"{box.inbox}/"]:
        assert marker not in out + result.stderr + "".join(calls), marker

    # Run again (the web command then writes nothing: tested with it): another dump first, the same steps.
    time.sleep(1.1)  # the dump's name is its second
    again = box.run(*REAL, "--wait-minutes", "5")
    assert again.returncode == 0, again.stdout
    assert box.sandbox.calls()[-1].endswith(" --wait-minutes 5")
    names = [line.split()[0] for line in manifest(box)]
    assert len(set(names)) == 2
    assert all(re.fullmatch(PRE_IMPORT, name) for name in names)
    assert re.search(r"^backup \(pre-import, 1 MB, 2 kept\): +ok$", again.stdout, re.MULTILINE)


def test_a_failed_backup_stops_the_real_import_before_anything_is_imported(real_box: Box) -> None:
    box = real_box
    box.sandbox.switch("dump-fails")
    result = box.run(*REAL)
    assert result.returncode == 1, result.stdout
    assert re.search(r"^backup: +FAILED: pg_dump didn't finish", result.stdout, re.MULTILINE), result.stdout
    assert re.search(r"^import, step 2 \(the backup\): +FAILED: no backup, no import\. Nothing was "
                     r"imported\.", result.stdout, re.MULTILINE), result.stdout
    assert "run it again: ops/import.sh both --strava 2 --garmin 1 --import-for-real" in result.stdout
    assert not any("trailden-web" in call for call in box.sandbox.calls())  # the import never started
    assert "Step 3" not in result.stdout
    assert manifest(box) == []
    assert box.stamps() == []
    assert "The unpacked files were removed." in result.stdout
    assert not list(box.sandbox.locks.glob("import-backup.*"))


def test_a_real_import_that_fails_says_what_stays_and_names_the_dump(real_box: Box) -> None:
    box = real_box
    box.sandbox.switch("web-fails")
    result = box.run(*REAL)
    assert result.returncode == 1
    assert re.search(r"^import, step 3 \(#2 and #1\): +FAILED: exit 1\.", result.stdout, re.MULTILINE)
    assert "running it again goes on from there (it stores nothing twice): ops/import.sh both --strava 2 " \
           "--garmin 1 --import-for-real" in result.stdout
    [line] = manifest(box)
    assert f"The database as it was before this import is the dump {line.split()[0]}" in result.stdout
    assert box.stamps() == []


# The lines that name the way back (final check 3, S1): step 2 names this run's dump; the end names it again,
# and, when an older pre-import dump is kept, that one too (the rotation keeps the oldest).
STEP_TWO_DUMP = re.compile(rf"^The dump of the database as it was before this run: ({PRE_IMPORT})$",
                           re.MULTILINE)
ONE_WAY_BACK = re.compile(rf"^The database as it was before this import is the dump ({PRE_IMPORT})$",
                          re.MULTILINE)
THIS_RUNS_DUMP = re.compile(
    rf"^This run's own dump \(the database as it was before this run\): ({PRE_IMPORT})$", re.MULTILINE)
OLDEST_DUMP = re.compile(rf"^The oldest dump kept from before an import: ({PRE_IMPORT})$", re.MULTILINE)
EARLIER_RUN = ("If an earlier run began this import (it failed, was stopped or was refused), that oldest "
               "dump is the way back to before the import.")


def way_back(out: str) -> str:
    """The dump the end names as the database as it was before the import."""
    found = OLDEST_DUMP.search(out) or ONE_WAY_BACK.search(out)
    assert found is not None, out
    return found.group(1)


@pytest.mark.parametrize(("runs", "failing"), [(5, 2), (3, 1)])
def test_the_way_back_stays_the_first_pre_import_dump_over_reruns(real_box: Box, runs: int,
                                                                   failing: int) -> None:
    """Final check 3, S1: review 3's Q2 (five real runs, the second one failing in step 3) and its F7 (a run
    that fails, then a rerun that exits 0, then another rerun). Every run takes a dump of its own; the end
    names the first dump as the way back every time, and the rotation never deletes it (it keeps the newest 3
    and the oldest)."""
    box = real_box
    first = ""
    for run in range(1, runs + 1):
        box.sandbox.switch("web-fails", run == failing)
        result = box.run(*REAL)
        out = result.stdout
        assert result.returncode == (1 if run == failing else 0), out
        step_two = STEP_TWO_DUMP.search(out)
        assert step_two is not None, out
        this = step_two.group(1)
        names = [line.split()[0] for line in manifest(box)]
        if run == 1:
            first = this
            assert ONE_WAY_BACK.search(out).group(1) == first  # type: ignore[union-attr]
            assert not OLDEST_DUMP.search(out)
            assert EARLIER_RUN not in out
        else:
            assert this != first
            assert THIS_RUNS_DUMP.search(out).group(1) == this  # type: ignore[union-attr]
            assert not ONE_WAY_BACK.search(out)
            assert EARLIER_RUN in out
        assert way_back(out) == first, run
        assert first in names, run
        assert (box.sandbox.backups / first).is_file(), run
        assert len(names) <= 4
        time.sleep(1.1)  # the dump's name is its second


def test_the_oldest_pre_import_dump_can_be_deleted_by_hand(real_box: Box) -> None:
    """The oldest pre-import dump is never rotated away. Deleted by hand, the next backup drops its line from
    the manifest, and the oldest one left is the one kept from then on (and named at the end)."""
    box = real_box
    dumps = []
    for _ in range(2):
        result = box.run(*REAL)
        assert result.returncode == 0, result.stdout
        dumps.append(STEP_TWO_DUMP.search(result.stdout).group(1))  # type: ignore[union-attr]
        time.sleep(1.1)
    (box.sandbox.backups / dumps[0]).unlink()  # by hand
    result = box.run(*REAL)
    assert result.returncode == 0, result.stdout
    names = [line.split()[0] for line in manifest(box)]
    assert dumps[0] not in names
    assert dumps[1] in names
    assert way_back(result.stdout) == dumps[1]


def test_no_import_starts_while_an_import_of_both_still_runs(real_box: Box) -> None:
    box = real_box
    box.sandbox.switch("active-trailden-import-both.service")
    for args in (REAL, ["both", "--strava", "2", "--garmin", "1", "--dry-run"], ["strava", "2", "--dry-run"]):
        result = box.run(*args)
        assert result.returncode == 75, args
        assert "an import of both exports is still running" in result.stdout
        assert "ops/manage.sh merge_audit" in result.stdout
        assert not box.calls()
    assert manifest(box) == []


def test_a_wrong_kind_stops_the_real_import_before_the_backup(real_box: Box) -> None:
    result = real_box.run("both", "--strava", "1", "--garmin", "2", "--import-for-real")  # mixed up
    assert result.returncode == 4, result.stdout
    assert "archive #1: this looks like a Garmin export" in result.stdout
    assert not any(call.startswith("pg_dump") for call in real_box.sandbox.calls())
    assert manifest(real_box) == []
    assert real_box.stamps() == []


def test_a_stop_during_the_real_import_says_it_goes_on_and_where_its_check_is(real_box: Box) -> None:
    box = real_box
    write_script(box.sandbox.bin / "systemd-run", SLOW_WEB)
    process = subprocess.Popen([str(OPS / "import.sh"), *REAL],  # noqa: S603
                               env=box.sandbox.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, start_new_session=True)
    try:
        deadline = time.monotonic() + 60
        while not (box.sandbox.fake / "web-started").exists():
            assert time.monotonic() < deadline, "step 3 never started"
            assert process.poll() is None, process.communicate()
            time.sleep(0.05)
        os.killpg(process.pid, signal.SIGINT)
        out, _ = process.communicate(timeout=30)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
    assert process.returncode == 130
    first, second = box.stamps()
    assert "THE IMPORT GOES ON without this terminal (the unit trailden-import-both)" in out
    assert f"rm -r {first} {second}" in out
    assert "Its check, when it has ended: ops/manage.sh merge_audit" in out


# ------------------------------------------------------------------ the nights of a ResMed card


CARD = ["card", "3", "--import-for-real"]


def test_the_dry_run_of_a_card(real_box: Box) -> None:
    box = real_box
    card = box.card()  # 3
    result = box.run("card", "3", "--dry-run", "--athlete-id", "3")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stderr == ""
    unpack_call, web_call = box.calls()
    # The same sandbox as every other archive's (the first test holds it equal to the inventory's).
    assert "--unit=trailden-import" in unpack_call.split()
    assert f"--property=ReadWritePaths={box.unpacked}" in unpack_call.split()
    assert unpack_call.endswith(" --number 3")
    assert re.search(r"--unit=trailden-import-card .* import_card \S+ --dry-run --number 3 --athlete-id 3$",
                     web_call), web_call
    assert (box.sandbox.fake / "web").read_text() == "folder there\n"
    assert "Step 2 of 2: reading it as the app user (--dry-run)" in result.stdout
    assert "everything from TRAILDEN CARD IMPORT on" in result.stdout
    assert manifest(box) == []
    assert box.stamps() == []
    for marker in [*MARKERS, f"{box.inbox}/"]:
        assert marker not in unpack_call + web_call + result.stdout, marker
    assert (box.sandbox.fake / "stdin").read_bytes() == os.fsencode(card)


def test_the_real_import_of_a_card_backs_up_first_and_names_this_runs_dump(real_box: Box) -> None:
    box = real_box
    box.card()
    assert box.run(*REAL).returncode == 0  # both exports went in before: their dump is the oldest one kept
    [first] = [line.split()[0] for line in manifest(box)]
    before = len(box.sandbox.calls())
    time.sleep(1.1)  # the dump's name is its second
    result = box.run(*CARD)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = [call for call in box.sandbox.calls()[before:] if not call.startswith("systemctl")]
    assert [call.split()[0] for call in calls] == ["systemd-run", "pg_dump", "pg_restore", "systemd-run"]
    assert re.search(r"--unit=trailden-import-card .* import_card \S+ --import-for-real --number 3$",
                     calls[-1])
    out = result.stdout
    steps = [line[:12] for line in out.splitlines() if line.startswith("Step ")]
    assert steps == ["Step 1 of 3:", "Step 2 of 3:", "Step 3 of 3:"]
    assert "storing the nights" in out
    assert "TRAILDEN CARD IMPORT, REAL" in out
    # The way back is this run's dump, never the one from before the exports: that would undo them too.
    assert way_back(out) != first
    assert way_back(out) == [line.split()[0] for line in manifest(box)][-1]
    assert first not in out
    assert box.stamps() == []


def test_a_card_import_that_fails_says_nothing_was_imported(real_box: Box) -> None:
    box = real_box
    box.card()
    box.sandbox.switch("web-fails")
    result = box.run(*CARD)
    assert result.returncode == 1
    assert re.search(r"^import, step 3 \(#3\): +FAILED: exit 1\.", result.stdout, re.MULTILINE)
    assert "Nothing was imported: the nights go in all together or not at all. To run it again: " \
           "ops/import.sh card 3 --import-for-real\n" in result.stdout
    assert "what was stored stays" not in result.stdout
    box.sandbox.switch("dump-fails")
    calls = len(box.calls())
    result = box.run(*CARD)
    assert result.returncode == 1
    assert "no backup, no import. Nothing was imported." in result.stdout
    assert len(box.calls()) == calls + 1  # the unpacking only
    assert box.stamps() == []


@pytest.mark.parametrize(("args", "said"), [
    (["card", "1", "--dry-run"], "archive #1: this looks like a Garmin export"),
    (["card", "2", "--import-for-real"], "archive #2: this looks like a Strava export"),
    (["card", "4", "--dry-run"], "archive #4: this doesn't look like the card of a ResMed machine"),
    (["strava", "3", "--dry-run"], "archive #3: this looks like the card of a ResMed machine"),
    (["both", "--strava", "3", "--garmin", "1", "--import-for-real"],
     "archive #3: this looks like the card of a ResMed machine"),
])
def test_a_card_and_an_export_are_never_taken_for_each_other(real_box: Box, args: list[str],
                                                             said: str) -> None:
    box = real_box
    box.card()
    archives.FINE["headerless_csv"](box.inbox / "x_other_Zorbald.zip")  # 4
    result = box.run(*args)
    assert result.returncode == 4, result.stdout
    assert f"import: {said}. Nothing was read." in result.stdout
    assert len(box.calls()) == 1
    assert manifest(box) == []
    assert box.stamps() == []


@pytest.mark.parametrize("flags", [
    ["card", "--dry-run"], ["card", "3", "--dry-run", "--import-for-real"], ["card", "3", "--dry-run", "x"],
    ["card", "3", "--dry-run", "--compare", "2"], [*CARD, "--wait-minutes", "10"],
    ["card", "3", "--dry-run", "--strava", "2"], ["card", "3", "--real-import-before-the-merge"],
])
def test_a_cards_usage_errors_change_nothing(real_box: Box, flags: list[str]) -> None:
    real_box.card()
    result = real_box.run(*flags)
    assert result.returncode == 2, result.stdout
    assert "Usage:" in result.stdout
    assert not real_box.sandbox.calls()
    assert not real_box.unpacked.exists()


def test_a_card_needs_a_mode_and_waits_for_no_other_import(real_box: Box) -> None:
    box = real_box
    box.card()
    result = box.run("card", "3")
    assert result.returncode == 2
    assert "ops/import.sh card 3 --dry-run" in result.stdout
    assert "ops/import.sh card 3 --import-for-real" in result.stdout
    for unit, said in (("both", "an import of both exports is still running"),
                       ("card", "an import of a card is still running")):
        box.sandbox.switch(f"active-trailden-import-{unit}.service")
        for args in (CARD, ["strava", "2", "--dry-run"]):
            result = box.run(*args)
            assert result.returncode == 75, args
            assert said in result.stdout
        box.sandbox.switch(f"active-trailden-import-{unit}.service", False)
    assert not box.calls()


@pytest.mark.parametrize("mode", ["--dry-run", "--import-for-real"])
def test_a_hang_up_while_a_card_is_read_leaves_its_folder_and_says_so(real_box: Box, mode: str) -> None:
    box = real_box
    box.card()
    write_script(box.sandbox.bin / "systemd-run", SLOW_WEB)
    process = subprocess.Popen([str(OPS / "import.sh"), "card", "3", mode],  # noqa: S603
                               env=box.sandbox.env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, start_new_session=True)
    try:
        deadline = time.monotonic() + 60
        while not (box.sandbox.fake / "web-started").exists():
            assert time.monotonic() < deadline, "the last step never started"
            assert process.poll() is None, process.communicate()
            time.sleep(0.05)
        os.killpg(process.pid, signal.SIGINT)
        out, _ = process.communicate(timeout=30)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
    assert process.returncode == 130
    [stamp] = box.stamps()
    assert f"rm -r {stamp}\n" in out
    assert "merge_audit" not in out
    if mode == "--import-for-real":
        assert "THE IMPORT GOES ON without this terminal (the unit trailden-import-card)" in out
        assert "ops/import.sh card 3 --dry-run (after a whole import no night is new)" in out


@pytest.mark.parametrize("names", [("1", "1"), ("a_garmin_zorbald.quixley@mailzz.example.zip", "1")])
def test_both_with_the_same_archive_twice_is_refused(box: Box, names: tuple[str, str]) -> None:
    box.garmin()
    box.export()
    result = box.run("both", "--strava", names[0], "--garmin", names[1], "--dry-run")
    assert result.returncode == 2
    assert "--strava and --garmin name the same archive (#1)" in result.stdout
    assert not box.calls()
    assert "Zorbald" not in result.stdout + result.stderr


@pytest.mark.parametrize(("args", "said", "unpacked"), [
    (["--strava", "1", "--garmin", "2"], "archive #1: this looks like a Garmin export", 1),  # mixed up
    (["--strava", "2", "--garmin", "3"], "archive #3: this looks like neither a Garmin nor a Strava", 2),
    (["--strava", "3", "--garmin", "1"], "archive #3: this looks like neither", 1),
])
def test_both_refuses_an_archive_of_the_wrong_kind_right_after_unpacking(box: Box, args: list[str], said: str,
                                                                          unpacked: int) -> None:
    box.garmin()  # 1
    box.export("b_strava.zip")  # 2
    archives.FINE["headerless_csv"](box.inbox / "c_other_Zorbald.zip")  # 3
    result = box.run("both", *args, "--dry-run")
    assert result.returncode == 4, result.stdout
    assert said in result.stdout
    assert "Nothing was read." in result.stdout
    calls = box.calls()
    assert len(calls) == unpacked  # Strava's first: a wrong one stops before Garmin's is unpacked
    assert not any("trailden-web" in call for call in calls)
    assert box.stamps() == []
    assert "Zorbald" not in result.stdout + result.stderr


def test_both_unpacks_stravas_then_garmins_and_reads_them_together(box: Box) -> None:
    garmin = box.garmin()  # #1 (by name)
    strava = box.export()  # #2
    result = box.run("both", "--garmin", "1", "--strava", "2", "--dry-run", "--athlete-id", "3")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stderr == ""
    first, second, web_call = box.calls()
    for call, number in ((first, 2), (second, 1)):  # Strava's first, whatever the order of the flags
        words = call.split()
        assert "--unit=trailden-import" in words
        assert f"--property=ReadWritePaths={box.unpacked}" in words
        assert " unpack --archive-from-stdin --into " in call
        assert call.endswith(f" --number {number}")
    found = re.search(r"import_both --strava (\S+) --garmin (\S+) --dry-run --strava-number 2 "
                      r"--garmin-number 1 --athlete-id 3$", web_call)
    assert found is not None, web_call
    stamps = [Path(found.group(1)), Path(found.group(2))]
    assert stamps[0] != stamps[1]
    for stamp in stamps:
        assert re.fullmatch(re.escape(str(box.unpacked)) + r"/\d{8}T\d{6}Z", str(stamp))
    assert (box.sandbox.fake / "web-folders").read_text().splitlines() == [f"there: {s.name}" for s in stamps]
    assert "Step 2 of 2: reading it as the app user (--dry-run)" in result.stdout
    assert "everything from TRAILDEN BOTH IMPORTS on" in result.stdout
    assert box.stamps() == []
    # Step 2 read both archives: its line names both (Strava's first, as unpacked); "removed" is said once.
    assert re.search(r"^import, step 2 \(#2 and #1\): +ok$", result.stdout, re.MULTILINE), result.stdout
    assert result.stdout.count("The unpacked files were removed.") == 1
    for marker in [*MARKERS, "mailzz", f"{box.inbox}/"]:
        assert marker not in first + second + web_call, marker
        assert marker not in result.stdout + result.stderr, marker
    assert (box.sandbox.fake / "stdin").read_bytes() == os.fsencode(strava) + os.fsencode(garmin)


@pytest.mark.parametrize(("args", "again"), [
    (["both", "--strava", "2", "--garmin", "1", "--dry-run"],
     "ops/import.sh both --strava 2 --garmin 1 --dry-run"),
    (["garmin", "1", "--dry-run", "--compare", "2"], "ops/import.sh garmin 1 --dry-run --compare 2"),
])
def test_a_failed_unpacking_says_how_to_run_it_again(box: Box, args: list[str], again: str) -> None:
    box.garmin()
    box.export()
    (box.sandbox.fake / "unpack-fails-1").touch()
    result = box.run(*args)
    assert result.returncode == 2
    assert f"for example: {again} --max-total-gb 200" in result.stdout
    assert box.stamps() == []


# ------------------------------------------------------------------ a dropped ssh session (final check 3, S3)

# A stand-in for systemd-run whose unpacking is slow. The unit runs in a session of its own, so it goes on
# when systemd-run itself is ended by the hang-up (systemd-run(1) on this box says nothing of how --wait
# handles a signal; review 3 recalled that its wait handles only INT and TERM). Only the script's own
# "systemctl stop" ends it then (the sandbox's systemctl stops a unit by the pid this one notes, as
# ops_helpers.SYSTEMD_RUN_UNITS does).
SLOW_UNPACK_UNIT = r"""#!/bin/bash
echo "systemd-run $*" >>"$FAKE_STATE/calls"
# The unpackings before the one numbered in $FAKE_STATE/slow-at (1 without it) run at once, as
# SYSTEMD_RUN's do.
count=$(( $(cat "$FAKE_STATE/unpacks" 2>/dev/null || echo 0) + 1 ))
echo "$count" >"$FAKE_STATE/unpacks"
if (( count < $(cat "$FAKE_STATE/slow-at" 2>/dev/null || echo 1) )); then
    while [[ $1 == --* ]]; do shift; done
    exec "$@"
fi
unit="" into="" previous=""
for word in "$@"; do
    [[ $word == --unit=* ]] && unit=${word#--unit=}
    [[ $previous == --into ]] && into=$word
    previous=$word
done
record=$FAKE_STATE/unit-$unit.service
setsid --fork bash -c \
    'echo $$ >"$1.pid"; mkdir -p "$2"; touch "$2/partly-unpacked" "$3/unpacking"; exec sleep 30' \
    _ "$record" "$into" "$FAKE_STATE"
until [[ -s $record.pid ]]; do sleep 0.02; done
while [[ -s $record.pid ]] && kill -0 "$(<"$record.pid")" 2>/dev/null; do sleep 0.05; done
exit 1
"""
# A stand-in for pg_dump that takes a while (step 2, the backup).
SLOW_PG_DUMP = r"""#!/bin/bash
echo "pg_dump" >>"$FAKE_STATE/calls"
touch "$FAKE_STATE/dumping"
sleep 3
echo "a made-up dump"
"""


def stop_the_run(box: Box, args: list[str], ready: Path, sig: signal.Signals, *,
                 terminal_gone: bool = False) -> tuple[int, str]:
    """import.sh ARGS until the file READY is there, then SIG to its whole process group, as the terminal
    sends it. With ``terminal_gone`` its output is a terminal (a pty) that is hung up before the signal:
    every print after that fails (EIO), as after a dropped ssh session. Returns the exit code and what it
    printed."""
    command = [str(OPS / "import.sh"), *args]
    said = b""
    if terminal_gone:
        master, slave = os.openpty()
        process = subprocess.Popen(command, env=box.sandbox.env(), stdin=subprocess.DEVNULL, stdout=slave,  # noqa: S603
                                   stderr=slave, start_new_session=True)
        os.close(slave)
        os.set_blocking(master, False)
    else:
        process = subprocess.Popen(command, env=box.sandbox.env(), stdout=subprocess.PIPE,  # noqa: S603
                                   stderr=subprocess.PIPE, start_new_session=True)
    try:
        deadline = time.monotonic() + 60
        while not ready.exists():
            assert time.monotonic() < deadline, "the moment never came"
            assert process.poll() is None, said
            if terminal_gone:
                with contextlib.suppress(BlockingIOError):
                    said += os.read(master, 65536)  # keep the terminal's buffer from filling up
            time.sleep(0.05)
        if terminal_gone:
            os.close(master)  # the terminal goes away first
            os.killpg(process.pid, sig)
            process.wait(timeout=30)
        else:
            os.killpg(process.pid, sig)
            out, _ = process.communicate(timeout=30)
            said = out
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
    return process.returncode, said.decode()


def stop_left_units(box: Box) -> None:
    """A unit of the slow stand-in that is still running (the old script left it): stopped, so that no test
    leaves one."""
    for record in box.sandbox.fake.glob("unit-*.pid"):
        with contextlib.suppress(ValueError, ProcessLookupError):
            os.killpg(int(record.read_text()), signal.SIGKILL)


# The frozen clock of above, and a note once the second folder's name was picked: the moment of the stop.
FROZEN_DATE_NOTED = FROZEN_DATE.replace(
    'echo x >>"$FAKE_STATE/stamps"',
    'echo x >>"$FAKE_STATE/stamps"; [[ $(wc -l <"$FAKE_STATE/stamps") -ge 2 ]] && touch "$FAKE_STATE/picked"')


@pytest.mark.parametrize("keep", [False, True])
def test_a_hang_up_between_the_two_unpackings_removes_the_first_folder(box: Box, keep: bool) -> None:
    """Final check 3, S3 (review 3's F6): a dropped ssh session (HUP) is a stop like Ctrl-C: what was unpacked
    goes (or is named, with --keep). Exit 129."""
    box.garmin()
    box.export()
    write_script(box.sandbox.bin / "date", FROZEN_DATE_NOTED)
    code, out = stop_the_run(box, ["both", "--strava", "2", "--garmin", "1", "--dry-run",
                                   *(["--keep"] if keep else [])], box.sandbox.fake / "picked", signal.SIGHUP)
    assert code == 129, out
    assert "import: stopped." in out
    assert len(box.calls()) == 1  # one unpacking, no second one, no step 2
    if keep:
        [stamp] = box.stamps()
        assert f"The unpacked files are kept in {stamp}" in out
    else:
        assert box.stamps() == []
        assert "The unpacked files were removed." in out


@pytest.mark.parametrize(("args", "slow_at"), [(["strava", "2", "--dry-run"], 1),
                                               (["both", "--strava", "2", "--garmin", "1", "--dry-run"], 2)])
def test_a_hang_up_during_an_unpacking_stops_its_unit_and_removes_the_folders(box: Box, args: list[str],
                                                                              slow_at: int) -> None:
    """A hang-up while an archive is unpacked: its unit is stopped (it would go on), and what was unpacked
    goes, the first archive's folder too when the second one is being unpacked."""
    box.garmin()
    box.export()
    write_script(box.sandbox.bin / "systemd-run", SLOW_UNPACK_UNIT)
    (box.sandbox.fake / "slow-at").write_text(f"{slow_at}\n")
    try:
        code, out = stop_the_run(box, args, box.sandbox.fake / "unpacking", signal.SIGHUP)
    finally:
        stop_left_units(box)
    assert code == 129, out
    assert "systemctl stop trailden-import.service" in box.sandbox.calls()
    assert not list(box.sandbox.fake.glob("unit-*.pid"))  # the unit was stopped
    assert len(box.calls()) == slow_at
    assert box.stamps() == []
    assert "The unpacked files were removed." in out


def test_a_hang_up_during_the_backup_removes_the_unpacked_folders(real_box: Box) -> None:
    box = real_box
    write_script(box.sandbox.bin / "pg_dump", SLOW_PG_DUMP)
    code, out = stop_the_run(box, REAL, box.sandbox.fake / "dumping", signal.SIGHUP)
    assert code == 129, out
    assert box.stamps() == []
    assert "The unpacked files were removed." in out
    assert not any("trailden-web" in call for call in box.sandbox.calls())  # the import never started


@pytest.mark.parametrize("args", [REAL, ["both", "--strava", "2", "--garmin", "1", "--dry-run"]])
def test_a_hang_up_during_the_last_step_leaves_the_folders_it_reads(real_box: Box, args: list[str]) -> None:
    """The last step runs as a unit of its own and goes on: what it reads is not removed, and the script says
    where it is (whoever can still read it)."""
    box = real_box
    write_script(box.sandbox.bin / "systemd-run", SLOW_WEB)
    code, out = stop_the_run(box, args, box.sandbox.fake / "web-started", signal.SIGHUP)
    assert code == 129, out
    first, second = box.stamps()
    assert f"rm -r {first} {second}" in out
    assert "import: stopped." in out


@pytest.mark.parametrize("moment", ["between the unpackings", "the last step"])
def test_a_hang_up_on_a_terminal_that_is_gone_still_cleans_up(real_box: Box, moment: str) -> None:
    """After a dropped ssh session a print to the terminal fails (EIO). The stop must still clean up (between
    the unpackings: the first folder goes) and must not turn into a failure of its own (exit 129, not 1)."""
    box = real_box
    if moment == "the last step":
        write_script(box.sandbox.bin / "systemd-run", SLOW_WEB)
        ready = box.sandbox.fake / "web-started"
    else:
        write_script(box.sandbox.bin / "date", FROZEN_DATE_NOTED)
        ready = box.sandbox.fake / "picked"
    code, said = stop_the_run(box, ["both", "--strava", "2", "--garmin", "1", "--dry-run"], ready,
                              signal.SIGHUP, terminal_gone=True)
    assert code == 129, said
    if moment == "the last step":
        assert len(box.stamps()) == 2  # the command goes on reading them
    else:
        assert box.stamps() == []


def test_folders_left_by_a_run_that_was_cut_off_are_named_at_the_next_run_and_kept(box: Box) -> None:
    """Final check 3, S3: holding the lock, with no import or inventory unit running, the next run names the
    stamped folders an earlier run left (how many, and one line that deletes them), and deletes none of them:
    while systemd stops a unit, is-active already says no and that run may still read them (review 3, C3)."""
    box.export()
    left = [box.unpacked / "20990101T000000Z", box.unpacked / "20990101T000001Z"]
    for folder in left:
        folder.mkdir(parents=True)
        (folder / "activities.csv").write_text("an earlier run's export")
    (box.unpacked / ".partial-abc123").mkdir()
    (box.unpacked / "notes").mkdir()  # not a stamp: never named, never touched
    result = box.run("strava", "1", "--dry-run")
    assert result.returncode == 0, result.stdout
    out = result.stdout
    assert ("import: unpacked folders left from an earlier run (it was stopped or killed, its ssh session "
            "dropped, or it had --keep): 2. They hold your exports.") in out
    assert f"Delete them when no import or inventory is running: rm -r {left[0]} {left[1]}" in out
    assert out.index("unpacked folders left") < out.index("Step 1 of 2")
    assert sorted(p.name for p in box.unpacked.iterdir()) == ["20990101T000000Z", "20990101T000001Z", "notes"]
    assert all((folder / "activities.csv").is_file() for folder in left)
    assert "notes" not in out.split("rm -r", 1)[1]
    for marker in [*MARKERS, "mailzz", f"{box.inbox}/"]:  # the line names the stamped folders only
        assert marker not in out + result.stderr, marker
    # Nothing is said, and nothing looked at, while an import of both still runs (exit 75 first).
    box.sandbox.switch("active-trailden-import-both.service")
    busy = box.run("strava", "1", "--dry-run")
    assert busy.returncode == 75
    assert "unpacked folders left" not in busy.stdout
    # None left: no such line.
    box.sandbox.switch("active-trailden-import-both.service", False)
    for folder in left:
        for path in folder.iterdir():
            path.unlink()
        folder.rmdir()
    assert "unpacked folders left" not in box.run("strava", "1", "--dry-run").stdout
