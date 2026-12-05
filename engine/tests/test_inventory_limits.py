"""The caps that keep one odd file from filling the memory or the time of an inventory run: FIT files that are
too big to decode, JSON that has too many values, CSV with enormous lines and rows, and the number of
groups."""

from __future__ import annotations

import gzip
import io
import json
import time
from pathlib import Path

import pytest

from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.inventory import build_inventory, csvscan, jsonscan, scan
from trailden_engine.inventory.skip import ScanSkip
from trailden_engine.readers.fit import decode_fit
from trailden_engine.testing import archives


def opener(data: bytes):  # type: ignore[no-untyped-def]
    return lambda: io.BytesIO(data)


# ------------------------------------------------------------------ FIT files that are too big


def test_a_fit_over_the_size_cap_is_counted_as_too_large_and_never_decoded(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = archives.activity_fit(seconds=300)
    root = tmp_path / "tree"
    root.mkdir()
    (root / "big.fit").write_bytes(data)
    (root / "big.fit.gz").write_bytes(gzip.compress(data))  # small on disk, over the cap once unpacked
    (root / "small.fit").write_bytes(archives.other_fit("goals"))

    monkeypatch.setattr(scan, "FIT_MAX_BYTES", len(data) - 1)
    real = scan.decode_fit
    decoded: list[int] = []

    def counting(payload: bytes, **kwargs: int | None) -> object:
        decoded.append(len(payload))
        return real(payload, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(scan, "decode_fit", counting)
    inventory = build_inventory(root)
    assert inventory.fit.not_readable == {"too_large": 2}
    assert decoded == [len(archives.other_fit("goals"))]  # only the small one was decoded
    assert inventory.fit.files == 3
    assert [row.fit_type for row in inventory.fit.types] == ["goals"]


def test_a_gpx_or_tcx_over_the_size_cap_is_counted_as_too_large(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    gpx = archives.activity_gpx(seconds=300)
    (root / "big.gpx").write_bytes(gpx)
    (root / "big.tcx.gz").write_bytes(gzip.compress(archives.activity_tcx(seconds=300)))
    (root / "small.gpx").write_bytes(archives.activity_gpx(seconds=5))
    monkeypatch.setattr(scan, "XML_MAX_BYTES", len(gpx) - 1)
    inventory = build_inventory(root)
    assert inventory.gpx.not_read == {"too_large": 1}
    assert (inventory.gpx.files, inventory.gpx.read) == (2, 1)
    assert inventory.tcx.not_read == {"too_large": 1}


def test_the_caps_are_what_the_readme_says() -> None:
    assert scan.FIT_MAX_BYTES == 32 * 1024 * 1024
    assert scan.XML_MAX_BYTES == 64 * 1024 * 1024
    assert scan.FIT_MAX_MESSAGES == 500_000
    assert jsonscan.MAX_NODES == 2_000_000
    assert jsonscan.MAX_JSON_BYTES == 48 * 1024 * 1024
    assert csvscan.MAX_CELLS == 400
    assert csvscan.MAX_LINE_CHARS == 1 << 20


def test_a_fit_with_more_messages_than_the_cap_stops_decoding_at_the_cap() -> None:
    data = archives.activity_fit(seconds=300)
    records = len(decode_fit(data)["record_mesgs"])
    assert records == 301
    with pytest.raises(EngineError) as caught:
        decode_fit(data, max_messages=100)
    assert caught.value.code is ErrorCode.FIT_TOO_MANY_MESSAGES
    assert caught.value.counts == {"limit_messages": 100}
    assert len(decode_fit(data, max_messages=10_000)["record_mesgs"]) == records  # under the cap: the same


def test_a_fit_with_too_many_messages_is_counted_as_too_large(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    (root / "long.fit").write_bytes(archives.activity_fit(seconds=300))
    monkeypatch.setattr(scan, "FIT_MAX_MESSAGES", 100)
    assert build_inventory(root).fit.not_readable == {"too_large": 1}


# ------------------------------------------------------------------ JSON with too many values


def test_a_json_walk_stops_at_the_value_budget_and_says_so() -> None:
    document = {"items": list(range(jsonscan.MAX_NODES + 500_000))}
    started = time.monotonic()
    shape = jsonscan.shape_of(document)
    assert time.monotonic() - started < 20
    assert shape.nodes_capped
    assert shape.truncated
    assert set(shape.paths) == {"$", "$.items", "$.items[]"}


def test_a_json_under_the_budget_is_not_marked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jsonscan, "MAX_NODES", 1000)
    shape = jsonscan.shape_of({"items": list(range(500))})
    assert not shape.nodes_capped
    assert not shape.truncated


def test_the_report_says_that_a_file_was_read_only_up_to_the_budget(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jsonscan, "MAX_NODES", 100)
    root = tmp_path / "tree"
    root.mkdir()
    (root / "records.json").write_text(json.dumps({"items": list(range(500))}))
    inventory = build_inventory(root)
    assert inventory.json[0].nodes_capped_in_some_file
    assert "more values than are read" in " ".join(inventory.to_text().split())


def test_a_long_flat_list_of_objects_does_not_build_all_its_children_at_once() -> None:
    shape = jsonscan.shape_of([{"distance": 1, "name": "x"} for _ in range(50_000)])
    assert shape.paths["$[].distance"].types == {"number": 50_000}
    assert not shape.truncated


# ------------------------------------------------------------------ CSV with enormous lines and rows


def test_a_csv_line_over_the_cap_is_not_held_in_memory() -> None:
    line = b"a," * (csvscan.MAX_LINE_CHARS // 2 + 10)  # a bit over one MiB of text
    with pytest.raises(ScanSkip) as caught:
        csvscan.scan_csv(opener(b"x,y\n1,2\n" + line + b"\n"))
    assert caught.value.code == "csv_unreadable"


def test_a_line_just_under_the_cap_is_read() -> None:
    line = b"a," * (csvscan.MAX_LINE_CHARS // 2 - 10)
    shape = csvscan.scan_csv(opener(b"x,y\n1,2\n" + line + b"\n"))
    assert shape.rows == 3


def test_only_the_first_cells_of_a_sampled_row_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(csvscan, "MAX_CELLS", 5)
    names = ["Distance", "Elapsed Time", "Heart Rate", "Moving Time", "Calories", "Steps", "Weight", "Height"]
    rows = "\n".join(",".join(str(n + row) for n in range(8)) for row in range(4))
    shape = csvscan.scan_csv(opener((",".join(names) + "\n" + rows + "\n").encode()))
    assert shape.columns == 8
    assert shape.header_cells == 8
    assert shape.header == tuple(names[:5])  # only five cells were kept, and they are shown
    assert shape.header_confirmed


def test_a_very_wide_file_is_read_in_bounded_time_and_its_header_is_cut() -> None:
    cells = 20_000
    row = ",".join(str(n) for n in range(cells))
    data = "\n".join(["," .join(f"Zorbald{n}" for n in range(cells)), *([row] * 60)]).encode()
    started = time.monotonic()
    shape = csvscan.scan_csv(opener(data))
    assert time.monotonic() - started < 20
    assert shape.columns == cells
    assert len(shape.header) == csvscan.MAX_SHOWN_CELLS
    assert all(cell.startswith("<cell") for cell in shape.header)


# ------------------------------------------------------------------ grouping


def test_files_of_one_shape_are_one_group_and_found_without_comparing_with_the_others(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    for number in range(400):
        record = {"items": [{"distance": number, "name": "x"}]}
        (root / f"records_{number}.json").write_text(json.dumps(record))
    inventory = build_inventory(root)
    [group] = inventory.json
    assert group.files == 400
    assert not group.merged_over_group_cap


def test_a_pattern_has_a_cap_on_its_groups_and_the_rest_is_merged_and_flagged(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    words = sorted(["distance", "duration", "speed", "cadence", "calories", "steps", "weight", "height",
                    "stress", "score", "pulse", "sleep", "water", "yoga", "zone", "swim", "track", "load"])
    for number in range(40):
        # 40 files with very different sets of keys: more shapes than the cap of 16
        names = [f"{words[(number + step) % 18]}Total" for step in range(1 + number % 5)]
        extra = [f"{words[number % 18]}Count", f"{words[number // 3]}Sum"]
        document = {name: number for name in [*names, *extra]}
        (root / f"records_{number}.json").write_text(json.dumps(document))
    inventory = build_inventory(root)
    assert len(inventory.json) <= scan.MAX_JSON_GROUPS_PER_PATTERN
    assert sum(group.files for group in inventory.json) == 40
    assert any(group.merged_over_group_cap for group in inventory.json)
    assert "were merged into this group" in " ".join(inventory.to_text().split())


def test_groups_beyond_the_global_caps_are_counted_not_listed(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scan, "MAX_JSON_GROUPS", 2)
    monkeypatch.setattr(scan, "MAX_CSV_GROUPS", 2)
    root = tmp_path / "tree"
    root.mkdir()
    for name in ("records", "reports", "sessions", "settings"):
        (root / f"{name}.json").write_text(json.dumps({"distance": 1}))
    for number in range(4):
        (root / f"records_{number}.csv").write_text(
            ",".join(f"Distance{'x' * number}" for _ in range(number + 1)) + "\n"
            + "\n".join(",".join("1" for _ in range(number + 1)) for _ in range(3)) + "\n")
    inventory = build_inventory(root)
    assert len(inventory.json) == 2
    assert inventory.json_files_over_group_cap == 2
    assert len(inventory.csv) == 2
    assert inventory.csv_files_over_group_cap == 2
    text = " ".join(inventory.to_text().split())
    assert "2 more JSON files beyond the limit of 1,000 groups" in text
    assert "2 more CSV files of shapes beyond the limit of 2,000 groups" in text
