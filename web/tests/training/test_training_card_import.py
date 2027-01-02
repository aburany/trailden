"""The nights of a ResMed card in the app (``import_card``, ``nights``): what a dry run says, what a real one
stores, the same card twice, a newer and an older one, and that nothing of a night reaches a report, a log or
an error.

Every card is made up (``trailden_engine.testing.cards``). What the reader makes of a card is tested in
``engine/tests/test_resmed_reader.py``.
"""

from __future__ import annotations

import io
import logging
import re
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from pytest_django import DjangoAssertNumQueries

from trailden_engine.archive import unpack
from trailden_engine.testing.archives import PERSONA, build_strava_export
from trailden_engine.testing.cards import (
    MadeEvent,
    MadeNight,
    MadeUse,
    Sparse,
    build_card_archive,
    card_files,
    plan_nights,
    write_tree,
)
from trailden_web.core.models import Athlete
from trailden_web.training import days, nights
from trailden_web.training.importers import card, layout
from trailden_web.training.importers.layout import ExportKind
from trailden_web.training.models import MachineNight

FIRST = MadeNight(date(2031, 7, 14), (MadeUse(datetime(2031, 7, 14, 23, 5), 402, (
    MadeEvent("Hypopnea", 700, 13), MadeEvent("Arousal", 900, 7))),))
EVENING = MadeUse(datetime(2031, 7, 15, 22, 31, 7), 187, (
    MadeEvent("Obstructive apnea", 611, 14), MadeEvent("Hypopnea", 4021, 23)))
MORNING = MadeUse(datetime(2031, 7, 16, 2, 2, 30), 251, (MadeEvent("Central apnea", 79, 12),))
SECOND = MadeNight(date(2031, 7, 15), (EVENING, MORNING))
THIRD = MadeNight(date(2031, 7, 16), (MadeUse(datetime(2031, 7, 16, 22, 0), 333),))
DRY, REAL = "--dry-run", "--import-for-real"

Files = dict[str, bytes | Sparse]


@pytest.fixture
def put(tmp_path: Path) -> Callable[..., Path]:
    """A made-up card with these nights, unpacked."""
    made = iter(range(100))

    def write(*wanted: MadeNight, change: Callable[[Files], object] | None = None) -> Path:
        files = card_files(wanted, sparse=True, top="card/")
        if change is not None:
            change(files)
        folder = tmp_path / f"unpacked-{next(made)}"
        write_tree(folder, files)
        return folder

    return write


def run(folder: Path, *args: str) -> str:
    out, err = io.StringIO(), io.StringIO()
    call_command("import_card", str(folder), *args, stdout=out, stderr=err)
    assert err.getvalue() == ""
    return out.getvalue()


def values(athlete: Athlete) -> list[dict[str, object]]:
    return list(MachineNight.objects.of(athlete).order_by("day").values(
        "day", "began_at", "use_s", "counted", "whole", "machine_use_min", "machine_per_hour", "leak_median",
        "leak_95", "uses", "events"))


def written(athlete: Athlete) -> list[tuple[object, ...]]:
    """Which transaction wrote each row: it differs when a row is written again with the same values."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT id, xmin::text, updated_at FROM training_machinenight WHERE athlete_id = %s "
                       "ORDER BY id", [athlete.pk])
        return list(cursor.fetchall())


def line(report: str, label: str) -> str:
    [found] = [row for row in report.splitlines() if row.startswith(f"  {label}: ")]
    return found.removeprefix(f"  {label}: ")


def stored(report: str) -> list[int]:
    """new, replaced, the same, knows less, each knows something, not on the card"""
    title = next(row for row in report.splitlines() if row.startswith("the nights in the app"))
    lines = report.split(title + "\n")[1].split("\n\n")[0].splitlines()
    return [int(row.rpartition(": ")[2]) for row in lines]


# ------------------------------------------------------------------ the two modes


DRY_RUN = """TRAILDEN CARD IMPORT, DRY RUN: archive #2, engine 0.1.2. Nothing was written.

