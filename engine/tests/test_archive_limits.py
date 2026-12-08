"""Limits of the unpacker that need a closer look: the ratio of a whole archive, what a ZIP claims in its
ZIP64 end record, folders that are only implied, and what is left behind when the unpacking stops."""

from __future__ import annotations

import errno
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from trailden_engine import archive as archive_module
from trailden_engine import cli
from trailden_engine.archive import DEFAULT_LIMITS, MIB, ArchiveError, ArchiveErrorCode, unpack
from trailden_engine.testing import archives
from trailden_engine.testing.archives import TEST_LIMITS, with_zip64_end

Code = ArchiveErrorCode

# ------------------------------------------------------------------ the ratio of the whole archive


def many_small_bombs(path: Path, count: int, size: int = 900 * 1024) -> None:
    """``count`` members of zeros, each just under the per-member floor of TEST_LIMITS (1 MiB)."""
    archives._zip_raw(path, [(archives._member(f"zeros{n}.bin", compress=zipfile.ZIP_DEFLATED), b"\0" * size)
                             for n in range(count)])


def test_many_members_under_the_per_member_floor_add_up_to_a_refusal(tmp_path: Path) -> None:
    source = tmp_path / "bombs.zip"
    many_small_bombs(source, 10)
    limits = replace(TEST_LIMITS, max_members=100, total_ratio_floor_bytes=4 * MIB)
    with pytest.raises(ArchiveError) as caught:
        unpack(source, tmp_path / "out", limits)
    assert caught.value.code is Code.RATIO_TOO_HIGH
    assert "total_mb" in caught.value.counts  # the whole-archive check, not the per-member one
    assert caught.value.counts["ratio"] > limits.max_ratio
    assert not (tmp_path / "out").exists()
    assert [path.name for path in tmp_path.iterdir()] == ["bombs.zip"]


def test_the_same_archive_passes_under_the_total_floor_or_with_a_fine_ratio(tmp_path: Path) -> None:
    source = tmp_path / "bombs.zip"
    many_small_bombs(source, 10)
    limits = replace(TEST_LIMITS, max_members=100, total_ratio_floor_bytes=64 * MIB)  # floor above the total
    assert unpack(source, tmp_path / "out", limits).files == 10
    stored = tmp_path / "stored.zip"  # the same bytes, not compressed: the ratio is about 1
    archives._zip_raw(stored, [(archives._member(f"zeros{n}.bin"), b"\0" * (900 * 1024)) for n in range(10)])
    low = replace(TEST_LIMITS, max_members=100, total_ratio_floor_bytes=4 * MIB)
    assert unpack(stored, tmp_path / "out2", low).files == 10


class _Fp:
    def __init__(self) -> None:
        self.position = 0

    def tell(self) -> int:
        return self.position


class _Source:
    """A stream of zeros that costs nothing, and reports that it read 1 byte of the file per 100 given."""

    def __init__(self, size: int, fp: _Fp) -> None:
        self.left, self.fp = size, fp

    def __enter__(self) -> _Source:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self, size: int) -> bytes:
        count = min(size, self.left)
        self.left -= count
        self.fp.position += count // 100
        return bytes(count)


class _FakeZip:
    def __init__(self) -> None:
        self.fp = _Fp()

    def open(self, info: zipfile.ZipInfo) -> _Source:
        self.fp.position = 0
        return _Source(info.file_size, self.fp)


class _Sink:
    def __init__(self, handle: int) -> None:
        os.close(handle)

    def __enter__(self) -> _Sink:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def write(self, _data: bytes) -> int:
        return 0


def copy_fake_members(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, archive_bytes: int, members: int,
                      size: int) -> None:
    """Copy ``members`` members of ``size`` bytes with the PRODUCTION limits: nothing is written to disk."""
    monkeypatch.setattr(archive_module.os, "fdopen", lambda handle, _mode: _Sink(handle))
    context = archive_module._Context(DEFAULT_LIMITS, scratch=tmp_path, archive_bytes=archive_bytes)
    zipper = _FakeZip()
    for number in range(members):
        info = zipfile.ZipInfo(f"member{number}")
        info.file_size, info.compress_size, info.header_offset = size, size // 100, 0
        archive_module._copy_member(zipper, info, tmp_path / f"member{number}", context)  # type: ignore[arg-type]


