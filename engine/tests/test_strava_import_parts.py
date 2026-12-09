"""The engine's parts of the Strava importer: the diagnosis of a refused XML file, the ``unpack`` command, and
the made-up export in the real layout. Every value is made up."""

from __future__ import annotations

import gzip
import json
import os
import subprocess
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from trailden_engine import cli
from trailden_engine.diagnosis import XmlDamage, diagnose, without_prefix, xml_damage
from trailden_engine.errors import EngineError
from trailden_engine.loading import load_bytes
from trailden_engine.pipeline import read_loaded
from trailden_engine.readers.tcx import read_tcx
from trailden_engine.testing import archives
from trailden_engine.testing.archives import PERSONA, STRAVA_ACTIVITIES_HEADER, build_strava_export
from trailden_engine.testing.synth import Leg, Scenario, to_gpx, to_tcx

BOM = b"\xef\xbb\xbf"
SCENARIO = Scenario((Leg(300, 3.0, 150),), "running", start=datetime(2031, 1, 1, tzinfo=UTC),
                    origin=(10.0, 10.0), title=f"{PERSONA.full_name} {PERSONA.city}")
TCX = to_tcx(SCENARIO)
GPX = to_gpx(SCENARIO)


def code_of(data: bytes) -> str:
    try:
        read_loaded(load_bytes(data))
    except EngineError as error:
        return error.code.value
    return "ok"


# ------------------------------------------------------------------ the diagnosis


@pytest.mark.parametrize(("prefix", "damage", "code"), [
    (b"", XmlDamage.NOT_DAMAGED, "ok"),
    (BOM, XmlDamage.NOT_DAMAGED, "ok"),  # one BOM at the very start: the parser takes it
    (b"          ", XmlDamage.WHITESPACE_BEFORE_DECLARATION, "xml_malformed"),
    (b"\r\n\t ", XmlDamage.WHITESPACE_BEFORE_DECLARATION, "xml_malformed"),
    (BOM + b"  ", XmlDamage.WHITESPACE_BEFORE_DECLARATION, "xml_malformed"),  # the spaces, not the BOM
    (b"  " + BOM, XmlDamage.BOM_BEFORE_DECLARATION, "xml_malformed"),
    (BOM + BOM, XmlDamage.BOM_BEFORE_DECLARATION, "xml_malformed"),
    # Not XML to the loader at all: a no-break space is not white space to XML.
    ("\u00a0".encode(), XmlDamage.OTHER_DAMAGE, "unknown_format"),
    (b"x", XmlDamage.OTHER_DAMAGE, "unknown_format"),
])
@pytest.mark.parametrize("document", [TCX, GPX], ids=["tcx", "gpx"])
def test_the_diagnosis_tells_white_space_and_a_bom_before_the_declaration_from_other_damage(
        prefix: bytes, damage: XmlDamage, code: str, document: bytes) -> None:
    data = prefix + document
    assert xml_damage(data) is damage
    # Since part 2 the TCX reader reads past white space and BOMs before the declaration; the GPX reader does
    # not, and every other prefix is refused as before.
    tolerated = document is TCX and damage in (XmlDamage.WHITESPACE_BEFORE_DECLARATION,
                                                 XmlDamage.BOM_BEFORE_DECLARATION)
    assert code_of(data) == ("ok" if tolerated else code)
    if damage in (XmlDamage.WHITESPACE_BEFORE_DECLARATION, XmlDamage.BOM_BEFORE_DECLARATION):
        assert without_prefix(data) == document
        assert diagnose(load_bytes(data)).read_without_prefix == "ok"


