"""The unpacker: every refusal by its code, with nothing left behind, and the files it writes."""

from __future__ import annotations

import errno
import gzip
import io
import json
import os
import shutil
import stat
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from trailden_engine import archive as archive_module
from trailden_engine.archive import (
    DEFAULT_LIMITS,
    MIB,
    ArchiveError,
    ArchiveErrorCode,
    ArchiveLimits,
    open_binary,
    unpack,
)
from trailden_engine.testing import archives
from trailden_engine.testing.archives import FINE, HOSTILE, TEST_LIMITS

Code = ArchiveErrorCode

EXPECTED = {
    "bomb": Code.RATIO_TOO_HIGH,
    "lying_unpacked_size_small": Code.ARCHIVE_CORRUPT,
    "lying_unpacked_size_big": Code.SIZE_MISMATCH,
    "lying_packed_size_small": Code.ARCHIVE_CORRUPT,
    "lying_packed_size_hides_a_bomb": Code.RATIO_TOO_HIGH,
    "traversal": Code.PATH_TRAVERSAL,
    "traversal_inside": Code.PATH_TRAVERSAL,
    "dot_part": Code.PATH_TRAVERSAL,
    "absolute": Code.PATH_ABSOLUTE,
    "backslash": Code.PATH_BACKSLASH,
    "drive": Code.PATH_DRIVE,
    "drive_relative": Code.PATH_DRIVE,
    "control_character": Code.NAME_CONTROL_CHARACTER,
    "newline": Code.NAME_CONTROL_CHARACTER,
    "bidi_override": Code.NAME_CONTROL_CHARACTER,
    "name_too_long": Code.NAME_TOO_LONG,
    "path_too_long": Code.NAME_TOO_LONG,
    "empty_part": Code.PATH_INVALID,
    "symlink": Code.ENTRY_SYMLINK,
    "device": Code.ENTRY_SPECIAL,
    "fifo": Code.ENTRY_SPECIAL,
    "encrypted": Code.ENTRY_ENCRYPTED,
    "duplicate": Code.ENTRY_DUPLICATE,
    "case_collision": Code.ENTRY_CASE_COLLISION,
    "case_collision_in_a_parent": Code.ENTRY_CASE_COLLISION,
    "unicode_form_collision": Code.ENTRY_CASE_COLLISION,
    "file_and_folder": Code.ENTRY_CONFLICT,
    "too_deep": Code.NESTING_TOO_DEEP,
    "too_many_members": Code.TOO_MANY_MEMBERS,
    "shared_total": Code.TOTAL_TOO_LARGE,
    "member_too_large": Code.MEMBER_TOO_LARGE,
    "non_utf8_flagged": Code.NAME_NOT_UTF8,
}


def make(name: str, tmp_path: Path) -> tuple[Path, Path, Path]:
    """(the archive, the target folder, the folder that must stay empty)."""
    source = tmp_path / "inbox"
    source.mkdir()
    archive = source / f"{name}.zip"
    {**HOSTILE, **FINE}[name](archive)
    work = tmp_path / "work"
    work.mkdir()
    return archive, work / "unpacked", work


def limits_for(name: str) -> ArchiveLimits:
    # A total smaller than the two nested ZIPs together; everything else as the archives were built for.
    return replace(TEST_LIMITS, max_total_bytes=5 * MIB) if name == "shared_total" else TEST_LIMITS


def test_every_hostile_archive_has_an_expected_refusal() -> None:
    assert set(EXPECTED) == set(HOSTILE)


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_refusal_has_a_fixed_code_and_leaves_nothing_behind(name: str, tmp_path: Path) -> None:
    archive, target, work = make(name, tmp_path)
    with pytest.raises(ArchiveError) as caught:
        unpack(archive, target, limits_for(name))
    assert caught.value.code is EXPECTED[name]
    assert not target.exists()
    assert list(work.iterdir()) == []  # not even the hidden temporary folder
    # Nothing was written anywhere else either ("../evil.txt" must not have landed beside the target).
    assert sorted(path.name for path in tmp_path.iterdir()) == ["inbox", "work"]
    assert [path.name for path in (tmp_path / "inbox").iterdir()] == [archive.name]


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_a_refusal_is_a_report_of_codes_and_numbers(name: str, tmp_path: Path) -> None:
    archive, target, _ = make(name, tmp_path)
    with pytest.raises(ArchiveError) as caught:
        unpack(archive, target, limits_for(name))
    report = caught.value.report()
    assert report["error"] == EXPECTED[name].value
    assert isinstance(report["rule"], str)
    assert all(type(value) is int for value in caught.value.counts.values())
    assert "depth" in caught.value.counts  # where in the ZIPs-in-ZIPs it happened
    for member_name in ("evil", "secret", "zeros", "data.bin", "caf", "level", "file1"):
        assert member_name not in json.dumps(report)  # no member name is ever quoted