def test_the_production_floor_stops_many_members_under_16_mib(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert DEFAULT_LIMITS.total_ratio_floor_bytes == 256 * MIB
    assert DEFAULT_LIMITS.ratio_floor_bytes == 16 * MIB
    with pytest.raises(ArchiveError) as caught:  # 18 x 15 MiB = 270 MiB written from a 1 MiB archive
        copy_fake_members(tmp_path, monkeypatch, archive_bytes=1 * MIB, members=18, size=15 * MIB)
    assert caught.value.code is Code.RATIO_TOO_HIGH
    assert caught.value.counts["total_mb"] >= 256 * MIB // 1_000_000  # it stopped at the floor, not later
    assert caught.value.counts["ratio"] > DEFAULT_LIMITS.max_ratio


def test_the_production_floor_lets_the_same_bytes_through_from_a_bigger_archive(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    copy_fake_members(tmp_path, monkeypatch, archive_bytes=10 * MIB, members=18, size=15 * MIB)  # ratio 27


def test_a_nested_zips_scratch_copy_is_not_counted_as_a_file_of_the_export(tmp_path: Path) -> None:
    limits = replace(TEST_LIMITS, max_ratio=1, total_ratio_floor_bytes=1 * MIB)
    context = archive_module._Context(limits, scratch=tmp_path, archive_bytes=2 * MIB)
    context.result.bytes_written = 4 * MIB  # 2 MiB of files and the 2 MiB scratch copy of the nested ZIP
    context.scratch_written = 2 * MIB
    archive_module._judge_total_ratio(context)  # ratio 1: fine (with the scratch copy counted it would be 2)
    context.scratch_written = 0
    with pytest.raises(ArchiveError) as caught:
        archive_module._judge_total_ratio(context)
    assert caught.value.code is Code.RATIO_TOO_HIGH


def deflated_zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zipped:
        for name, data in entries.items():
            zipped.writestr(name, data)
    return buffer.getvalue()


def test_the_scratch_copies_of_nested_zips_are_judged_against_the_zip_on_disk(tmp_path: Path) -> None:
    """Review 1-4, A5: a ZIP of ZIPs of empty but padded ZIPs. Every leaf is written to a scratch file (under
    the per-member floor) and unpacks to nothing, so no file is ever written and the whole-archive ratio never
    looked: 58 MiB of writes from a ZIP of about 1 KB, and with the real limits about 64 GB."""
    leaf = b"PK" + bytes(1000 * 1024 - 24) + b"PK\x05\x06" + bytes(18)  # a valid ZIP with no entries
    middle = deflated_zip({f"leaf{n}.zip": leaf for n in range(30)})
    source = tmp_path / "nested.zip"
    source.write_bytes(deflated_zip({f"middle{n}.zip": middle for n in range(2)}))
    limits = replace(TEST_LIMITS, max_members=1000, total_ratio_floor_bytes=4 * MIB)
    assert source.stat().st_size * limits.max_ratio < 4 * MIB  # judged as soon as the floor is passed
    with pytest.raises(ArchiveError) as caught:
        unpack(source, tmp_path / "out", limits)
    assert caught.value.code is Code.RATIO_TOO_HIGH
    assert 4 <= caught.value.counts["nested_mb"] <= 6  # stopped at the floor, not at 60 MiB
    assert caught.value.counts["ratio"] > limits.max_ratio
    assert [path.name for path in tmp_path.iterdir()] == ["nested.zip"]


def test_a_nested_zip_is_unpacked_under_a_tight_total_ratio(tmp_path: Path) -> None:
    inner = archives._zip_bytes({"a.bin": os.urandom(2 * MIB)})
    source = tmp_path / "outer.zip"
    archives._zip_raw(source, [(archives._member("inner.zip"), inner)])
    limits = replace(TEST_LIMITS, max_ratio=2, total_ratio_floor_bytes=1 * MIB)
    assert unpack(source, tmp_path / "out", limits).files == 1


# ------------------------------------------------------------------ what the ZIP64 end record claims


def zip64(raw: bytes, **claims: object) -> bytes:
    return with_zip64_end(raw, **claims)  # type: ignore[arg-type]


PLAIN = archives._zip_bytes({"a.txt": b"hello", "dir/b.txt": b"world"})
COMMENTED = PLAIN[:-2] + (7).to_bytes(2, "little") + b"comment"  # a plain ZIP with a comment


@pytest.mark.parametrize("name", ["plain", "comment", "zip64", "zip64_sentinels", "zip64_comment",
                                  "prepended"])
def test_the_claims_are_read_the_way_zipfile_reads_them(name: str, tmp_path: Path) -> None:
    """A differential test: the numbers we refuse on are the numbers ``zipfile`` would go on to use."""
    raw = {
        "plain": PLAIN, "comment": COMMENTED, "zip64": zip64(PLAIN),
        "zip64_sentinels": zip64(PLAIN, sentinels=True),
        "zip64_comment": zip64(PLAIN, sentinels=True)[:-2] + (7).to_bytes(2, "little") + b"comment",
        "prepended": b"JUNK" * 25 + zip64(PLAIN, sentinels=True),
    }[name]
    path = tmp_path / "a.zip"
    path.write_bytes(raw)
    with path.open("rb") as handle:
        record = zipfile._EndRecData(handle)  # type: ignore[attr-defined]
        assert record is not None
        handle.seek(0)
        claimed = archive_module._read_end_claims(handle, len(raw))
    assert claimed == (record[zipfile._ECD_ENTRIES_TOTAL], record[zipfile._ECD_SIZE])  # type: ignore[attr-defined]
    assert claimed[0] == 2  # a.txt and dir/b.txt


def test_a_zip64_end_that_claims_too_much_is_refused_before_zipfile_reads_the_directory(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    liars = {
        "entries": zip64(PLAIN, entries=10**9),
        "entries_with_sentinels": zip64(PLAIN, entries=10**9, sentinels=True),
        "directory": zip64(PLAIN, directory_bytes=10**12),
        "both": zip64(PLAIN, entries=2**40, directory_bytes=2**50, sentinels=True),
    }
    paths = {}
    for name, raw in liars.items():
        paths[name] = tmp_path / f"{name}.zip"
        paths[name].write_bytes(raw)

    def never(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("zipfile was asked to parse the directory")

    monkeypatch.setattr(archive_module.zipfile, "ZipFile", never)
    for name, path in paths.items():
        with pytest.raises(ArchiveError) as caught:
            unpack(path, tmp_path / f"out-{name}", DEFAULT_LIMITS)
        assert caught.value.code is Code.TOO_MANY_MEMBERS, name
        assert not (tmp_path / f"out-{name}").exists()
        assert list(tmp_path.glob(".partial-*")) == []


def test_a_directory_too_big_for_its_entries_is_refused_whatever_the_count_says(tmp_path: Path) -> None:
    limits = replace(TEST_LIMITS, max_members=10)
    source = tmp_path / "big-directory.zip"
    source.write_bytes(zip64(PLAIN, directory_bytes=limits.max_members * 300 + MIB + 1))
    with pytest.raises(ArchiveError) as caught:
        unpack(source, tmp_path / "out", limits)
    assert caught.value.code is Code.TOO_MANY_MEMBERS
    assert caught.value.counts["claimed"] == 2  # the count was small: the directory's size is what is refused


def test_a_valid_zip64_end_is_unpacked_like_any_other(tmp_path: Path) -> None:
    for sentinels in (False, True):
        source = tmp_path / f"zip64-{sentinels}.zip"
        source.write_bytes(zip64(PLAIN, sentinels=sentinels))
        result = unpack(source, tmp_path / f"out-{sentinels}", TEST_LIMITS)
        assert (result.files, result.members) == (2, 3)  # a.txt, dir/b.txt and the folder "dir" they imply
        assert (tmp_path / f"out-{sentinels}/dir/b.txt").read_bytes() == b"world"


# ------------------------------------------------------------------ folders that are only implied


def test_folders_that_a_zip_only_implies_count_as_members(tmp_path: Path) -> None:
    limits = replace(TEST_LIMITS, max_members=40)
    source = tmp_path / "implied.zip"
    # 15 entries, but each one stands in its own folder two levels down: 15 files + 30 folders = 45 members.
    archives._zip_raw(source, [(archives._member(f"a{n}/b/c.txt"), b"x") for n in range(15)])
    with pytest.raises(ArchiveError) as caught:
        unpack(source, tmp_path / "out", limits)
    assert caught.value.code is Code.TOO_MANY_MEMBERS
    assert caught.value.counts["members_seen"] <= limits.max_members + 1
    assert not (tmp_path / "out").exists()


def test_a_folder_entry_after_its_implied_folder_is_not_counted_twice(tmp_path: Path) -> None:
    source = tmp_path / "in.zip"
    archives._zip_raw(source, [(archives._member("d/x.txt"), b"1"), (archives._member("d/"), b""),
                               (archives._member("d/"), b"")])
    result = unpack(source, tmp_path / "out", TEST_LIMITS)
    assert result.members == 2  # d/x.txt and d: the same folder named three times is one member


def test_the_collision_registry_holds_a_folder_once_and_never_a_whole_path(tmp_path: Path) -> None:
    context = archive_module._Context(DEFAULT_LIMITS, scratch=tmp_path)
    registry: dict[tuple[int, str], archive_module._Node] = {}
    folders = tuple(f"{'d' * 200}{level}" for level in range(31))
    for number in range(1000):
        archive_module._claim(registry, (*folders, f"file{number}.fit"), "file", context)
    assert len(registry) == 31 + 1000
    assert context.result.members == 31 + 1000
    # The keys hold one part each: about 31 x 200 characters for the folders and a few for each file. Keyed by
    # the whole path they would hold more than 5 MB.
    assert sum(len(key[1]) for key in registry) < 30_000


# ------------------------------------------------------------------ what is left when the unpacking stops


def test_a_failed_rename_leaves_the_callers_empty_folder_where_it_was(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "in.zip"
    archives._write_zip(source, {"a.txt": b"A"})
    target = tmp_path / "work" / "out"
    target.mkdir(parents=True)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.EXDEV, "refused")

    monkeypatch.setattr(archive_module.os, "rename", refuse)
    with pytest.raises(ArchiveError) as caught:
        unpack(source, target, DEFAULT_LIMITS)
    assert caught.value.code is Code.WRITE_FAILED
    assert target.is_dir()
    assert list(target.iterdir()) == []
    assert [path.name for path in target.parent.iterdir()] == ["out"]  # and no hidden workspace


def test_the_rename_onto_an_empty_folder_keeps_it_and_fills_it(tmp_path: Path) -> None:
    source = tmp_path / "in.zip"
    archives._write_zip(source, {"a.txt": b"A"})
    target = tmp_path / "out"
    target.mkdir()
    unpack(source, target, DEFAULT_LIMITS)
    assert (target / "a.txt").read_bytes() == b"A"
    assert [path.name for path in tmp_path.iterdir() if path.name.startswith(".")] == []


# A real process, a real signal: the program is the CLI, and the unpacking is made to take a long time.
SLOW = """
import sys, time
from trailden_engine import archive, cli
def slow(*_args, **_kwargs):
    time.sleep(120)
archive._copy_member = slow
sys.exit(cli.main(sys.argv[1:]))
"""


def test_a_stopped_run_removes_its_hidden_folder_and_says_so_in_fixed_words(tmp_path: Path) -> None:
    source = tmp_path / "Zorbald_export.zip"
    archives._write_zip(source, {"a.txt": b"A"})
    work = tmp_path / "work"
    work.mkdir()
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, "-I", "-c", SLOW, "inventory", str(source), "--into", str(work / "out")],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 20
    while not any(path.name.startswith(".partial-") for path in work.iterdir()):
        assert time.monotonic() < deadline, "the unpacking never started"
        time.sleep(0.05)
    process.send_signal(signal.SIGTERM)
    out, err = process.communicate(timeout=30)
    assert process.returncode == 128 + signal.SIGTERM
    assert list(work.iterdir()) == []  # no hidden folder, no target
    assert json.loads(out)["error"] == "interrupted"
    assert "unpacked_files_kept" not in json.loads(out)  # nothing was unpacked yet
    assert "Zorbald" not in out + err


# The same, and the removal of the hidden folder is made slow too: it tells the test when it has begun.
SLOW_TWICE = """
import os, shutil, sys, time
from trailden_engine import archive, cli
def slow(*_args, **_kwargs):
    time.sleep(120)
archive._copy_member = slow
real_rmtree = shutil.rmtree
def slow_rmtree(path, *args, **kwargs):
    open(os.environ["REMOVING"], "w").close()
    time.sleep(1.5)
    real_rmtree(path, *args, **kwargs)
archive.shutil.rmtree = slow_rmtree
sys.exit(cli.main(sys.argv[1:]))
"""


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP])
def test_a_second_signal_while_the_hidden_folder_is_removed_does_not_leave_it(
        number: int, tmp_path: Path) -> None:
    """Review 1-4, A7: systemd stopping the unit twice (or Ctrl-C twice) cut the removal short, and the
    ``.partial-*`` folder stayed, with nothing said about it."""
    source = tmp_path / "export.zip"
    archives._write_zip(source, {"a.txt": b"A"})
    work = tmp_path / "work"
    work.mkdir()
    removing = tmp_path / "removing"
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, "-I", "-c", SLOW_TWICE, "inventory", str(source), "--into", str(work / "out")],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env={**os.environ, "REMOVING": str(removing)})
    deadline = time.monotonic() + 20
    while not any(path.name.startswith(".partial-") for path in work.iterdir()):
        assert time.monotonic() < deadline, "the unpacking never started"
        time.sleep(0.05)
    process.send_signal(number)
    while not removing.exists():
        assert time.monotonic() < deadline, "the removal never started"
        time.sleep(0.02)
    process.send_signal(number)  # while the hidden folder is being removed
    out, _err = process.communicate(timeout=30)
    assert process.returncode == (130 if number == signal.SIGINT else 128 + number)
    assert list(work.iterdir()) == []  # the hidden folder is gone after all
    report = json.loads(out)
    assert report["error"] == "interrupted"
    assert "partial_folder_left" not in report