def test_damage_after_the_prefix_is_told_apart() -> None:
    cut = TCX[: len(TCX) // 2]
    assert xml_damage(cut) is XmlDamage.OTHER_DAMAGE
    assert xml_damage(b"   " + cut) is XmlDamage.LEADING_JUNK_AND_OTHER_DAMAGE
    assert diagnose(load_bytes(b"   " + cut)).read_without_prefix is None
    # Without a declaration, white space is allowed: nothing to diagnose.
    bare = TCX.split(b"\n", 1)[1]
    assert xml_damage(b"   " + bare) is XmlDamage.NOT_DAMAGED
    # Too much in front is not the quirk.
    assert xml_damage(b" " * 5000 + TCX) is XmlDamage.OTHER_DAMAGE


def test_a_prefix_that_reads_into_a_file_with_no_samples_says_so() -> None:
    empty = TCX.split(b"<Track>")[0] + b"</Lap></Activity></Activities></TrainingCenterDatabase>"
    assert code_of(empty) == "no_samples"
    found = diagnose(load_bytes(b"  " + empty))
    assert found.damage is XmlDamage.WHITESPACE_BEFORE_DECLARATION
    assert found.read_without_prefix == "no_samples"


def test_the_tcx_reader_reads_past_the_prefix_and_the_gpx_reader_does_not() -> None:
    assert read_tcx(b"  " + TCX).segments == read_tcx(TCX).segments
    assert code_of(b"  " + GPX) == "xml_malformed"
    # Damage behind the prefix is still damage.
    assert code_of(b"   " + TCX[: len(TCX) // 2]) == "xml_malformed"


# ------------------------------------------------------------------ the made-up export


def test_the_made_up_export_has_the_real_header_and_every_case(tmp_path: Path) -> None:
    export = build_strava_export(tmp_path / "export.zip")
    assert len(STRAVA_ACTIVITIES_HEADER) == 104
    # The places the inventory showed (8 Dec), one-based.
    shown = {1: "Activity ID", 2: "Activity Date", 3: "Activity Name", 4: "Activity Type",
             5: "Activity Description", 6: "Elapsed Time", 7: "Distance", 8: "Max Heart Rate",
             9: "Relative Effort", 10: "Commute", 11: "Activity Private Note", 12: "Activity Gear",
             13: "Filename",
             14: "Athlete Weight", 15: "Bike Weight", 16: "Elapsed Time", 17: "Moving Time", 18: "Distance",
             19: "Max Speed", 20: "Average Speed", 31: "Max Heart Rate", 38: "Relative Effort",
             44: "Perceived Exertion", 45: "Type", 46: "Start Time", 49: "Prefer Perceived Exertion",
             50: "Perceived Relative Effort", 51: "Commute", 92: "Timer Time", 96: "Competition",
             97: "Long Run",
             100: "Downhill Distance", 101: "Total Sets"}
    for place, name in shown.items():
        assert STRAVA_ACTIVITIES_HEADER[place - 1] == name, place
    # The masked ones' lengths, as the inventory gave them (<masked 4-8>, <masked 9-16>, ...).
    for place, (low, high) in {95: (4, 8), 98: (9, 16), 99: (4, 8), 102: (9, 16), 103: (4, 8),
                               104: (1, 3)}.items():
        assert low <= len(STRAVA_ACTIVITIES_HEADER[place - 1]) <= high, place
    with zipfile.ZipFile(export.path) as zf:
        names = set(zf.namelist())
        table = zf.read("activities.csv").decode()
    kinds = {row.file for row in export.rows}
    assert {"", "fit", "fit.gz", "gpx", "gpx.gz", "tcx", "tcx.gz", "missing", "odd"} <= kinds
    contents = {row.content for row in export.rows}
    assert contents >= {"same_as_first", "no_points", "spaces", "spaces_bom", "newlines", "cut"}
    # Rows without a file of every family Strava's types map to (the web app maps them), with and without a
    # rating.
    by_hand = [row for row in export.rows if not row.file]
    assert {"Run", "Ride", "Swim", "Walk", "Hike", "Nordic Ski", "Rowing", "Weight Training", "Yoga",
            "Workout"} <= {row.activity_type for row in by_hand}
    assert any(row.perceived_exertion for row in by_hand)
    assert any(not row.perceived_exertion for row in by_hand)
    assert {"routes/7391739001.gpx", "routes/7391739002.gpx", "routes.csv", *export.unreferenced} <= names
    assert all(not name or name in names for row, name in zip(export.rows, export.filenames, strict=True)
               if row.file not in ("missing", "odd"))
    assert PERSONA.first_name in table  # the markers are really in it
    assert PERSONA.email in table
    with zipfile.ZipFile(export.path) as zf:
        first = gzip.decompress(zf.read(export.filenames[0]))
        copy = zf.read(next(n for r, n in zip(export.rows, export.filenames, strict=True)
                            if r.content == "same_as_first"))
    assert first == copy


# ------------------------------------------------------------------ trailden-engine unpack

MARKED = "export_Zorbald_Quixley"


def run_cli(*args: str, stdin: bytes = b"") -> subprocess.CompletedProcess[str]:
    result = subprocess.run([sys.executable, "-m", "trailden_engine.cli", *args], input=stdin,  # noqa: S603
                            capture_output=True, check=False)  # (the engine's own command, fixed arguments)
    return subprocess.CompletedProcess(result.args, result.returncode, result.stdout.decode(),
                                       result.stderr.decode())


def test_unpack_unpacks_and_prints_counts_only(tmp_path: Path) -> None:
    archive = tmp_path / f"{MARKED}.zip"
    build_strava_export(archive)
    into = tmp_path / "20310715T060000Z"
    result = run_cli("unpack", "--archive-from-stdin", "--into", str(into), "--number", "3",
                     stdin=os.fsencode(archive))
    assert result.returncode == 0, result.stdout
    report = json.loads(result.stdout)
    assert report["archive"] == 3
    assert report["unpacked"] is True
    assert report["files"] == len([p for p in into.rglob("*") if p.is_file()])
    assert (into / "activities.csv").is_file()
    assert (into / "activities").is_dir()
    for marker in ("Zorbald", "Quixley", "mailzz", str(tmp_path)):
        assert marker not in result.stdout + result.stderr


def test_unpack_refuses_in_fixed_words_and_leaves_nothing(tmp_path: Path) -> None:
    archive = tmp_path / f"{MARKED}.zip"
    archives.HOSTILE["traversal"](archive)
    into = tmp_path / "target"
    result = run_cli("unpack", str(archive), "--into", str(into))
    assert result.returncode == 2
    assert json.loads(result.stdout)["error"] == "path_traversal"
    assert not into.exists() or not any(into.iterdir())
    assert "Zorbald" not in result.stdout + result.stderr
    missing = run_cli("unpack", str(tmp_path / f"{MARKED}_missing.zip"), "--into", str(tmp_path / "t2"))
    assert missing.returncode == 2
    assert json.loads(missing.stdout)["error"] == "archive_unreadable"
    assert "Zorbald" not in missing.stdout + missing.stderr


@pytest.mark.parametrize("args", [
    ["unpack", "--into", "x"],  # no archive
    ["unpack", "a.zip", "--archive-from-stdin", "--into", "x"],  # both
    ["unpack", "Zorbald.zip", "--into", "x", "--max-ratio", "Quixley"],
])
def test_unpack_usage_errors_echo_nothing(args: list[str]) -> None:
    result = run_cli(*args, stdin=b"")
    assert result.returncode == 2
    assert "Zorbald" not in result.stdout + result.stderr
    assert "Quixley" not in result.stdout + result.stderr


def test_unpack_turns_an_unexpected_failure_into_a_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    archive = tmp_path / f"{MARKED}.zip"
    build_strava_export(archive)

    def broken(*_args: object) -> None:
        raise RuntimeError(f"secret {MARKED}")

    monkeypatch.setattr(cli, "unpack", broken)
    assert cli.main(["unpack", str(archive), "--into", str(tmp_path / "t")]) == 2
    out = capsys.readouterr()
    report = json.loads(out.out)
    assert (report["error"], report["cause_type"]) == ("internal_error", "RuntimeError")
    assert MARKED not in out.out + out.err


def test_the_help_names_the_new_command() -> None:
    assert "only unpack" in run_cli("--help").stdout