def test_a_refusal_for_a_limit_names_the_flag_that_raises_it() -> None:
    expected = {
        Code.TOO_MANY_MEMBERS: "--max-members", Code.TOTAL_TOO_LARGE: "--max-total-gb",
        Code.MEMBER_TOO_LARGE: "--max-member-gb", Code.RATIO_TOO_HIGH: "--max-ratio",
    }
    for code, flag in expected.items():
        assert ArchiveError(code).report()["raise_with"] == flag
    assert ArchiveError(Code.PATH_TRAVERSAL).report()["raise_with"] is None
    assert set(archive_module.RULES) == set(Code)  # every code has its sentence


def test_error_counts_are_whole_numbers_only() -> None:
    with pytest.raises(TypeError):
        ArchiveError(Code.INTERNAL, {"name": "a value"})  # type: ignore[dict-item]
    with pytest.raises(TypeError):
        ArchiveError(Code.INTERNAL, {"has space": 1})


def test_lying_packed_size_passes_the_header_check_and_is_stopped_while_streaming(tmp_path: Path) -> None:
    archive, target, _ = make("lying_packed_size_hides_a_bomb", tmp_path)
    with zipfile.ZipFile(archive) as zipped:
        info = zipped.infolist()[0]
    # The header alone looks harmless: that is the point of the test.
    assert info.file_size < info.compress_size * TEST_LIMITS.max_ratio
    with pytest.raises(ArchiveError) as caught:
        unpack(archive, target, TEST_LIMITS)
    assert caught.value.code is Code.RATIO_TOO_HIGH
    assert caught.value.counts["ratio"] > TEST_LIMITS.max_ratio


def test_the_unpacked_tree_has_the_files_and_no_executable_bits(tmp_path: Path) -> None:
    source = tmp_path / "in.zip"
    archives._zip_raw(source, [
        (archives._member("top.txt", mode=0o100755), b"one"),
        (archives._member("dir/sub/deep.txt"), b"two"),
        (archives._member("empty/"), b""),
    ])
    result = unpack(source, tmp_path / "out", TEST_LIMITS)
    assert (tmp_path / "out/top.txt").read_bytes() == b"one"
    assert (tmp_path / "out/dir/sub/deep.txt").read_bytes() == b"two"
    assert (tmp_path / "out/empty").is_dir()
    assert not (tmp_path / "out/top.txt").stat().st_mode & stat.S_IXUSR  # the ZIP's mode bits are ignored
    # members: two files, the folder entry, and the two folders "dir" and "dir/sub" that only deep.txt implies
    assert (result.files, result.folders, result.members) == (2, 1, 5)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["in.zip", "out"]  # no temporary folder


def test_a_name_that_is_not_utf8_and_not_flagged_is_accepted_and_counted(tmp_path: Path) -> None:
    archive, target, _ = make("non_utf8_unflagged", tmp_path)
    result = unpack(archive, target, TEST_LIMITS)
    assert result.names_not_utf8 == 1
    assert result.files == 1


def test_a_name_that_is_utf8_without_the_flag_is_read_as_utf8(tmp_path: Path) -> None:
    source = tmp_path / "in.zip"
    archives._zip_raw(source, [(archives._member("caf_.txt"), b"x")])
    # "caf" + e-acute as UTF-8 (two bytes, so the name grows by one: patch name length fields too)
    raw = source.read_bytes().replace(b"caf_.txt", b"caf\xc3\xa9.txt")
    raw = raw.replace(b"\x08\x00\x00\x00caf", b"\x09\x00\x00\x00caf")  # local header: name length 8 -> 9
    patched = bytearray(raw)
    position = patched.find(b"PK\x01\x02")
    patched[position + 28:position + 30] = (9).to_bytes(2, "little")  # directory entry: name length
    eocd = patched.rfind(b"PK\x05\x06")
    size = int.from_bytes(patched[eocd + 12:eocd + 16], "little") + 1
    patched[eocd + 12:eocd + 16] = size.to_bytes(4, "little")
    offset = int.from_bytes(patched[eocd + 16:eocd + 20], "little") + 1
    patched[eocd + 16:eocd + 20] = offset.to_bytes(4, "little")
    source.write_bytes(bytes(patched))
    result = unpack(source, tmp_path / "out", TEST_LIMITS)
    assert result.names_not_utf8 == 0
    assert (tmp_path / "out" / "café.txt").read_bytes() == b"x"