the card
  night folders: 4
  night folders without a recording: 1
  nights read: 3
  nights left out, by code: none
  nights read, but not everything of them: 0
  nights with the mask on more than once: some
  files left out, by code: none
  files used as far as they go, by code: none
  the machine's own summary: read

the nights in the app, if this card were imported
  new: 3
  replaced (this card knows more of them): 0
  the same: 0
  kept as they are (this card knows less of them): 0
  kept as they are (this card knows more of one thing and less of another): 0
  not on this card (they stay): 0

what we take for granted about the card, and how many nights show it
  days of the machine's summary whose Date doesn't read as a day: 0
  ... or isn't the day its place in the file says: 0
  nights without a day in the summary: 0
  nights whose day in the summary has no leak: 0
  our hours of use and its Duration: to a minute 3, to 5 minutes 0, further 0
  our events per hour and its AHI: to 0.1 3, to 0.5 0, further 0
  our events per hour of its Duration and its AHI: to 0.1 3, to 0.5 0, further 0
  our obstructive apnea per hour and its OAI: to 0.1 3, to 0.5 0, further 0
  our central apnea per hour and its CAI: to 0.1 3, to 0.5 0, further 0
  our apnea per hour and its UAI: to 0.1 3, to 0.5 0, further 0
  our hypopnea per hour and its HI: to 0.1 3, to 0.5 0, further 0
  our arousal per hour and its RIN: to 0.1 3, to 0.5 0, further 0
  all its MaskOn times and the start of a recording: to a minute 3, to 5 minutes 0, further 0
  all recordings and the start of an event file: to a minute 3, to 5 minutes 0, further 0
  nights with a recording that starts outside noon to noon: 0
  nights with recordings that overlap: 0
  nights with an event while the mask was off: 0
  the time of an event is: can't be told

