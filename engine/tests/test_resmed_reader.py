"""The nights of a made-up ResMed card: what was put on it comes out, to the second and the event, also over a
clock change; and a card that is odd, damaged or hostile."""

from __future__ import annotations

import json
import time
import tracemalloc
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from trailden_engine.cli import main
from trailden_engine.readers import edf as edf_reader
from trailden_engine.readers import resmed
from trailden_engine.readers.resmed import (
    CardCode,
    CardError,
    CardNight,
    CardReading,
    EventKind,
    event_start_s,
    find_card,
    read_card,
)
from trailden_engine.readers.resmed_checks import CANT_SAY, CardChecks, check
from trailden_engine.testing.archives import PERSONA
from trailden_engine.testing.cards import (
    ODD_FILES,
    RECORDING_STARTS,
    MadeEvent,
    MadeNight,
    MadeUse,
    Note,
    Signal,
    Sparse,
    build_card_archive,
    card_files,
    edf_bytes,
    events_file,
    flow_file,
    plan_nights,
    write_card,
    write_tree,
)

HOME = ZoneInfo("Europe/Budapest")
EVENING = date(2031, 7, 15)
FOLDER = "DATALOG/20310715"
NIGHT = MadeNight(EVENING, (
    MadeUse(datetime(2031, 7, 15, 22, 31, 7), 187,
            (MadeEvent("Obstructive apnea", 600, 14), MadeEvent("Hypopnea", 4000, 21),
             MadeEvent("Arousal", 4100, 9))),
    MadeUse(datetime(2031, 7, 16, 2, 2, 30), 251, (MadeEvent("Central apnea", 77, 11),
                                                    MadeEvent("Apnea", 9000, 12))),
))


def read(root: Path, *nights: MadeNight, change: Callable[[dict[str, bytes | Sparse]], object] | None = None,
         top: str = "") -> CardReading:
    files = card_files(nights, sparse=True, top=top)
    if change is not None:
        change(files)
    write_tree(root, files)
    return read_card(root, HOME)


def only(reading: CardReading) -> CardNight:
    [night] = reading.nights
    return night


def uses(night: CardNight) -> list[tuple[int, int]]:
    return [(use.start_s, use.length_s) for use in night.uses]


def events(night: CardNight) -> list[tuple[str, int, int]]:
    return [(event.kind.value, event.at_s, event.length_s) for event in night.events]


# ------------------------------------------------------------------ what was put in comes out


def test_a_night_to_the_second_and_the_event(tmp_path: Path) -> None:
    reading = read(tmp_path, NIGHT, top="card/")
    night = only(reading)
    assert night.day == date(2031, 7, 16)  # the day he woke up
    assert night.began_at == datetime(2031, 7, 15, 20, 31, 7, tzinfo=UTC)
    second = 3 * 3600 + 31 * 60 + 23
    assert uses(night) == [(0, 187 * 60), (second, 251 * 60)]
    assert night.use_s == (187 + 251) * 60
    assert events(night) == [("obstructive_apnea", 600, 14), ("hypopnea", 4000, 21), ("arousal", 4100, 9),
                             ("central_apnea", second + 77, 11), ("apnea", second + 9000, 12)]
    assert night.whole
    machine = night.machine
    assert machine is not None
    assert (machine.use_min, machine.events_per_hour) == (438, 0.5)  # 4 events in 7.3 hours
    assert (machine.leak_median, machine.leak_95) == (1.2, 14.4)  # 0.02 and 0.24 litres a second
    assert machine.by_kind == {EventKind.OBSTRUCTIVE_APNEA: 0.1, EventKind.CENTRAL_APNEA: 0.1,
                               EventKind.APNEA: 0.1, EventKind.HYPOPNEA: 0.1, EventKind.AROUSAL: 0.1}
    assert machine.mask_on_min == (631, 842)
    assert (reading.night_folders, reading.empty_folders, reading.recordings, reading.empty_recordings) == (
        1, 0, 2, 0)
    assert not reading.files_left_out
    assert not reading.files_cut_short
    assert not reading.nights_left_out


