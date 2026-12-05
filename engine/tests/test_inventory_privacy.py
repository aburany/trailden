"""The leak test of the inventory.

A made-up person's values (an e-mail address, a name, gear names, a city, dates, a serial number, GPS
coordinates, a heart rate) are planted in every place an export could carry them: file and folder names, an
e-mail address in a folder path, CSV cells and headerless CSV files, JSON keys and values, FIT fields, GPX
and TCX text. None of them may appear in the text report, the JSON report, or anything the command line
prints, on success or on any failure. The archive's own file name and the target folder's path carry
markers too.
"""

from __future__ import annotations

import gzip
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from inventory_fixtures import Described
from test_inventory import independent_check

from trailden_engine import cli
from trailden_engine.testing import archives
from trailden_engine.testing.archives import PERSONA

TEXT_MARKERS = PERSONA.text_markers()
NUMBER_MARKERS = PERSONA.number_markers()


def assert_clean(text: str, where: str) -> None:
    for marker in TEXT_MARKERS:
        assert marker not in text, f"{marker!r} leaked into {where}"
    for number in NUMBER_MARKERS:
        assert not re.search(rf"(?<![\d,.]){number}(?![\d,])", text), f"{number} leaked into {where}"


def test_the_markers_really_are_in_the_archives(strava: Described, garmin: Described) -> None:
    """Without this, a clean report would prove nothing."""
    seen: set[str] = set()
    for root in (strava.unpacked, garmin.unpacked):
        for path in root.rglob("*"):
            seen.update(marker for marker in TEXT_MARKERS if marker in str(path.relative_to(root)))
            if path.is_file():
                data = path.read_bytes()
                if data[:2] == b"\x1f\x8b":
                    data = gzip.decompress(data)
                seen.update(marker for marker in TEXT_MARKERS if marker.encode() in data)
    # Serials, coordinates and heart rates are binary in FIT: look for them by what the readers decode.
    assert {PERSONA.first_name, PERSONA.last_name, PERSONA.email, PERSONA.city, PERSONA.date,
            PERSONA.date_compact, "47.1234", "19.6543", *PERSONA.gear} <= seen
    serial = PERSONA.serial.to_bytes(4, "little")
    fits = [path.read_bytes() for path in garmin.unpacked.rglob("*.fit")]
    assert any(serial in data for data in fits)
    assert any(PERSONA.full_name.encode() in data for data in fits)  # user_profile.friendly_name
    assert any(PERSONA.gear[0].encode() in data for data in fits)  # bike_profile.name
    assert any(f'"owner": "{PERSONA.email}"'.encode() in path.read_bytes()
               for path in garmin.unpacked.rglob("*.json"))
    assert any(f",{PERSONA.heart_rate},".encode() in path.read_bytes() or f",{PERSONA.heart_rate}\n".encode()
               in path.read_bytes() for path in strava.unpacked.glob("*.csv"))


@pytest.mark.parametrize("which", ["strava", "garmin"])
def test_no_planted_value_reaches_the_text_or_the_json_report(
        which: str, request: pytest.FixtureRequest) -> None:
    described: Described = request.getfixturevalue(which)
    assert_clean(described.text, f"the {which} text report")
    assert_clean(described.json_text, f"the {which} JSON report")
    assert_clean(json.dumps(json.loads(described.json_text), ensure_ascii=False), f"the {which} JSON values")


@pytest.mark.parametrize("which", ["strava", "garmin"])
def test_every_letter_run_in_a_name_pattern_is_a_generic_word_or_a_placeholder(
        which: str, request: pytest.FixtureRequest) -> None:
    """The structural check: it does not look for the markers I planted, so it catches the ones I did not."""
    described: Described = request.getfixturevalue(which)
    inventory = described.inventory
    patterns = [row.pattern for row in inventory.patterns]
    patterns += [group.pattern for group in inventory.csv] + [group.pattern for group in inventory.json]
    assert len(patterns) > 10
    for pattern in patterns:
        assert independent_check(pattern), pattern
    # The pattern section of the text report holds exactly these patterns: read it back from the text.
    section = described.text.split("== Path patterns")[1].split("== File types")[0]
    shown = [line.strip().rsplit("  x ", 1)[0] for line in section.splitlines() if "  x " in line]
    assert shown == [row.pattern for row in inventory.patterns]


def test_the_first_row_of_a_headerless_table_is_not_shown(strava: Described) -> None:
    """A gear list (names first, a number in one column below) and a contacts list: both stay masked."""
    groups = {group.pattern: group for group in strava.inventory.csv}
    for pattern in ("gear_<word>.csv", "<word>_<word>_contacts.csv", "bikes.csv"):
        assert not groups[pattern].header_confirmed
    assert_clean(json.dumps([groups[p].header for p in groups if not groups[p].header_confirmed]), "headers")


def test_json_keys_that_are_names_or_dates_are_masked(garmin: Described) -> None:
    paths = {row.path for group in garmin.inventory.json for row in group.paths}
    for path in paths:
        assert_clean(path, "a JSON key path")
    assert "$.entries.<key>.steps" in paths
    assert "$.gear.<key>.odometer" in paths


# ------------------------------------------------------------------ the command line


def run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    try:
        code = cli.main(args)
    except SystemExit as stop:  # argparse: usage errors and --help exit
        code = int(stop.code or 0)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.fixture
def marked(tmp_path: Path) -> dict[str, Path]:
    """Paths that carry markers: the archive's folder and name, and the target folder."""
    inbox = tmp_path / "Zorbald_Quixley_zorbald.quixley@mailzz.example"
    inbox.mkdir()
    work = tmp_path / "Gravelhawk_Pfeffernussville"
    work.mkdir()
    return {"archive": inbox / "export_Zorbald_20310715.zip", "into": work / "Zyphox_into", "work": work,
            "inbox": inbox}