Every night folder with a recording was read.
"""


@pytest.mark.django_db
def test_the_dry_run_line_by_line_and_it_writes_nothing(
        put: Callable[..., Path], athlete: Athlete, data_dir: Path) -> None:
    folder = put(FIRST, SECOND, THIRD, MadeNight(date(2031, 7, 17)))
    with CaptureQueriesContext(connection) as asked:
        assert run(folder, DRY, "--number", "2") == DRY_RUN
    assert all(query["sql"].startswith("SELECT") for query in asked.captured_queries)
    assert len(asked) == 4  # the athlete, his zone, the stored nights, how many there are
    assert not MachineNight.objects.exists()
    assert not any(data_dir.iterdir())


@pytest.mark.django_db
def test_the_real_import_stores_each_night_to_the_second_and_the_event(
        put: Callable[..., Path], athlete: Athlete, other_athlete: Athlete) -> None:
    folder = put(FIRST, SECOND)
    report = run(folder, REAL, "--athlete-id", str(athlete.pk))
    assert report.startswith("TRAILDEN CARD IMPORT, REAL: archive #1, engine 0.1.2.\n")
    assert stored(report) == [2, 0, 0, 0, 0, 0]
    assert report.endswith("Every night folder with a recording was read. The nights are stored.\n")
    second = 3 * 3600 + 31 * 60 + 23
    assert values(athlete) == [
        {"day": date(2031, 7, 15), "began_at": datetime(2031, 7, 14, 21, 5, tzinfo=UTC), "use_s": 402 * 60,
         "counted": 1, "whole": True, "machine_use_min": 402, "machine_per_hour": 0.1, "leak_median": 1.2,
         "leak_95": 14.4, "uses": [[0, 402 * 60]],
         "events": {"hypopnea": [[700, 13]], "arousal": [[900, 7]]}},
        {"day": date(2031, 7, 16), "began_at": datetime(2031, 7, 15, 20, 31, 7, tzinfo=UTC),
         "use_s": 438 * 60, "counted": 3, "whole": True, "machine_use_min": 438, "machine_per_hour": 0.4,
         "leak_median": 1.2, "leak_95": 14.4, "uses": [[0, 187 * 60], [second, 251 * 60]],
         "events": {"obstructive_apnea": [[611, 14]], "hypopnea": [[4021, 23]],
                    "central_apnea": [[second + 79, 12]]}},
    ]
    night = nights.night_of(athlete, date(2031, 7, 16))
    assert night is not None
    assert night.ended_at == datetime(2031, 7, 16, 4, 13, 30, tzinfo=UTC)  # 6:13:30 on the clock
    assert night.per_hour == pytest.approx(3 / 7.3)
    assert not MachineNight.objects.of(other_athlete).exists()
    assert nights.night_of(other_athlete, date(2031, 7, 16)) is None


@pytest.mark.django_db
def test_the_same_card_again_writes_nothing(put: Callable[..., Path], athlete: Athlete) -> None:
    folder = put(FIRST, SECOND)
    run(folder, REAL)
    before = written(athlete)
    with CaptureQueriesContext(connection) as asked:
        again = run(folder, REAL)
    assert stored(again) == [0, 0, 2, 0, 0, 0]
    assert again.endswith("Nothing new: this run wrote nothing.\n")
    assert written(athlete) == before
    assert not [query for query in asked.captured_queries if re.match("INSERT|UPDATE|DELETE", query["sql"])]


# ------------------------------------------------------------------ a newer card, an older one


@pytest.mark.django_db
def test_a_newer_card_completes_the_last_night_and_the_old_nights_stay(
        put: Callable[..., Path], athlete: Athlete) -> None:
    """He copied the card in the night: the second use is only on the next copy, which no longer has the first
    night."""
    half = MadeNight(SECOND.evening, (EVENING,))
    run(put(FIRST, half), REAL)
    first = written(athlete)[0]
    assert stored(run(put(SECOND, THIRD), DRY)) == [1, 1, 0, 0, 0, 1]
    assert stored(run(put(SECOND, THIRD), REAL)) == [1, 1, 0, 0, 0, 1]
    assert [row["use_s"] for row in values(athlete)] == [402 * 60, 438 * 60, 333 * 60]
    assert [row["machine_use_min"] for row in values(athlete)] == [402, 438, 333]
    assert written(athlete)[0] == first

    # The older copy again: it knows less of the second night, and nothing of the third.
    before = written(athlete)
    older = run(put(FIRST, half), REAL)
    assert stored(older) == [0, 0, 1, 1, 0, 1]
    assert written(athlete) == before


@pytest.mark.django_db
def test_a_night_is_not_replaced_when_anything_would_be_lost(
        put: Callable[..., Path], athlete: Athlete) -> None:
    def without_events(files: Files) -> None:
        for name in [name for name in files if name.endswith("_EVE.edf")]:
            files[name] = b"Zorbald"

    run(put(MadeNight(SECOND.evening, (EVENING,))), REAL)
    before = written(athlete)
    report = run(put(SECOND, change=without_events), REAL)  # more use, but its events can't be read
    assert stored(report) == [0, 0, 0, 0, 1, 0]
    assert line(report, "nights read, but not everything of them") == "1"
    assert line(report, "files left out, by code") == "edf_not_edf 2"
    assert written(athlete) == before
    assert stored(run(put(SECOND), REAL)) == [0, 1, 0, 0, 0, 0]  # a good copy brings it all


@pytest.mark.django_db
def test_a_night_whose_times_were_read_wrong_is_put_right_by_the_same_card(
        put: Callable[..., Path], athlete: Athlete) -> None:
    """The machine's clock was not put forward yet, and the app, before it knew of that, stored the second use
    an hour early: over the first one. The same card knows no more of the night, and its times are right."""
    change = MadeNight(date(2031, 3, 29), (MadeUse(datetime(2031, 3, 29, 23, 0), 300), MadeUse(
        datetime(2031, 3, 30, 4, 10), 180, (MadeEvent("Central apnea", 600, 12),))))
    folder = put(change, FIRST)
    run(folder, REAL)
    right, other = values(athlete)
    assert right["uses"] == [[0, 300 * 60], [310 * 60, 180 * 60]]
    wrong = {"uses": [[0, 300 * 60], [250 * 60, 180 * 60]],
             "events": {"central_apnea": [[250 * 60 + 600, 12]]}}
    MachineNight.objects.of(athlete).filter(day=date(2031, 3, 30)).update(**wrong)
    assert stored(run(folder, REAL)) == [0, 1, 1, 0, 0, 0]
    assert values(athlete) == [right, other]
    assert stored(run(folder, REAL)) == [0, 0, 2, 0, 0, 0]

    # A card that knows less of it puts nothing right.
    MachineNight.objects.of(athlete).filter(day=date(2031, 3, 30)).update(**wrong)
    assert stored(run(put(MadeNight(change.evening, change.uses[:1])), REAL)) == [0, 0, 0, 1, 0, 1]


@pytest.mark.django_db
def test_a_damaged_night_comes_in_and_a_good_copy_replaces_it(
        put: Callable[..., Path], athlete: Athlete) -> None:
    def cut(files: Files) -> None:
        for kind in ("BRP", "PLD", "SA2"):
            name = f"card/DATALOG/20310715/20310715_223107_{kind}.edf"
            data = files[name]
            assert isinstance(data, Sparse)
            files[name] = replace(data, size=data.size // 2)
        del files["card/STR.edf"]

    report = run(put(SECOND, change=cut), REAL)
    assert line(report, "the machine's own summary") == "no_summary"
    assert line(report, "files used as far as they go, by code") == "cut_off 3"
    [row] = values(athlete)
    assert (row["whole"], row["machine_use_min"]) == (False, None)
    assert 250 * 60 < int(str(row["use_s"])) < 438 * 60
    night = nights.night_of(athlete, date(2031, 7, 16))
    assert night is not None
    assert night.per_hour is None  # there may have been more
    assert stored(run(put(SECOND), REAL)) == [0, 1, 0, 0, 0, 0]
    assert values(athlete)[0]["use_s"] == 438 * 60


@pytest.mark.django_db
def test_a_whole_copy_replaces_a_damaged_night_that_looked_a_minute_longer(
        put: Callable[..., Path], athlete: Athlete) -> None:
    """The pressure file is one record longer than the flow file, and all that is left in the damaged copy."""
    top = "card/DATALOG/20310715/20310716_020230_"
    night = MadeNight(SECOND.evening, (MORNING,))
    longer = card_files([MadeNight(SECOND.evening, (replace(MORNING, minutes=MORNING.minutes + 1),))],
                        sparse=True, top="card/")

    def as_it_is(files: Files) -> None:
        files[f"{top}PLD.edf"] = longer[f"{top}PLD.edf"]

    def damaged(files: Files) -> None:
        as_it_is(files)
        flow = files[f"{top}BRP.edf"]
        assert isinstance(flow, Sparse)
        files[f"{top}BRP.edf"] = replace(flow, size=flow.size // 2)
        [name] = [name for name in files if name.endswith("_EVE.edf")]
        notes = files[name]
        assert isinstance(notes, bytes)
        files[name] = notes[:len(notes) // 2]

    run(put(night, change=damaged), REAL)
    [before] = values(athlete)
    assert (before["whole"], before["use_s"]) == (False, (MORNING.minutes + 1) * 60)
    assert stored(run(put(night, change=as_it_is), REAL)) == [0, 1, 0, 0, 0, 0]
    [after] = values(athlete)
    assert (after["whole"], after["use_s"]) == (True, MORNING.minutes * 60)
    # And the damaged one never comes back.
    assert stored(run(put(night, change=damaged), REAL))[1] == 0
    assert values(athlete) == [after]


@pytest.mark.django_db
def test_when_the_report_fails_nothing_is_stored(put: Callable[..., Path], athlete: Athlete,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(card, "check", lambda _: 1 // 0)
    with pytest.raises(CommandError, match=r"^import_card: internal_error \(ZeroDivisionError\)$"):
        run(put(FIRST), REAL)
    assert not MachineNight.objects.exists()


# ------------------------------------------------------------------ whose, and which zone


@pytest.mark.django_db
def test_the_clock_is_read_in_his_home_zone(put: Callable[..., Path], athlete: Athlete) -> None:
    days.set_home_zone(athlete, "America/New_York")
    run(put(SECOND), REAL)
    assert values(athlete)[0]["began_at"] == datetime(2031, 7, 16, 2, 31, 7, tzinfo=UTC)
    assert values(athlete)[0]["day"] == date(2031, 7, 16)


@pytest.mark.django_db
def test_who_it_is_for(put: Callable[..., Path]) -> None:
    folder = put(SECOND)
    dry = run(folder, DRY)
    assert "  not compared: nobody has logged in yet\n" in dry
    with pytest.raises(CommandError, match=r"^import_card: refused: no_athlete$"):
        run(folder, REAL)
    first, second = (Athlete.objects.create(email=f"{n}@example.invalid") for n in range(2))
    with pytest.raises(CommandError, match=r"^import_card: refused: athlete_ambiguous \(give --ath"):
        run(folder, REAL)
    with pytest.raises(CommandError, match=r"^import_card: refused: no_such_athlete$"):
        run(folder, REAL, "--athlete-id", str(second.pk + 1))
    run(folder, REAL, "--athlete-id", str(second.pk))
    assert not MachineNight.objects.of(first).exists()
    # The other's nights are neither compared nor counted.
    assert stored(run(put(FIRST), DRY, "--athlete-id", str(first.pk))) == [1, 0, 0, 0, 0, 0]


# ------------------------------------------------------------------ refusals


def test_the_kind_of_an_archive(put: Callable[..., Path], tmp_path: Path) -> None:
    build_strava_export(tmp_path / "s.zip")
    unpack(tmp_path / "s.zip", tmp_path / "strava")
    build_card_archive(tmp_path / "c.zip", nights=1)
    unpack(tmp_path / "c.zip", tmp_path / "flat")
    (tmp_path / "nothing").mkdir()
    kinds = {folder: layout.kind_of(folder) for folder in (
        tmp_path / "strava", put(SECOND), tmp_path / "flat", tmp_path / "nothing")}
    assert list(kinds.values()) == [ExportKind.STRAVA, ExportKind.CARD, ExportKind.CARD, ExportKind.NEITHER]
    refused = {tmp_path / "strava": "this looks like a Strava export",
               tmp_path / "nothing": "this doesn't look like the card of a ResMed machine"}
    for folder, said in refused.items():
        with pytest.raises(CommandError, match=rf"^import_card: refused: wrong_export: archive #7: {said}$"):
            run(folder, DRY, "--number", "7")
    with pytest.raises(CommandError, match=r"^import_garmin: refused: wrong_export: archive #1: "
                                           r"this looks like the card of a ResMed machine$"):
        call_command("import_garmin", str(tmp_path / "flat"), "--dry-run")


@pytest.mark.django_db
def test_other_refusals_and_the_modes(put: Callable[..., Path], tmp_path: Path, athlete: Athlete) -> None:
    folder = put(SECOND)
    with pytest.raises(CommandError, match="one of the arguments"):
        run(folder)
    with pytest.raises(CommandError, match="not allowed with"):
        run(folder, DRY, REAL)
    with pytest.raises(CommandError, match=r"^import_card: refused: folder_missing$"):
        run(tmp_path / "Zorbald", DRY)
    write_tree(folder, card_files([FIRST], sparse=True, top="Quixley/"))
    with pytest.raises(CommandError, match=r"^import_card: refused: several_cards$"):
        run(folder, REAL)
    assert not MachineNight.objects.exists()


# ------------------------------------------------------------------ nothing of a night gets out


def marks(athlete: Athlete) -> list[str]:
    """What must not show: the card's own marks, and every time, length and number of its nights."""
    found = [*PERSONA.text_markers(), "2031", "0714", "0715", "0716", "07-15", "22:31", "223107", "20:31"]
    for row in values(athlete):
        found += [str(row["use_s"]), str(row["machine_use_min"]), str(row["leak_95"])]
        found += [str(number) for start, length in row["uses"] for number in (start, length) if number > 99]  # type: ignore[attr-defined]
        found += [str(at) for spans in row["events"].values() for at, _ in spans]  # type: ignore[attr-defined]
    return found