def truth(made: MadeNight) -> tuple[list[tuple[int, int]], list[tuple[str, int, int]]]:
    """A made-up night as the reader must give it back, worked out here on its own (in UTC throughout)."""
    lasting = [use for use in made.uses if use.minutes]
    starts = [use.start.replace(tzinfo=HOME).astimezone(UTC) for use in lasting]
    after = [round((start - starts[0]).total_seconds()) for start in starts]
    return ([(s, use.minutes * 60) for s, use in zip(after, lasting, strict=True)],
            sorted(((event.text.lower().replace(" ", "_"), s + round(event.at_s), round(event.length_s))
                    for s, use in zip(after, lasting, strict=True) for event in use.events),
                   key=lambda event: (event[1], event[0])))


def test_a_year_of_nights_and_what_the_machine_says_of_them(tmp_path: Path) -> None:
    """Not within a week of a clock change: those have tests of their own."""
    made = [night for night in plan_nights(3, date(2031, 1, 1), 365)
            if (night.evening.month, night.evening.day // 23) not in ((3, 1), (10, 1))]
    reading = read(tmp_path, *made)
    full = [night for night in made if any(use.minutes for use in night.uses)]
    assert len(full) > 280
    assert [night.day for night in reading.nights] == [night.evening + timedelta(days=1) for night in full]
    for night, wanted in zip(reading.nights, full, strict=True):
        own_uses, own_events = truth(wanted)
        same = uses(night) == own_uses and events(night) == own_events and night.whole
        assert same, wanted.evening
    assert reading.empty_folders == sum(not night.uses for night in made) > 0
    assert reading.recordings == sum(len(night.uses) for night in made)
    assert reading.empty_recordings == sum(not use.minutes for night in made for use in night.uses) > 0
    checks = check(reading.nights)
    for fit in (checks.hours, checks.per_hour, checks.per_machine_hour, *checks.by_kind.values()):
        assert (fit.near, fit.nearly, fit.further, fit.not_compared) == (len(full), 0, 0, 0)
    assert checks.mask_on.further == checks.mask_on.nearly == 0
    assert checks.event_files.further == checks.event_files.nearly == 0
    assert checks.event_time_is == "its end"
    assert (checks.without_a_summary_day, checks.not_whole, checks.outside_noon_to_noon,
            checks.overlapping_uses, checks.events_outside_the_uses) == (0, 0, 0, 0, 0)
    assert checks.several_uses == sum(len(truth(night)[0]) > 1 for night in full)


# ------------------------------------------------------------------ which day


def test_the_folder_decides_what_belongs_together(tmp_path: Path) -> None:
    after_midnight = MadeNight(date(2031, 7, 1), (MadeUse(datetime(2031, 7, 2, 0, 40), 300),))
    long_gap = MadeNight(date(2031, 7, 3), (MadeUse(datetime(2031, 7, 3, 21, 0), 60),
                                            MadeUse(datetime(2031, 7, 4, 8, 30), 90)))
    nap_before = MadeNight(date(2031, 7, 5), (MadeUse(datetime(2031, 7, 5, 14, 0), 45),
                                              MadeUse(datetime(2031, 7, 5, 23, 0), 420)))
    nap_alone = MadeNight(date(2031, 7, 8), (MadeUse(datetime(2031, 7, 8, 15, 0), 50),))
    reading = read(tmp_path, after_midnight, long_gap, nap_before, nap_alone)
    assert [(night.day.day, len(night.uses)) for night in reading.nights] == [(2, 1), (4, 2), (6, 2), (9, 1)]


def test_a_start_outside_the_two_dates_of_its_folder_is_left_out(tmp_path: Path) -> None:
    early = MadeUse(datetime(2031, 7, 15, 9, 0), 30)  # the folder's date, before noon: taken, and counted
    wrong = MadeUse(datetime(2031, 7, 17, 0, 10), 30)
    reading = read(tmp_path, MadeNight(EVENING, (early, *NIGHT.uses, wrong)))
    assert len(only(reading).uses) == 3
    assert reading.files_left_out == {CardCode.START_OUTSIDE_THE_NIGHT: 4}  # BRP, PLD, SA2, EVE
    assert check(reading.nights).outside_noon_to_noon == 1


# ------------------------------------------------------------------ the clock changes


def test_a_night_over_the_change_to_summer_time(tmp_path: Path) -> None:
    """30 March 2031: 2:00 becomes 3:00. Seven hours on the mask are seven, though the clock shows eight."""
    night = only(read(tmp_path, MadeNight(date(2031, 3, 29), (
        MadeUse(datetime(2031, 3, 29, 23, 0), 180, (MadeEvent("Hypopnea", 3.5 * 3600 - 1800, 15),)),
        MadeUse(datetime(2031, 3, 30, 3, 5), 240, (MadeEvent("Apnea", 3600, 12),))))))
    assert night.began_at == datetime(2031, 3, 29, 22, 0, tzinfo=UTC)
    assert uses(night) == [(0, 3 * 3600), (3 * 3600 + 300, 4 * 3600)]
    assert events(night) == [("hypopnea", 3 * 3600, 15), ("apnea", 4 * 3600 + 300, 12)]
    assert night.use_s == 7 * 3600


def test_a_night_over_the_change_to_winter_time(tmp_path: Path) -> None:
    """26 October 2031: 3:00 becomes 2:00, so 2:20 comes twice. The first use was still on at the first 2:20:
    the second use began at the second one."""
    night = only(read(tmp_path, MadeNight(date(2031, 10, 25), (
        MadeUse(datetime(2031, 10, 25, 23, 0), 250),  # until 2:10 after the change
        MadeUse(datetime(2031, 10, 26, 2, 20), 240, (MadeEvent("Apnea", 600, 12),))))))
    assert uses(night) == [(0, 250 * 60), (260 * 60, 240 * 60)]
    assert events(night) == [("apnea", 260 * 60 + 600, 12)]


def test_a_start_in_the_hour_that_comes_twice_is_the_first_when_both_are_possible(tmp_path: Path) -> None:
    night = only(read(tmp_path, MadeNight(date(2031, 10, 25), (
        MadeUse(datetime(2031, 10, 25, 23, 0), 60), MadeUse(datetime(2031, 10, 26, 2, 20), 240)))))
    assert uses(night)[1] == (200 * 60, 240 * 60)


def test_a_clock_that_was_not_put_forward_yet(tmp_path: Path) -> None:
    """30 March 2031: the mask came off at 5:00, and by the machine's clock it was on again at 4:10. That
    clock still showed winter time: it was 5:10. So it did for the use after that, and for their events."""
    night = only(read(tmp_path, MadeNight(date(2031, 3, 29), (
        MadeUse(datetime(2031, 3, 29, 23, 0), 300, (MadeEvent("Hypopnea", 4 * 3600, 15),)),
        MadeUse(datetime(2031, 3, 30, 4, 10), 60, (MadeEvent("Apnea", 600, 12),)),
        MadeUse(datetime(2031, 3, 30, 5, 30), 90)))))
    assert night.began_at == datetime(2031, 3, 29, 22, 0, tzinfo=UTC)
    assert uses(night) == [(0, 300 * 60), (310 * 60, 60 * 60), (390 * 60, 90 * 60)]
    assert events(night) == [("hypopnea", 4 * 3600, 15), ("apnea", 310 * 60 + 600, 12)]
    assert night.whole


@pytest.mark.parametrize(("evening", "between_h"), [
    (datetime(2031, 3, 29, 23, 0), 4.5), (datetime(2031, 7, 15, 23, 0), 5.5),
    (datetime(2031, 10, 25, 23, 0), 6.5)])
def test_recordings_over_each_other_by_either_clock_stay_as_written(
        tmp_path: Path, evening: datetime, between_h: float) -> None:
    """From 23:00 for eight hours, and again from 4:30: an hour more or less doesn't explain it."""
    night = only(read(tmp_path, MadeNight(evening.date(), (
        MadeUse(evening, 480), MadeUse(evening + timedelta(hours=5.5), 60)))))
    assert uses(night) == [(0, 480 * 60), (round(between_h * 3600), 60 * 60)]


def test_a_start_in_the_hour_that_does_not_exist(tmp_path: Path) -> None:
    """The machine's clock was not put forward yet: 2:30 is 2:30 of winter time."""
    night = only(read(tmp_path, MadeNight(date(2031, 3, 29), (MadeUse(datetime(2031, 3, 30, 2, 30), 60),))))
    assert night.began_at == datetime(2031, 3, 30, 1, 30, tzinfo=UTC)


# ------------------------------------------------------------------ damaged files


BRP, PLD, SA2 = (f"{FOLDER}/20310715_223107_{kind}.edf" for kind in ("BRP", "PLD", "SA2"))
EVE = f"{FOLDER}/20310715_223111_EVE.edf"


def cut(name: str, keep: int) -> Callable[[dict[str, bytes | Sparse]], None]:
    """The copy of a file stopped after ``keep`` bytes."""
    def change(files: dict[str, bytes | Sparse]) -> None:
        data = files[name]
        files[name] = replace(data, size=keep) if isinstance(data, Sparse) else data[:keep]
    return change


def test_a_flow_file_that_is_cut_off_is_replaced_by_the_one_beside_it(tmp_path: Path) -> None:
    reading = read(tmp_path, NIGHT, change=cut(BRP, 300_000))
    assert uses(only(reading))[0] == (0, 187 * 60)
    assert only(reading).whole
    assert reading.files_cut_short == {CardCode.CUT_OFF: 1}


def test_when_every_file_of_a_recording_is_cut_off_the_longest_counts_and_the_night_is_not_whole(
        tmp_path: Path) -> None:
    def change(files: dict[str, bytes | Sparse]) -> None:
        cut(BRP, 300_000)(files)  # 49 records of 6,002 bytes, and some of the next
        cut(PLD, 90_000)(files)  # 160 of 542 bytes
        del files[SA2]

    night = only(read(tmp_path, NIGHT, change=change))
    assert uses(night)[0] == (0, 160 * 60)
    assert not night.whole


@pytest.mark.parametrize("name", ["empty", "text", "header_cut_off", "header_size_lies", "too_many_signals",
                                  "samples_lie", "a_night_long_record", "records_lie"])
def test_an_odd_recording_file_is_left_out_alone(tmp_path: Path, name: str) -> None:
    build, code = ODD_FILES[name]

    def change(files: dict[str, bytes | Sparse]) -> None:
        for file in (BRP, PLD, SA2):
            files[file] = build(PERSONA)

    reading = read(tmp_path, NIGHT, replace(NIGHT, evening=date(2031, 7, 16), uses=(
        MadeUse(datetime(2031, 7, 16, 23, 0), 400),)), change=change)
    assert [len(night.uses) for night in reading.nights] == [1, 1]
    assert uses(reading.nights[0]) == [(0, 251 * 60)]
    assert not reading.nights[0].whole  # the first use is missing
    assert reading.nights[1].whole
    assert sum(reading.files_left_out.values()) == 3
    assert set(reading.files_left_out) == {code or CardCode.START_NOT_AS_NAMED}


def test_a_header_that_lies_about_how_long_a_record_is_adds_no_use(tmp_path: Path) -> None:
    """Sixty times too long: 187 minutes would be a week. And three times too long, which a night could be."""
    for seconds, code in (("3600", CardCode.RECORD_LENGTH_ODD), ("180", CardCode.RECORD_LENGTH_ODD)):
        def change(files: dict[str, bytes | Sparse], seconds: str = seconds) -> None:
            for file in (BRP, PLD, SA2):
                data = files[file]
                assert isinstance(data, Sparse)
                head = data.head[:244] + seconds.encode().ljust(8) + data.head[252:]
                files[file] = replace(data, head=head)

        reading = read(tmp_path / seconds, NIGHT, change=change)
        assert uses(only(reading)) == [(0, 251 * 60)]
        assert reading.files_left_out == {code: 3}


def test_a_recording_longer_than_a_day_is_left_out(tmp_path: Path) -> None:
    reading = read(tmp_path, MadeNight(EVENING, (MadeUse(datetime(2031, 7, 15, 22, 0), 26 * 60 + 1),)))
    assert reading.nights == []
    assert reading.nights_left_out == {CardCode.NO_RECORDING: 1}
    assert reading.files_left_out == {CardCode.IMPOSSIBLE_LENGTH: 3}
    several = tuple(MadeUse(datetime(2031, 7, 15, 13, n), 900) for n in range(2))
    twice = read(tmp_path / "b", MadeNight(EVENING, several))
    assert twice.nights_left_out == {CardCode.IMPOSSIBLE_LENGTH: 1}


def test_a_night_without_a_usable_recording_is_counted_and_the_others_are_read(tmp_path: Path) -> None:
    short = MadeNight(date(2031, 7, 17), (MadeUse(datetime(2031, 7, 17, 22, 0), 0),))
    broken = MadeNight(date(2031, 7, 18), (MadeUse(datetime(2031, 7, 18, 22, 0), 100),))
    empty = MadeNight(date(2031, 7, 19))

    def change(files: dict[str, bytes | Sparse]) -> None:
        for kind in ("BRP", "PLD", "SA2"):
            files[f"DATALOG/20310718/20310718_220000_{kind}.edf"] = b"Zorbald"

    reading = read(tmp_path, NIGHT, short, broken, empty, change=change)
    assert [night.day for night in reading.nights] == [date(2031, 7, 16)]
    assert reading.nights_left_out == {CardCode.NO_USE: 1, CardCode.NO_RECORDING: 1}
    assert (reading.night_folders, reading.empty_folders) == (4, 1)
    assert reading.empty_recordings == 1


def test_events_that_could_not_be_read_make_the_night_not_whole(tmp_path: Path) -> None:
    start = datetime(2031, 7, 15, 22, 31, 11)
    apnea = Note(596, "Obstructive apnea", 14)
    cases: dict[str, tuple[bytes | None, dict[str, int], int]] = {
        "gone": (None, {}, 2),  # the second use's event file is still there, and it isn't enough
        "not an EDF file": (b"Zorbald", {"left:edf_not_edf": 1}, 2),
        "cut off": (events_file(start, [RECORDING_STARTS, apnea, apnea])[:-40], {"short:cut_off": 1}, 3),
        "no note": (events_file(start, [RECORDING_STARTS, apnea])[:-40] + b"Quixley".ljust(40, b"\0"),
                    {"short:notes_odd": 1}, 2),
        "hours": (events_file(start, [apnea, Note(9, "Hypopnea", 9999)]), {"short:event_odd": 1}, 3),
        "no length": (events_file(start, [apnea, Note(9, "Hypopnea")]), {"short:event_odd": 1}, 3),
        "after days": (events_file(start, [apnea, Note(999_999, "Hypopnea", 9)]), {"short:event_odd": 1}, 3),
        "another text": (events_file(start, [apnea, Note(9, "Zorbald", 9)]),
                         {"short:event_text_not_known": 1}, 3),
    }
    for number, (name, (data, codes, count)) in enumerate(cases.items()):
        def change(files: dict[str, bytes | Sparse], data: bytes | None = data) -> None:
            if data is None:
                del files[EVE]
            else:
                files[EVE] = data

        reading = read(tmp_path / str(number), NIGHT, change=change)
        night = only(reading)
        assert len(night.events) == count, name
        assert not night.whole, name
        found = {**{f"left:{code}": n for code, n in reading.files_left_out.items()},
                 **{f"short:{code}": n for code, n in reading.files_cut_short.items()}}
        assert found == codes, name

    def no_events_at_all(files: dict[str, bytes | Sparse]) -> None:
        for file in [file for file in files if file.endswith("_EVE.edf")]:
            del files[file]

    assert not only(read(tmp_path / "none", NIGHT, change=no_events_at_all)).whole


def test_events_of_a_use_whose_recording_is_missing_make_the_night_not_whole(tmp_path: Path) -> None:
    """A copy that stopped too early: the second use's event file is there, its recording isn't."""
    def stopped(files: dict[str, bytes | Sparse]) -> None:
        for kind in ("BRP", "PLD", "SA2"):
            del files[f"{FOLDER}/20310716_020230_{kind}.edf"]

    night = only(read(tmp_path, NIGHT, change=stopped))
    assert uses(night) == [(0, 187 * 60)]
    assert night.has_events_outside
    assert not night.whole
    assert check([night]).events_outside_the_uses == 1


def test_an_event_file_without_a_recording_and_the_same_event_twice(tmp_path: Path) -> None:
    def change(files: dict[str, bytes | Sparse]) -> None:
        alone = events_file(datetime(2031, 7, 15, 22, 20), [RECORDING_STARTS])
        files[f"{FOLDER}/20310715_222000_EVE.edf"] = alone
        data = files[EVE]
        assert isinstance(data, bytes)
        shifted = events_file(datetime(2031, 7, 15, 22, 31, 21), [Note(586, "Obstructive apnea", 14)])
        files[f"{FOLDER}/20310715_223121_EVE.edf"] = shifted

    night = only(read(tmp_path, NIGHT, change=change))
    assert len(night.events) == 5
    assert night.whole


# ------------------------------------------------------------------ the machine's summary


def summary(root: Path, change: Callable[[dict[str, bytes | Sparse]], object]) -> CardReading:
    reading = read(root, NIGHT, change=change)
    assert uses(only(reading)) == [(0, 187 * 60), (12_683, 251 * 60)]  # never in the way of the night itself
    return reading


def test_a_night_without_the_machines_summary_is_still_a_night(tmp_path: Path) -> None:
    gone = summary(tmp_path / "a", lambda files: files.pop("STR.edf"))
    assert (gone.summary_problem, only(gone).machine) == (CardCode.NO_SUMMARY, None)
    odd = summary(tmp_path / "b", lambda files: files.update({"STR.edf": b"Zorbald"}))
    assert (odd.summary_problem, only(odd).machine) == ("edf_not_edf", None)
    without = edf_bytes([Signal("Duration", "minutes")], 3, start=datetime(2031, 7, 15))
    other = summary(tmp_path / "c", lambda files: files.update({"STR.edf": without}))
    assert (other.summary_problem, only(other).machine) == (CardCode.SUMMARY_SIGNAL_MISSING, None)
    many = edf_bytes([Signal("Date"), Signal("Duration")], 20_001, start=datetime(2031, 7, 15))
    too_many = summary(tmp_path / "d", lambda files: files.update({"STR.edf": many}))
    assert (too_many.summary_problem, only(too_many).machine) == (CardCode.TOO_MANY_DAYS, None)


def test_dates_that_mean_something_else_are_no_summary_and_are_counted(tmp_path: Path) -> None:
    signals = [Signal("Date", stored=((3,), (4,), (5,))), Signal("Duration", "minutes", 1, 400)]
    data = edf_bytes(signals, 3, start=datetime(2031, 7, 15, 12), record_seconds="86400")
    reading = summary(tmp_path, lambda files: files.update({"STR.edf": data}))
    assert (reading.summary_days, reading.summary_days_dated, reading.summary_days_in_place) == (3, 0, 0)
    assert only(reading).machine is None
    assert check(reading.nights).without_a_summary_day == 1


def test_a_number_that_is_not_possible_is_not_there(tmp_path: Path) -> None:
    odd = {"AHI": 900.0, "HI": -1.0, "Leak.50": -0.02, "Leak.95": 600.0, "Duration": 5000}
    night = only(read(tmp_path, replace(NIGHT, summary=odd)))
    machine = night.machine
    assert machine is not None
    assert (machine.use_min, machine.events_per_hour, machine.leak_median, machine.leak_95) == (None,) * 4
    assert EventKind.HYPOPNEA not in machine.by_kind


def test_a_signal_with_more_numbers_than_a_day_can_have_is_passed_over(tmp_path: Path) -> None:
    """Else one that lies would be turned into gigabytes."""
    def change(files: dict[str, bytes | Sparse]) -> None:
        days = (EVENING - date(1970, 1, 1)).days
        whole = ("-32768", "32767")
        files["STR.edf"] = edf_bytes(
            [Signal("Date", value=days, physical=whole), Signal("Duration", value=438, physical=whole),
             Signal("MaskOn", samples=100_000, value=631, physical=whole)],
            1, start=datetime(2031, 7, 15, 12), record_seconds="86400")

    machine = only(read(tmp_path, NIGHT, change=change)).machine
    assert machine is not None
    assert (machine.use_min, machine.mask_on_min) == (438, ())


def test_a_leak_in_another_unit_is_not_guessed_at(tmp_path: Path) -> None:
    def change(files: dict[str, bytes | Sparse]) -> None:
        data = files["STR.edf"]
        assert isinstance(data, bytes)
        files["STR.edf"] = data.replace(b"L/s     ", b"gal     ")

    machine = only(summary(tmp_path, change)).machine
    assert machine is not None
    assert (machine.leak_median, machine.leak_95) == (None, None)
    assert machine.use_min == 438


# ------------------------------------------------------------------ the checks of what we take for granted


def checked(root: Path, *nights: MadeNight) -> CardChecks:
    return check(read(root, *nights).nights)


def test_the_checks_see_numbers_that_do_not_fit(tmp_path: Path) -> None:
    def fit(number: str, **summary: float) -> list[tuple[int, int, int]]:
        checks = checked(tmp_path / number, replace(NIGHT, summary={k.replace("_", "."): v
                                                                    for k, v in summary.items()}))
        return [(one.near, one.nearly, one.further) for one in (checks.hours, checks.per_hour)]

    assert fit("1") == [(1, 0, 0), (1, 0, 0)]
    assert fit("2", Duration=437, AHI=0.6) == [(1, 0, 0), (1, 0, 0)]
    assert fit("3", Duration=434, AHI=0.9) == [(0, 1, 0), (0, 1, 0)]
    assert fit("4", Duration=432, AHI=1.2) == [(0, 0, 1), (0, 0, 1)]
    checks = checked(tmp_path / "5", replace(NIGHT, summary={"RIN": 3.0, "CAI": 0.4}))
    assert [kind for kind, one in checks.by_kind.items() if one.further] == [EventKind.AROUSAL]
    assert [kind for kind, one in checks.by_kind.items() if one.nearly] == [EventKind.CENTRAL_APNEA]


def test_an_event_began_its_length_before_the_time_the_machine_wrote(tmp_path: Path) -> None:
    """On the card the hypopnea of 21 seconds stands at 4,000 seconds: that is when it was over."""
    night = only(read(tmp_path, NIGHT))
    assert [(event.kind.value, event.start_s, event.at_s) for event in night.events][:3] == [
        ("obstructive_apnea", 586, 600), ("hypopnea", 3979, 4000), ("arousal", 4091, 4100)]
    assert event_start_s(4000, 21) == 3979


def test_the_checks_tell_a_time_that_is_an_events_end(tmp_path: Path) -> None:
    """Twenty events, five seconds apart, short and long in turn, written with either of their ends."""
    spans = [(100 + 65 * (n // 2) + 15 * (n % 2), 40 if n % 2 else 10) for n in range(20)]
    for word, after in (("its start", 0), ("its end", 1)):
        made = tuple(MadeEvent("Hypopnea", at + after * length, length) for at, length in spans)
        night = MadeNight(EVENING, (MadeUse(datetime(2031, 7, 15, 22, 0), 60, made),))
        assert checked(tmp_path / word, night).event_time_is == word
    assert checked(tmp_path / "3", NIGHT).event_time_is == CANT_SAY


# ------------------------------------------------------------------ the folders


def test_the_card_may_lie_deeper_and_there_must_be_one(tmp_path: Path) -> None:
    write_tree(tmp_path / "a", card_files([NIGHT], sparse=True, top="one/two/three/"))
    assert find_card(tmp_path / "a") == tmp_path / "a/one/two/three"
    write_tree(tmp_path / "a", card_files([NIGHT], sparse=True, top="other/"))
    with pytest.raises(CardError, match="several_cards"):
        find_card(tmp_path / "a")
    write_tree(tmp_path / "b", {"STR.edf": b"x", "sub/readme.txt": b"x"})
    with pytest.raises(CardError, match="no_card"):
        read_card(tmp_path / "b", HOME)
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "DATALOG").symlink_to(tmp_path / "a" / "other" / "DATALOG")
    with pytest.raises(CardError, match="no_card"):
        find_card(tmp_path / "c")


def test_what_is_not_a_night_is_passed_over_and_counted(tmp_path: Path) -> None:
    def change(files: dict[str, bytes | Sparse]) -> None:
        flow = flow_file(datetime(2031, 7, 15, 23, 0), 1)
        files["DATALOG/Zorbald/x.edf"] = flow
        files["DATALOG/20319999/x.edf"] = flow
        files["DATALOG/19700101/19700101_120000_BRP.edf"] = flow
        files["DATALOG/20310715_223107_BRP.edf"] = flow
        files[f"{FOLDER}/Quixley.edf"] = flow
        files[f"{FOLDER}/20319999_223107_BRP.edf"] = flow
        files[f"{FOLDER}/20310715_230000_XYZ.edf"] = flow
        files[f"{FOLDER}/notes.txt"] = b"Zorbald"
        files[f"{FOLDER}/20310715_233000_BRP.edf/"] = b""  # a folder with a file's name

    reading = read(tmp_path, NIGHT, change=change)
    assert uses(only(reading)) == [(0, 187 * 60), (12_683, 251 * 60)]
    assert reading.night_folders == 2
    assert reading.nights_left_out == {CardCode.IMPOSSIBLE_DATE: 1}
    assert reading.files_left_out == {CardCode.NAME_NOT_KNOWN: 2, CardCode.NOT_A_FILE: 1}


def test_a_folder_with_too_many_files_or_events_is_left_out(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resmed, "MAX_NIGHT_FILES", 9)
    assert read(tmp_path / "a", NIGHT).nights_left_out == {CardCode.TOO_MANY_FILES: 1}
    monkeypatch.undo()
    monkeypatch.setattr(resmed, "MAX_EVENTS", 4)
    assert read(tmp_path / "b", NIGHT).nights_left_out == {CardCode.TOO_MANY_EVENTS: 1}
    monkeypatch.setattr(resmed, "MAX_EVENTS", 5)
    assert only(read(tmp_path / "c", NIGHT)).whole


def test_unpacking_a_card_says_no_exact_size_and_refuses_a_bomb(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The size of a card, with its number of nights, would tell how long the mask was on."""
    build_card_archive(tmp_path / "card.zip", nights=9, minutes=20, top="card/")
    assert (tmp_path / "card.zip").stat().st_size > 10_000
    assert main(["unpack", str(tmp_path / "card.zip"), "--into", str(tmp_path / "out")]) == 0
    told = json.loads(capsys.readouterr().out)
    assert (told["archive_mb"], told["unpacked_mb"], told["sizes_rounded_up"]) == (1, 10, True)
    assert len(read_card(tmp_path / "out", HOME).nights) == 9
    # A recording of nothing but zeros is 1,000 times smaller in a ZIP: no real file is.
    head = card_files([NIGHT], sparse=True)[BRP]
    assert isinstance(head, Sparse)
    write_card(tmp_path / "bomb.zip", {BRP: head.head.ljust(20_000_000, b"\0")})
    assert main(["unpack", str(tmp_path / "bomb.zip"), "--into", str(tmp_path / "bomb")]) == 2
    assert json.loads(capsys.readouterr().out)["error"] == "ratio_too_high"
    assert not (tmp_path / "bomb").exists()


# ------------------------------------------------------------------ only what is needed, and nothing shown


def test_the_settings_and_the_serial_number_are_never_read(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_tree(tmp_path, card_files([NIGHT], sparse=True, top="card/"))
    opened: list[str] = []
    looked_at: list[str] = []
    real_open, real_blocks = Path.open, edf_reader.EdfFile.blocks

    def noted(self: Path, *args: object, **kwargs: object) -> object:
        opened.append(self.name)
        return real_open(self, *args, **kwargs)  # type: ignore[call-overload]

    def blocks(self: edf_reader.EdfFile, indexes: list[int]) -> object:
        looked_at.extend(self.header.signals[index].label for index in indexes)
        return real_blocks(self, indexes)

    monkeypatch.setattr(Path, "open", noted)
    monkeypatch.setattr(edf_reader.EdfFile, "blocks", blocks)
    assert only(read_card(tmp_path, HOME)).machine is not None
    kinds = Counter(name.rpartition("_")[2] for name in opened)
    assert set(kinds) == {"STR.edf", "BRP.edf", "PLD.edf", "SA2.edf", "EVE.edf"}
    assert set(looked_at) == {"Date", "MaskOn", "Duration", "AHI", "HI", "OAI", "CAI", "UAI", "RIN",
                              "Leak.50", "Leak.95", "EDF Annotations"}


def test_nothing_shows_its_content(tmp_path: Path) -> None:
    reading = read(tmp_path, NIGHT)
    night = only(reading)
    for thing in (reading, night, night.uses[0], night.events[0], night.machine, night.clock):
        assert repr(thing).startswith("<trailden_engine.readers.resmed."), type(thing).__name__


def test_a_year_takes_a_second_and_little_memory(tmp_path: Path) -> None:
    write_tree(tmp_path, card_files(plan_nights(1, date(2031, 1, 1), 366), sparse=True))
    tracemalloc.start()
    started = time.monotonic()
    reading = read_card(tmp_path, HOME)
    took = time.monotonic() - started
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert len(reading.nights) > 300
    assert took < 20
    assert peak < 30_000_000