def test_a_good_run_prints_the_report_and_saves_it_next_to_the_folder(
        marked: dict[str, Path], capsys: pytest.CaptureFixture[str]) -> None:
    archives.build_strava_archive(marked["archive"])
    arguments = ["inventory", str(marked["archive"]), "--into", str(marked["into"]), "--number", "3"]
    code, out, err = run(arguments, capsys)
    assert (code, err) == (0, "")
    assert out.startswith("TRAILDEN INVENTORY")
    assert "archive #3," in out
    assert_clean(out, "stdout")
    saved_text = marked["work"] / "Zyphox_into.inventory.txt"
    saved_json = marked["work"] / "Zyphox_into.inventory.json"
    assert saved_text.read_text().startswith("TRAILDEN INVENTORY")
    assert json.loads(saved_json.read_text())["archive"]["number"] == 3
    assert_clean(saved_text.read_text() + saved_json.read_text(), "the saved report files")
    assert not list(marked["into"].glob("*.inventory.*"))  # never inside the unpacked folder
    for chosen in ("Zyphox", "Gravelhawk"):
        assert chosen not in out  # not even the folder the user chose


FAILURES = ["missing", "text", "traversal", "target_not_empty", "target_is_a_file"]


@pytest.mark.parametrize("failure", FAILURES)
def test_a_refusal_prints_a_fixed_code_and_no_path_or_name(
        failure: str, marked: dict[str, Path], capsys: pytest.CaptureFixture[str]) -> None:
    archive, into = marked["archive"], marked["into"]
    if failure == "text":
        archive.write_text("Zorbald Quixley zorbald.quixley@mailzz.example Pfeffernussville")
    elif failure in ("traversal", "target_not_empty", "target_is_a_file"):
        archives._zip_raw(archive, [(archives._member("../Zorbald_Quixley/evil_Gravelhawk.txt"), b"x")])
    if failure == "target_not_empty":
        into.mkdir()
        (into / "Zyphox_mine.txt").write_text("keep")
    if failure == "target_is_a_file":
        into.write_text("Pfeffernussville")
    code, out, err = run(["inventory", str(archive), "--into", str(into)], capsys)
    assert code == 2
    assert err == ""
    assert_clean(out, "stdout")
    assert "Zyphox" not in out
    report = json.loads(out)
    assert set(report) >= {"archive", "error", "rule", "counts", "engine_version"}
    assert report["error"] in {"archive_unreadable", "path_traversal", "target_not_empty"}
    assert report["archive"] == 1
    if failure not in ("target_not_empty", "target_is_a_file"):
        assert not into.exists()
    assert not [path for path in marked["work"].iterdir() if path.name.startswith(".")]


@pytest.mark.parametrize("args", [
    ["inventory", "ZORBALD_archive.zip"],  # no --into
    ["inventory", "x.zip", "--into", "y", "--number", "Zorbald"],
    ["inventory", "x.zip", "--into", "y", "--number", "0"],
    ["inventory", "x.zip", "--into", "y", "--max-ratio", "zorbald.quixley@mailzz.example"],
    ["inventory", "x.zip", "--into", "y", "--Gravelhawk"],
    ["inventory", "x.zip", "--into", "y", "Pfeffernussville"],
    ["Zyphox"],
])
def test_a_usage_error_does_not_echo_what_was_typed(
        args: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run(args, capsys)
    assert code == 2
    assert out == ""
    assert err.strip() == "trailden-engine: usage error (see --help)"


@pytest.mark.parametrize("error", [
    RuntimeError("Zorbald Quixley zorbald.quixley@mailzz.example Pfeffernussville"),
    OSError(2, "No such file", "/home/zorbald.quixley@mailzz.example/Gravelhawk.zip"),
    KeyError("Zyphox"),
    UnicodeDecodeError("utf-8", b"\xff", 0, 1, "Zorbald"),
])
def test_an_unexpected_failure_is_a_code_and_a_class_name(
        error: Exception, marked: dict[str, Path], capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object, **_kwargs: object) -> None:
        raise error

    monkeypatch.setattr(cli, "inventory_archive", broken)
    code, out, err = run(["inventory", str(marked["archive"]), "--into", str(marked["into"])], capsys)
    assert (code, err) == (2, "")
    assert_clean(out, "stdout")
    assert json.loads(out) == {"archive": 1, "error": "internal_error", "cause_type": type(error).__name__,
                               "engine_version": json.loads(out)["engine_version"]}


def test_the_real_command_prints_nothing_else(marked: dict[str, Path]) -> None:
    """Through a real process: stdout and stderr of the installed entry point's module."""
    archives.HOSTILE["traversal"](marked["archive"])
    base = [sys.executable, "-I", "-m", "trailden_engine.cli"]
    refused = subprocess.run([*base, "inventory", str(marked["archive"]), "--into", str(marked["into"])],  # noqa: S603
                             capture_output=True, text=True, check=False)
    assert refused.returncode == 2
    assert refused.stderr == ""
    assert json.loads(refused.stdout)["error"] == "path_traversal"
    assert_clean(refused.stdout, "stdout")
    bad = subprocess.run([*base, "inventory", "Zorbald.zip", "--into", "Gravelhawk", "--number", "x"],  # noqa: S603
                         capture_output=True, text=True, check=False)
    assert bad.returncode == 2
    assert bad.stdout == ""
    assert bad.stderr.strip() == "trailden-engine: usage error (see --help)"