@pytest.mark.django_db
def test_nothing_of_a_night_is_printed_or_logged(
        put: Callable[..., Path], athlete: Athlete, caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    def odd(files: Files) -> None:
        files["card/DATALOG/20310715/Zorbald_Quixley.edf"] = b"Zorbald"
        files["card/DATALOG/20310715/20310715_233100_EVE.edf"] = b"Zorbald 219"
        files["card/DATALOG/Zorbald/20310715_233100_BRP.edf"] = b"Zorbald"

    caplog.set_level(logging.DEBUG)
    folder = put(FIRST, SECOND, change=odd)
    said = [run(folder, DRY), run(folder, REAL), run(folder, REAL), run(put(THIRD), REAL)]
    planted = marks(athlete)
    assert len(planted) > 30

    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("Zorbald 2031-07-15 22:31:07 26280")

    for place, name in ((card, "read_card"), (nights, "row_of"), (card, "check")):
        with monkeypatch.context() as patch:
            patch.setattr(place, name, broken)
            with pytest.raises(CommandError) as refused:
                run(put(FIRST), REAL)
        assert str(refused.value) == "import_card: internal_error (RuntimeError)"
        assert refused.value.__cause__ is None
        said.append(str(refused.value))
    printed = capfd.readouterr()
    logged = [record for record in caplog.records if record.name != "django.db.backends"]  # only with DEBUG
    everything = "\n".join([*said, printed.out, printed.err, *(record.getMessage() for record in logged),
                            *(str(record.exc_info) for record in logged if record.exc_info)])
    for mark in planted:
        assert not re.search(rf"(?<![0-9.]){re.escape(mark)}(?![0-9])", everything), "a mark shows"
    assert [str(row) for row in MachineNight.objects.of(athlete)] == [
        f"MachineNight {row.pk}" for row in MachineNight.objects.of(athlete)]


@pytest.mark.django_db
def test_the_report_says_nothing_about_how_he_sleeps(put: Callable[..., Path], athlete: Athlete) -> None:
    """Two lives with the machine, one far worse than the other: the same report."""
    def life(minutes: int, every_s: int) -> list[MadeNight]:
        events = tuple(MadeEvent("Hypopnea", at, 10) for at in range(100, minutes * 60 - 60, every_s))
        return [MadeNight(date(2031, 7, n), (MadeUse(datetime(2031, 7, n, 22, 0), minutes, events),),
                          (0.02 * n, 0.4)) for n in range(1, 9)]

    good, bad = run(put(*life(470, 14_000)), DRY), run(put(*life(130, 11)), DRY)
    told = "  the time of an event is: "
    assert [row for row in good.splitlines() if not row.startswith(told)] == [
        row for row in bad.splitlines() if not row.startswith(told)]


@pytest.mark.django_db
def test_the_report_says_no_habit_and_not_when_the_machine_was_first_used(
        put: Callable[..., Path], athlete: Athlete) -> None:
    """The mask off more often, or nights without the machine: the same report for the same nights read."""
    def life(first: datetime, without: int, up: int) -> list[MadeNight]:
        starts = [first + timedelta(days=n + (without if n else 0)) for n in range(9)]
        return [MadeNight(start.date(), tuple(MadeUse(start + timedelta(hours=2 * use), 100)
                                              for use in range(4 if n < up else 1)))
                for n, start in enumerate(starts)]

    one = run(put(*life(datetime(2031, 2, 1, 21), 0, 1)), DRY)
    other = run(put(*life(datetime(2031, 5, 1, 21), 40, 4)), DRY)
    assert one == other
    assert line(one, "nights with the mask on more than once") == "some"


# ------------------------------------------------------------------ the table


@pytest.mark.django_db
def test_one_night_a_day_and_a_failure_stores_none(
        put: Callable[..., Path], athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    run(put(FIRST), REAL)
    row = MachineNight.objects.of(athlete).get()
    for change in ({}, {"day": date(2031, 1, 1), "use_s": 0}, {"day": date(2031, 1, 1), "use_s": 93_601}):
        copy = MachineNight(**{field.attname: getattr(row, field.attname)
                               for field in MachineNight._meta.concrete_fields if field.attname != "id"})
        for name, value in change.items():
            setattr(copy, name, value)
        with pytest.raises(IntegrityError), transaction.atomic():
            copy.save()
    # The last of three nights can't be stored: none is, and the one there stays as it was.
    before = written(athlete)
    monkeypatch.setattr(nights, "_AT_ONCE", 1)
    real = nights.row_of

    def last_is_wrong(who: Athlete, night: object) -> MachineNight:
        made = real(who, night)  # type: ignore[arg-type]
        made.use_s = 0 if made.day == date(2031, 7, 17) else made.use_s
        return made

    monkeypatch.setattr(nights, "row_of", last_is_wrong)
    with pytest.raises(CommandError, match=r"^import_card: internal_error \(IntegrityError\)$"):
        run(put(FIRST, SECOND, THIRD), REAL)
    assert written(athlete) == before


@pytest.mark.django_db
def test_a_year_comes_in_and_is_read_in_one_query(
        put: Callable[..., Path], athlete: Athlete, other_athlete: Athlete,
        django_assert_num_queries: DjangoAssertNumQueries) -> None:
    made = plan_nights(1, date(2031, 1, 1), 365)
    folder = put(*made)
    started = time.monotonic()
    with CaptureQueriesContext(connection) as asked:
        report = run(folder, REAL, "--athlete-id", str(athlete.pk))
    assert time.monotonic() - started < 30
    assert len(asked) <= 14  # rows go in 200 at a time
    count = stored(report)[0]
    assert count > 300
    run(folder, REAL, "--athlete-id", str(other_athlete.pk))
    with django_assert_num_queries(1):
        year = nights.between(athlete, date(2031, 1, 1), date(2031, 12, 31))
        seen = [(row.day, row.began_at, row.ended_at, row.use_s, row.per_hour, row.machine_per_hour,
                 row.leak_95, row.uses) for row in year]
    assert {row.athlete_id for row in year} == {athlete.pk}
    assert len(seen) in (count, count - 1)  # the last evening's day is in the next year
    assert [row.day for row in year] == sorted(row.day for row in year)
    with django_assert_num_queries(1):
        one = nights.night_of(athlete, year[7].day)
        assert one is not None
        assert one.counted == sum(len(spans) for kind, spans in one.events.items() if kind != "arousal")
    assert one.day - timedelta(days=1) in {night.evening for night in made}


@pytest.mark.django_db(transaction=True)
def test_migration_0023_goes_back_and_comes_again(put: Callable[..., Path], athlete: Athlete) -> None:
    from django.db.migrations.executor import MigrationExecutor

    folder = put(FIRST)
    run(folder, REAL)
    before = values(athlete)
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes("training")
    try:
        MigrationExecutor(connection).migrate([("training", "0022_seal_scale_weights")])
        assert "training_machinenight" not in connection.introspection.table_names()
        assert Athlete.objects.filter(pk=athlete.pk).exists()
        MigrationExecutor(connection).migrate(latest)
        assert values(athlete) == []
        run(folder, REAL)  # the card brings them again
        assert values(athlete) == before
    finally:
        MigrationExecutor(connection).migrate(latest)