def test_a_name_with_its_wrong_case_flag_is_the_same_name_nowhere_else(tmp_path: Path) -> None:
    # "A.txt" and "a.txt" in different folders are fine: only the same folder collides.
    source = tmp_path / "in.zip"
    archives._zip_raw(source, [(archives._member("x/A.txt"), b"1"), (archives._member("y/a.txt"), b"2")])
    assert unpack(source, tmp_path / "out", TEST_LIMITS).files == 2


def build_chain(path: Path, levels: int) -> None:
    inner = archives._zip_bytes({"leaf.txt": b"x"})
    for level in range(levels):
        inner = archives._zip_bytes({f"level{level}.zip": inner})
    path.write_bytes(inner)


def test_nesting_is_allowed_down_to_three_levels_and_no_further(tmp_path: Path) -> None:
    ok = tmp_path / "three.zip"
    build_chain(ok, 3)  # the export, and three ZIPs inside it
    result = unpack(ok, tmp_path / "out3", DEFAULT_LIMITS)
    assert result.deepest_nesting == 3
    assert (tmp_path / "out3/level2.zip/level1.zip/level0.zip/leaf.txt").read_bytes() == b"x"
    too_deep = tmp_path / "four.zip"
    build_chain(too_deep, 4)
    with pytest.raises(ArchiveError) as caught:
        unpack(too_deep, tmp_path / "out4", DEFAULT_LIMITS)
    assert caught.value.code is Code.NESTING_TOO_DEEP
    assert not (tmp_path / "out4").exists()


def test_a_zip_inside_the_zip_becomes_a_folder_and_a_fake_one_stays_a_file(tmp_path: Path) -> None:
    source = tmp_path / "in.zip"
    archives._write_zip(source, {"parts/one.zip": archives._zip_bytes({"a.txt": b"A"}),
                                 "parts/fake.zip": b"this is not a zip"})
    result = unpack(source, tmp_path / "out", DEFAULT_LIMITS)
    assert (tmp_path / "out/parts/one.zip/a.txt").read_bytes() == b"A"
    assert (tmp_path / "out/parts/fake.zip").read_bytes() == b"this is not a zip"
    assert (result.nested_archives, result.files) == (1, 2)


def test_a_zip_and_a_folder_with_its_name_collide(tmp_path: Path) -> None:
    source = tmp_path / "in.zip"
    archives._zip_raw(source, [(archives._member("x.zip"), archives._zip_bytes({"a": b"1"})),
                               (archives._member("x.zip/b.txt"), b"2")])
    with pytest.raises(ArchiveError) as caught:
        unpack(source, tmp_path / "out", DEFAULT_LIMITS)
    assert caught.value.code is Code.ENTRY_CONFLICT