def test_a_hidden_folder_that_could_not_be_removed_is_reported(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "evil.zip"
    archives.HOSTILE["traversal"](source)
    work = tmp_path / "work"
    (work / ".partial-from-an-older-run").mkdir(parents=True)  # not this run's: never reported as its own
    monkeypatch.setattr(archive_module, "shutil", _NoRemoval())
    code, out = run_cli(["inventory", str(source), "--into", str(work / "20310715T060000Z")], capsys)
    report = json.loads(out)
    assert code == 2
    assert report["error"] == "path_traversal"
    assert report["partial_folder_left"] is True
    assert "ops/inventory.sh removes it" in report["partial_folder_note"]  # fixed words: what to do about it
    assert len([path for path in work.iterdir() if path.name.startswith(".partial-")]) == 2
    monkeypatch.undo()
    code, out = run_cli(["inventory", str(source), "--into", str(work / "20310715T060001Z")], capsys)
    assert "partial_folder_left" not in json.loads(out)  # the older one is not this run's


class _NoRemoval:
    """``shutil`` as the unpacker sees it, except that removing a folder does nothing (a removal that fails,
    with ``ignore_errors``)."""

    def __getattr__(self, name: str) -> object:
        return getattr(shutil, name)

    @staticmethod
    def rmtree(*_args: object, **_kwargs: object) -> None:
        return None


# ------------------------------------------------------------------ the command when the scan fails


def run_cli(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = cli.main(args)
    return code, capsys.readouterr().out


def test_a_failure_after_the_unpacking_says_where_the_files_are_only_by_a_time_stamp_name(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "Zorbald_export.zip"
    archives._write_zip(source, {"a.txt": b"A"})

    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("Zorbald Quixley")

    monkeypatch.setattr("trailden_engine.inventory.build_inventory", broken)
    code, out = run_cli(["inventory", str(source), "--into", str(tmp_path / "20310715T060000Z")], capsys)
    report = json.loads(out)
    assert code == 2
    assert report["error"] == "internal_error"
    assert report["cause_type"] == "RuntimeError"
    assert report["unpacked_files_kept"] is True
    assert report["unpacked_folder"] == "20310715T060000Z"
    assert (tmp_path / "20310715T060000Z" / "a.txt").exists()  # it is really still there
    assert "Zorbald" not in out

    code, out = run_cli(["inventory", str(source), "--into", str(tmp_path / "Zyphox_into")], capsys)
    report = json.loads(out)
    assert report["unpacked_files_kept"] is True
    assert report["unpacked_folder"] is None  # a name somebody chose is never printed
    assert "Zyphox" not in out
    assert "Zorbald" not in out


def test_a_stop_during_the_scan_keeps_the_files_and_says_so_and_puts_the_old_handler_back(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "export.zip"
    archives._write_zip(source, {"a.txt": b"A"})

    def stopped(*_args: object, **_kwargs: object) -> None:
        os.kill(os.getpid(), signal.SIGTERM)  # the handler the command installed turns this into SystemExit
        time.sleep(5)

    monkeypatch.setattr("trailden_engine.inventory.build_inventory", stopped)
    before = signal.getsignal(signal.SIGTERM)
    code, out = run_cli(["inventory", str(source), "--into", str(tmp_path / "20310715T060000Z")], capsys)
    assert code == 128 + signal.SIGTERM
    report = json.loads(out)
    assert report["error"] == "interrupted"
    assert report["unpacked_files_kept"] is True
    assert report["unpacked_folder"] == "20310715T060000Z"
    assert signal.getsignal(signal.SIGTERM) is before


def test_a_refused_archive_says_nothing_about_kept_files(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "evil.zip"
    archives.HOSTILE["traversal"](source)
    code, out = run_cli(["inventory", str(source), "--into", str(tmp_path / "20310715T060000Z")], capsys)
    assert code == 2
    assert "unpacked_files_kept" not in json.loads(out)


# ------------------------------------------------------------------ the archive's path on standard input


def with_stdin(monkeypatch: pytest.MonkeyPatch, data: bytes) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))


def test_the_archive_path_can_come_on_standard_input(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Review 1-4, A10/N5: ops/inventory.sh gives the path there, so that the ZIP's name is on no command line
    (systemd writes a transient unit's command line to its journal). The path is taken byte for byte."""
    source = tmp_path / "export_Zorbald é\n.zip"  # spaces, a non-ASCII letter, even a line break
    archives._write_zip(source, {"activities.csv": b"Distance,Elapsed Time\n1,2\n3,4\n5,6\n"})
    with_stdin(monkeypatch, os.fsencode(source))
    code, out = run_cli(["inventory", "--archive-from-stdin", "--into", str(tmp_path / "20310715T060000Z")],
                        capsys)
    assert code == 0, out
    assert (tmp_path / "20310715T060000Z" / "activities.csv").is_file()
    assert "Zorbald" not in out


@pytest.mark.parametrize("stdin", [b"", b"/a\0b.zip", b"/" + b"a" * 4096])
def test_no_usable_path_on_standard_input_is_a_usage_error(
        stdin: bytes, tmp_path: Path, capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch) -> None:
    with_stdin(monkeypatch, stdin)
    with pytest.raises(SystemExit) as caught:
        cli.main(["inventory", "--archive-from-stdin", "--into", str(tmp_path / "out")])
    captured = capsys.readouterr()
    assert caught.value.code == 2
    assert captured.out == ""
    assert captured.err.strip() == "trailden-engine: usage error (see --help)"


def test_an_archive_both_ways_or_neither_way_is_a_usage_error(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    with_stdin(monkeypatch, b"/x.zip")
    for args in (["inventory", "/y.zip", "--archive-from-stdin", "--into", str(tmp_path / "out")],
                 ["inventory", "--into", str(tmp_path / "out")]):
        with pytest.raises(SystemExit) as caught:
            cli.main(args)
        assert caught.value.code == 2
    assert capsys.readouterr().out == ""
