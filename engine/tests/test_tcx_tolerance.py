"""The TCX reader reads past white space and byte order marks before the XML declaration (importer part 2):
Strava's TCX export writes them (all 16 of Ákos' TCX files, dry run of 9 Dec). Known answers: the file reads
exactly as it does without the prefix; everything else before the declaration is refused as before, and the
GPX reader is not changed. Every value is made up."""

from __future__ import annotations

import gzip
from datetime import UTC, datetime

import numpy as np
import pytest

from trailden_engine.errors import EngineError
from trailden_engine.loading import load_bytes
from trailden_engine.pipeline import read_activity
from trailden_engine.readers import xmlsafe
from trailden_engine.testing.synth import Leg, Pause, Scenario, to_gpx, to_tcx

BOM = xmlsafe.BOM
SCENARIO = Scenario((Leg(600, 3.0, 150, cadence=82, climb_m=20.0), Pause(60), Leg(300, 3.3, 160)), "running",
                    start=datetime(2031, 3, 1, 6, 0, tzinfo=UTC), origin=(10.0, 10.0))
TCX = to_tcx(SCENARIO)
GPX = to_gpx(SCENARIO)


def code_of(data: bytes) -> str:
    try:
        read_activity(data)
    except EngineError as error:
        return error.code.value
    return "ok"


def same_reading(data: bytes, plain: bytes) -> bool:
    """The file read with its prefix is the file read without it, but for the sha256 (of the bytes as they
    came) and the gzip flag."""
    one, two = read_activity(data), read_activity(plain)
    streams_equal = (one.streams.start_epoch == two.streams.start_epoch
                     and np.array_equal(one.streams.active, two.streams.active)
                     and one.streams.channels.keys() == two.streams.channels.keys()
                     and all(np.array_equal(values, two.streams.channels[name], equal_nan=True)
                             for name, values in one.streams.channels.items()))
    return (streams_equal and one.summary == two.summary and one.sport == two.sport
            and one.sport_family == two.sport_family and one.indoor == two.indoor
            and one.utc_offset_min == two.utc_offset_min)


@pytest.mark.parametrize("prefix", [
    b" ",
    b"          ",  # Strava's: spaces
    b"\r\n\t \r\n",  # line ends and tabs
    BOM + b"  ",  # a BOM at the very start, then spaces
    b"  " + BOM,  # a BOM after spaces
    BOM + BOM,  # two BOMs
    b"\n" * 3000,  # long, and the root element still where the loader looks for it (the first 4 KB)
], ids=["one_space", "spaces", "line_ends_and_tabs", "bom_then_spaces", "spaces_then_bom", "two_boms",
        "3000_bytes"])
def test_a_tcx_with_the_prefix_reads_as_it_does_without_it(prefix: bytes) -> None:
    data = prefix + TCX
    assert code_of(TCX) == "ok"
    assert same_reading(data, TCX)
    assert same_reading(gzip.compress(data, mtime=0), TCX)
    # The file's identity is of its bytes as they came: leaving the prefix out changes nothing stored.
    assert read_activity(data).identity.sha256 == load_bytes(data).sha256 != load_bytes(TCX).sha256


@pytest.mark.parametrize(("data", "code"), [
    (b"\n" * 5000 + TCX, "unknown_format"),  # the loader finds no root in the first 4 KB: as before
    (b"   " + TCX[: len(TCX) // 2], "xml_malformed"),  # damaged behind the prefix
    (b"  <!-- a comment -->" + TCX, "xml_malformed"),  # something else before the declaration
    (b"\xc2\xa0" + TCX, "unknown_format"),  # a no-break space is not white space to XML
    (b"x" + TCX, "unknown_format"),
    (b"   " + GPX, "xml_malformed"),  # the GPX reader is not changed
    (b"  " + BOM + GPX, "xml_malformed"),
], ids=["over_4_kb", "damaged_after", "comment_first", "no_break_space", "junk", "gpx_spaces", "gpx_bom"])
def test_everything_else_before_the_declaration_is_refused_as_before(data: bytes, code: str) -> None:
    assert code_of(data) == code


def test_the_harmless_cases_read_as_before() -> None:
    # One BOM right before the declaration, and white space before a document without one: always read.
    assert same_reading(BOM + TCX, TCX)
    bare = TCX.split(b"\n", 1)[1]
    assert bare.lstrip().startswith(b"<TrainingCenterDatabase")
    assert code_of(b"   " + bare) == "ok"
    assert xmlsafe.from_declaration(BOM + TCX) == BOM + TCX
    assert xmlsafe.from_declaration(b"   " + bare) == b"   " + bare


def test_the_prefix_rule_is_one_for_the_reader_and_the_diagnosis() -> None:
    from trailden_engine import diagnosis

    assert diagnosis.MAX_PREFIX_BYTES == xmlsafe.MAX_PREFIX_BYTES
    for prefix in (b"  ", b"  " + BOM, BOM + BOM, b"\t\n"):
        found = xmlsafe.refused_prefix(prefix + TCX)
        assert found is not None
        assert found.end == len(prefix)
        assert diagnosis.without_prefix(prefix + TCX) == TCX
    assert xmlsafe.refused_prefix(TCX) is None
    assert xmlsafe.refused_prefix(BOM + TCX) is None
    # At most 4 KB of it: Strava's is some spaces.
    assert xmlsafe.refused_prefix(b"\n" * 4096 + TCX) == xmlsafe.RefusedPrefix(4096, bom=False)
    assert xmlsafe.refused_prefix(b"\n" * 4097 + TCX) is None