def damaged_zip(entries: dict[str, bytes], damage: str) -> bytes:
    """A deflated ZIP with one byte flipped in the data of the member ``damage``."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zipped:
        for name, data in entries.items():
            zipped.writestr(name, data)
    raw = bytearray(buffer.getvalue())
    info = zipfile.ZipFile(io.BytesIO(bytes(raw))).getinfo(damage)
    raw[info.header_offset + 30 + len(damage.encode()) + 5] ^= 0xFF
    return bytes(raw)


def test_a_damaged_zip_inside_the_zip_is_kept_as_a_file_and_counted(tmp_path: Path) -> None:
    """Review 1-4, A6: one damaged ZIP inside the export used to refuse the whole export."""
    good = archives._zip_bytes({"a.txt": b"A"})
    corrupt = damaged_zip({"first.txt": b"one" * 100, "second.txt": b"two" * 100}, "second.txt")
    cut = good[:30]  # starts with the ZIP signature, but there is no end record
    source = tmp_path / "in.zip"
    archives._write_zip(source, {"activities.csv": b"Distance\n1\n2\n", "parts/ok.zip": good,
                                 "parts/Part2.zip": corrupt, "parts/cut.zip": cut})
    result = unpack(source, tmp_path / "out", DEFAULT_LIMITS)
    out = tmp_path / "out"
    assert (out / "parts/ok.zip/a.txt").read_bytes() == b"A"
    assert (out / "parts/Part2.zip").read_bytes() == corrupt  # a file now, byte for byte; nothing unpacked
    assert (out / "parts/cut.zip").read_bytes() == cut
    assert (result.nested_unreadable, result.nested_archives, result.files) == (2, 1, 4)
    assert result.deepest_nesting == 1
    assert sorted(path.name for path in tmp_path.iterdir()) == ["in.zip", "out"]  # no hidden folder left
    from trailden_engine.inventory import build_inventory

    inventory = build_inventory(out, unpacked=result)
    assert inventory.problems["nested_zip_unreadable"] == 2  # the report says so, by its code
    assert "nested_zip_unreadable x2" in inventory.to_text()
    assert inventory.archive.nested_archives == 1


def test_a_damaged_zip_two_levels_down_is_kept_where_it_is(tmp_path: Path) -> None:
    corrupt = damaged_zip({"x.txt": b"x" * 500}, "x.txt")
    middle = archives._zip_bytes({"fine.txt": b"fine", "deep.zip": corrupt})
    source = tmp_path / "in.zip"
    archives._write_zip(source, {"middle.zip": middle})
    result = unpack(source, tmp_path / "out", DEFAULT_LIMITS)
    assert (tmp_path / "out/middle.zip/fine.txt").read_bytes() == b"fine"
    assert (tmp_path / "out/middle.zip/deep.zip").read_bytes() == corrupt
    assert (result.nested_unreadable, result.nested_archives, result.deepest_nesting) == (1, 1, 1)


@pytest.mark.parametrize("inner", ["traversal", "symlink", "too_many_members"])
def test_an_unsafe_name_or_a_limit_inside_a_nested_zip_still_refuses_the_whole_archive(
        inner: str, tmp_path: Path) -> None:
    inside = tmp_path / "inside.zip"
    HOSTILE[inner](inside)
    source = tmp_path / "in.zip"
    archives._write_zip(source, {"a.txt": b"A", "inside.zip": inside.read_bytes()})
    with pytest.raises(ArchiveError) as caught:
        unpack(source, tmp_path / "work" / "out", TEST_LIMITS)
    assert caught.value.code is EXPECTED[inner]
    assert caught.value.counts["depth"] == 1
    assert not (tmp_path / "work").exists() or list((tmp_path / "work").iterdir()) == []


# ------------------------------------------------------------------ reading a member and writing it, apart


def damaged_bzip2(name: str = "data.bin") -> bytes:
    """A ZIP with one bzip2 member whose stream is damaged: reading it raises OSError("Invalid data
    stream")."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_BZIP2) as zipped:
        zipped.writestr(name, b"hello world " * 1000)
    raw = bytearray(buffer.getvalue())
    info = zipfile.ZipFile(io.BytesIO(bytes(raw))).getinfo(name)
    raw[info.header_offset + 30 + len(name) + 4] ^= 0xFF  # the first block's magic number
    return bytes(raw)


def test_a_damaged_member_is_a_damaged_zip_not_a_failed_write(tmp_path: Path) -> None:
    """Review 1-4, A8: an OSError of the reading side (a damaged bzip2 stream) was reported as
    write_failed."""
    source = tmp_path / "in.zip"
    source.write_bytes(damaged_bzip2())
    with pytest.raises(ArchiveError) as caught:
        unpack(source, tmp_path / "work" / "out", DEFAULT_LIMITS)
    assert caught.value.code is Code.ARCHIVE_CORRUPT
    assert caught.value.cause_type == "OSError"
    assert list((tmp_path / "work").iterdir()) == []


def test_a_member_that_cannot_be_opened_is_a_damaged_zip(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "in.zip"
    archives._write_zip(source, {"a.txt": b"A"})

    def bad_offset(*_args: object, **_kwargs: object) -> None:
        raise OSError(22, "Invalid argument")  # a seek to a local header before the start of the file

    monkeypatch.setattr(zipfile.ZipFile, "open", bad_offset)
    with pytest.raises(ArchiveError) as caught:
        unpack(source, tmp_path / "work" / "out", DEFAULT_LIMITS)
    assert caught.value.code is Code.ARCHIVE_CORRUPT


def test_a_local_header_name_that_is_not_utf8_is_a_damaged_zip_not_an_internal_error(tmp_path: Path) -> None:
    """The name in the directory is checked and used; the local header's copy of it only has to match. One
    that is marked UTF-8 and is not raised UnicodeDecodeError (internal_error); zipfile calls any other
    mismatch damage."""
    raw = bytearray(archives._zip_bytes({"café.txt": b"A"}))  # a non-ASCII name: the UTF-8 flag is set
    local = raw.index("café.txt".encode())  # the local header's copy comes first
    raw[local + 4] = 0x28  # "\xc3\x28": not UTF-8
    source = tmp_path / "in.zip"
    source.write_bytes(bytes(raw))
    with pytest.raises(ArchiveError) as caught:
        unpack(source, tmp_path / "work" / "out", DEFAULT_LIMITS)
    assert caught.value.code is Code.ARCHIVE_CORRUPT
    assert caught.value.cause_type == "UnicodeDecodeError"


def test_a_damaged_member_inside_a_nested_zip_keeps_that_zip_as_a_file(tmp_path: Path) -> None:
    source = tmp_path / "in.zip"
    archives._write_zip(source, {"a.txt": b"A", "inner.zip": damaged_bzip2()})
    result = unpack(source, tmp_path / "out", DEFAULT_LIMITS)
    assert (tmp_path / "out/inner.zip").read_bytes() == damaged_bzip2()
    assert result.nested_unreadable == 1


class _FailingSink:
    def __init__(self, handle: int, number: int) -> None:
        os.close(handle)
        self.number = number

    def __enter__(self) -> _FailingSink:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def write(self, _data: bytes) -> int:
        raise OSError(self.number, "refused")


@pytest.mark.parametrize(("number", "code"), [
    (errno.ENOSPC, Code.DISK_SPACE_LOW), (errno.EIO, Code.WRITE_FAILED), (errno.EFBIG, Code.WRITE_FAILED)])
def test_a_failed_write_is_still_a_failed_write(
        number: int, code: ArchiveErrorCode, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "in.zip"
    archives._write_zip(source, {"a.txt": b"A" * 1000})
    monkeypatch.setattr(archive_module.os, "fdopen", lambda handle, _mode: _FailingSink(handle, number))
    with pytest.raises(ArchiveError) as caught:
        unpack(source, tmp_path / "work" / "out", DEFAULT_LIMITS)
    assert caught.value.code is code
    assert list((tmp_path / "work").iterdir()) == []


# ------------------------------------------------------------------ the archive and the target


@pytest.mark.parametrize("kind", ["missing", "text", "empty", "truncated"])
def test_a_file_that_is_not_a_zip(kind: str, tmp_path: Path) -> None:
    source = tmp_path / "not.zip"
    good = archives._zip_bytes({"a.txt": b"hello"})
    if kind == "text":
        source.write_bytes(b"this is just some text " * 100)
    elif kind == "empty":
        source.write_bytes(b"")
    elif kind == "truncated":
        source.write_bytes(good[: len(good) // 2])
    with pytest.raises(ArchiveError) as caught:
        unpack(source, tmp_path / "work" / "out", DEFAULT_LIMITS)
    assert caught.value.code is Code.ARCHIVE_UNREADABLE
    assert not (tmp_path / "work" / "out").exists()
    assert list((tmp_path / "work").iterdir()) == []


def test_the_target_must_be_new_or_empty(tmp_path: Path) -> None:
    source = tmp_path / "in.zip"
    archives._write_zip(source, {"a.txt": b"A"})
    full = tmp_path / "full"
    full.mkdir()
    (full / "mine.txt").write_text("keep me")
    with pytest.raises(ArchiveError) as caught:
        unpack(source, full, DEFAULT_LIMITS)
    assert caught.value.code is Code.TARGET_NOT_EMPTY
    assert [path.name for path in full.iterdir()] == ["mine.txt"]
    assert (full / "mine.txt").read_text() == "keep me"

    a_file = tmp_path / "file"
    a_file.write_text("x")
    link = tmp_path / "link"
    link.symlink_to(tmp_path)
    for refused in (a_file, link):
        with pytest.raises(ArchiveError) as caught:
            unpack(source, refused, DEFAULT_LIMITS)
        assert caught.value.code is Code.TARGET_NOT_EMPTY

    empty = tmp_path / "empty"
    empty.mkdir()
    unpack(source, empty, DEFAULT_LIMITS)  # an empty folder is fine
    assert (empty / "a.txt").read_bytes() == b"A"
    assert not [path for path in tmp_path.iterdir() if path.name.startswith(".")]


def test_not_enough_free_space_is_refused_before_anything_is_written(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "in.zip"
    archives._write_zip(source, {"a.txt": b"A" * 1000})
    monkeypatch.setattr(archive_module.shutil, "disk_usage",
                        lambda _path: shutil._ntuple_diskusage(10_000, 9_000, 500))
    with pytest.raises(ArchiveError) as caught:
        unpack(source, tmp_path / "work" / "out", ArchiveLimits(free_space_reserve_bytes=1000))
    assert caught.value.code is Code.DISK_SPACE_LOW
    assert list((tmp_path / "work").iterdir()) == []


def test_a_killed_or_failed_run_leaves_no_temporary_folder(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "in.zip"
    archives._write_zip(source, {"a.txt": b"A", "b.txt": b"B"})

    def interrupted(*_args: object, **_kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(archive_module, "_copy_member", interrupted)
    with pytest.raises(KeyboardInterrupt):
        unpack(source, tmp_path / "work" / "out", DEFAULT_LIMITS)
    assert list((tmp_path / "work").iterdir()) == []

    def breaks(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("Zorbald Quixley's secret message")

    monkeypatch.setattr(archive_module, "_copy_member", breaks)
    with pytest.raises(ArchiveError) as caught:
        unpack(source, tmp_path / "work" / "out", DEFAULT_LIMITS)
    assert caught.value.code is Code.INTERNAL
    assert caught.value.cause_type == "RuntimeError"
    assert "Zorbald" not in str(caught.value) + json.dumps(caught.value.report())
    assert list((tmp_path / "work").iterdir()) == []


def test_the_limits_can_be_raised_from_the_command_line_flags() -> None:
    raised = DEFAULT_LIMITS.with_overrides(members=10, total_gb=2, member_gb=1, ratio=9)
    assert (raised.max_members, raised.max_total_bytes, raised.max_member_bytes, raised.max_ratio) == (
        10, 2 * 1024**3, 1024**3, 9)
    assert DEFAULT_LIMITS.with_overrides() == DEFAULT_LIMITS


# ------------------------------------------------------------------ reading a .gz without unpacking it


def test_a_gz_is_read_through_gzip_and_a_plain_file_as_it_is(tmp_path: Path) -> None:
    packed = tmp_path / "a.csv.gz"
    packed.write_bytes(gzip.compress(b"a,b\n1,2\n"))
    plain = tmp_path / "a.csv"
    plain.write_bytes(b"a,b\n1,2\n")
    for path in (packed, plain):
        with open_binary(path, DEFAULT_LIMITS) as stream:
            assert stream.read() == b"a,b\n1,2\n"


def read_all(path: Path, limits: ArchiveLimits) -> int:
    total = 0
    with open_binary(path, limits) as stream:
        while chunk := stream.read(MIB):
            total += len(chunk)
    return total


def test_a_gz_bomb_is_stopped_by_the_ratio_and_the_size_caps(tmp_path: Path) -> None:
    bomb = tmp_path / "bomb.gz"
    bomb.write_bytes(gzip.compress(b"\0" * (20 * MIB)))
    with pytest.raises(ArchiveError) as caught:
        read_all(bomb, TEST_LIMITS)
    assert caught.value.code is Code.RATIO_TOO_HIGH
    big = tmp_path / "big.gz"
    big.write_bytes(gzip.compress(os.urandom(3 * MIB)))
    with pytest.raises(ArchiveError) as caught:
        read_all(big, replace(TEST_LIMITS, max_member_bytes=MIB))
    assert caught.value.code is Code.MEMBER_TOO_LARGE


def test_a_damaged_gz_is_a_code_not_an_exception(tmp_path: Path) -> None:
    damaged = tmp_path / "damaged.gz"
    damaged.write_bytes(gzip.compress(os.urandom(5000))[:-30])
    with pytest.raises(ArchiveError) as caught:
        read_all(damaged, DEFAULT_LIMITS)
    assert caught.value.code is Code.ARCHIVE_CORRUPT
