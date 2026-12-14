"""The swim check (``trailden-web swim_check``): every count it prints, with a known answer; that it changes
nothing; its limit and progress lines; its refusals; and the counting of one FIT file (``fit_facts``).

The made-up season (``season``), stored through the real paths and read by the real jobs; every value made up.
Since engine 0.1.2 a pool swim with lengths is worked out from them, so it has its efforts whatever its
records carry:

=====  ==================  ======================  ====  =======  ===========  ======  ==================
swim   file                source                  year  records  lengths      pool    stored efforts
=====  ==================  ======================  ====  =======  ===========  ======  ==================
A      pool FIT            garmin_export           2026  dist.    64 / 3 rest  25 m    100, 400, 1500
B      pool FIT            garmin_export           2025  none     66 / 2 rest  25 yd   100, 400, 1500
C      pool FIT            strava_archive          2026  dist.    12 / 0       50 m    100, 400
D      pool FIT (no lens)  strava_archive          2024  dist.    none         none    100, 400 (no race)
E      pool FIT            both exports (same)     2024  none     48 / 1 rest  33.33   100, 400, 1500
F      open water FIT      garmin_export           2019  dist.    none         none    100, 400 (no race)
G      open water GPX      strava_archive          2018  -        -            -       100, 400 (no race)
H      TCX "Other", swim   strava_archive          2018  -        -            -       100, 400 (no race)
       by his own change
I      pool FIT, its       garmin_export           2023  dist.    20 / 0       25 m    100, 400
       stored file gone
J      pool FIT, its       garmin_export           2023  none     20 / 0       25 m    100, 400
       stored file changed
K      by hand, no file    strava_archive          2024  -        -            -       none
=====  ==================  ======================  ====  =======  ===========  ======  ==================

Not swims: a run, and an open-water FIT he changed to a run (counted as left out). Apart
(``test_a_swim_file_that_is_neither_lap_swimming_nor_with_gps_is_other``): a "generic" swim without positions.

The times from the lengths (whole lengths: 4, 16 and 60 of 25 m; 5, 18 and 66 of 25 yd; 2 and 8 of 50 m; 3, 12
and 45 of 33.33 m), swim time / race clock in seconds, and the stored ones (the effort's value is swim time,
its race clock is stored next to it), which are the same:

=====  ===================  ===================  ====================
swim   100 m                400 m                1500 m
=====  ===================  ===================  ====================
A      80 / 80              320 / 320            1200 / 1245 (3 rests)
B      100 / 100            360 / 360            1320 / 1350 (2 rests)
C      80 / 80              320 / 320            (600 m only)
E      75 / 75              300 / 300            1125 / 1140 (1 rest)
I, J   80 / 80              320 / 320            (500 m only; not read by the check)
=====  ===================  ===================  ====================

So against the stored ones every pool swim with lengths that is read (A, B, C, E) reads the same on both
clocks, and none makes a distance without a stored effort. The stored records: E holds all three (75, 300
and 1125 s of swim time); all pool; the swims with GPS (F, G, H) set none. The best times from the lengths
are E's own, so they beat nothing (equalling is not beating), on swim time against the record and on the race
clock against the best stored race clock. I and J have lengths but are not read: 2 pool files left out of the
times from the lengths.
"""

from __future__ import annotations

import io
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from django.apps import apps
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, transaction
from training_helpers import run_jobs, store_all

from trailden_engine.testing.synth import Leg, Scenario, pool_lengths, to_fit, to_gpx, to_tcx
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import entered, files, locks, processing, records, swim_check
from trailden_web.training.codes import RECORDS_LEFT_OUT, ConnectionKind
from trailden_web.training.entered import EnteredWorkout
from trailden_web.training.models import Achievement, Activity, ActivitySource, BestEffort, SourceConnection

DUMP = os.environ.get("TRAILDEN_SWIM_CHECK_DUMP")  # a path: the season's report is written there
ORIGIN = (46.2, 14.1)
GARMIN, STRAVA = ConnectionKind.GARMIN_EXPORT, ConnectionKind.STRAVA_ARCHIVE


def at(year: int, month: int, day: int) -> datetime:
    return datetime(year, month, day, 11, 0, tzinfo=UTC)  # midday in Budapest too: the local day is this one


def pool(start: datetime, count: int, pool_m: float, seconds: int, *, rest_every: int = 0,
         record_distance: bool = True, unit: str = "metric") -> bytes:
    """A pool swim with a ``length`` message per length and the pool's length in its session."""
    parts = pool_lengths(count, pool_m, seconds, rest_every=rest_every, rest_s=15, heart_rate=130)
    return to_fit(Scenario(parts, "swimming", "lap_swimming", start=start, origin=None, start_altitude_m=None,
                           device_distance=record_distance, lengths=True, pool_length_m=pool_m,
                           pool_length_unit=unit))


def open_water(start: datetime, fmt: str = "fit", seconds: int = 1000, speed: float = 1.2) -> bytes:
    scenario = Scenario((Leg(seconds, speed, 125),), "swimming", "open_water", start=start, origin=ORIGIN)
    return {"fit": to_fit, "gpx": to_gpx}[fmt](scenario)


def activity_of(athlete: Athlete, raw_file_id: int) -> Activity:
    return ActivitySource.objects.of(athlete).select_related("activity").get(raw_file_id=raw_file_id).activity


def season(athlete: Athlete) -> dict[str, Activity]:
    """The module text's season, stored and read; the workouts by letter (the run and the swim changed to a
    run: ``run``, ``away``)."""
    _, garmin = store_all(athlete, pool(at(2026, 3, 2), 64, 25.0, 20, rest_every=16),
                          pool(at(2025, 6, 2), 66, 22.86, 20, rest_every=22, record_distance=False,
                               unit="statute"),
                          pool(at(2024, 6, 3), 48, 33.33, 25, rest_every=24, record_distance=False),
                          open_water(at(2019, 7, 1)),
                          pool(at(2023, 1, 10), 20, 25.0, 20),
                          pool(at(2023, 2, 10), 20, 25.0, 20, record_distance=False),
                          to_fit(Scenario((Leg(1200, 3.0, 150),), "running", start=at(2026, 1, 5),
                                          origin=ORIGIN)),
                          open_water(at(2019, 8, 1)), kind=GARMIN)
    legacy = (Leg(240, 1.0), *((Leg(80, 1.25), Leg(20, 0.0)) * 6))  # no lengths, no pool length
    _, strava = store_all(athlete, pool(at(2026, 4, 1), 12, 50.0, 40),
                          to_fit(Scenario(legacy, "swimming", "lap_swimming", start=at(2024, 5, 1),
                                          origin=None, start_altitude_m=None)),
                          pool(at(2024, 6, 3), 48, 33.33, 25, rest_every=24, record_distance=False),
                          open_water(at(2018, 7, 2), "gpx", seconds=600, speed=1.0),
                          to_tcx(Scenario((Leg(500, 1.0, 125),), "swimming", start=at(2018, 8, 1),
                                          origin=ORIGIN)), kind=STRAVA)
    run_jobs()
    ids = [outcome.raw_file_id for outcome in (*garmin, *strava)]
    found = dict(zip("ABEFIJ", (activity_of(athlete, pk) for pk in ids[:6]), strict=True))
    found.update(run=activity_of(athlete, ids[6]), away=activity_of(athlete, ids[7]))
    found.update(zip("CDGH", (activity_of(athlete, pk) for pk in (*ids[8:10], *ids[11:13])), strict=True))
    assert strava[2].result == "duplicate"  # the same bytes in both exports: one stored file, one workout
    assert activity_of(athlete, ids[10]) == found["E"]
    processing.save_edit(found["H"], name="", sport_override="swim", rpe=None)
    processing.save_edit(found["away"], name="", sport_override="run", rpe=None)
    run_jobs()
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        hand, _ = SourceConnection.objects.of(athlete).get_or_create(athlete=athlete, kind=STRAVA.value)
        found["K"] = entered.create(hand, "hand-1", "", EnteredWorkout(
            start=at(2024, 7, 1), family="swim", sport="Swim", indoor=True, elapsed_s=1800.0, moving_s=1750.0,
            distance_m=1500.0, climb_m=None, rating=None))
    run_jobs()
    # The two whose stored files are tampered with after they were read: one is gone, one holds other bytes.
    other = pool(at(2023, 2, 11), 20, 25.0, 20)  # a workout file, but not the one its row names
    for letter, change in (("I", None), ("J", other)):
        raw = ActivitySource.objects.of(athlete).select_related("raw_file").get(
            activity=found[letter], primary=True).raw_file
        assert raw.stored_path is not None
        path = files.absolute(raw.stored_path)
        if change is None:
            path.unlink()
        else:
            path.write_bytes(change)
    return found


Clocks = tuple[tuple[int, int, int], tuple[int, int, int]]  # (faster, same, slower) on swim time, race clock
NOTHING: tuple[Clocks, Clocks, Clocks] = (((0, 0, 0), (0, 0, 0)),) * 3


def same(hundred: int, four_hundred: int, fifteen_hundred: int) -> tuple[Clocks, Clocks, Clocks]:
    """That many pool swims read the same on both clocks, per distance."""
    return (((0, hundred, 0), (0, hundred, 0)), ((0, four_hundred, 0), (0, four_hundred, 0)),
            ((0, fifteen_hundred, 0), (0, fifteen_hundred, 0)))


def block(name: str, workouts: int, read: int = 0, fit: int = 0, not_read: str = "0",
          distance: tuple[int, int] = (0, 0), lengths: tuple[int, int, int] = (0, 0, 0),
          pools: tuple[int, int, int, int] = (0, 0, 0, 0), efforts: tuple[int, int, int] = (0, 0, 0), *,
          races: tuple[int, int, int] = (0, 0, 0), missing: tuple[int, int, int] = (0, 0, 0),
          against: tuple[Clocks, Clocks, Clocks] = NOTHING, fields: tuple[int, int, int] | None = None,
          laid: tuple[int, int] | None = None, unused: tuple[int, int, int] = (0, 0, 0),
          odd: tuple[str, str, str, str] = ("0, in 0 files",) * 4, cut_unknown: int = 0) -> list[str]:
    """One group's lines, as the module text's tables say they must read: ``races``, the workouts with a
    stored race clock; ``missing``, the pool swims whose lengths make 100, 400, 1500 m with no stored effort;
    ``against``, per distance, the pool swims whose time from the lengths is faster, the same or slower than
    their stored one, on each clock; ``fields``, the active lengths with a start, an elapsed and a timer time
    (all of them when left out); ``laid``, the files whose lengths can and can't be laid on the clock (all
    can when left out); ``unused``, the files with lengths that are not used (more than one session, not an
    indoor swim, a pool length outside the range); ``odd``, the active lengths with a timer time of 0, faster
    than a swimmer, with a timer time above their elapsed time, and cut short by the recording, each with its
    files; ``cut_unknown``, the files for which "cut short" can't be said."""
    fields = (lengths[1],) * 3 if fields is None else fields
    laid = (lengths[0], 0) if laid is None else laid
    compared = [f"    {words}: swim time (rests out) {sum(swim)} = {swim[0]} / {swim[1]} / {swim[2]}; "
                f"race clock (rests in) {sum(race)} = {race[0]} / {race[1]} / {race[2]}"
                for words, (swim, race) in zip(("100 m", "400 m", "1500 m"), against, strict=True)]
    return [
        name,
        f"  workouts: {workouts}",
        f"  files read: {read} (FIT {fit}); not read: {not_read}",
        f"  FIT files whose records carry a distance: {distance[0]}; carry none: {distance[1]}",
        f"  FIT files with length messages: {lengths[0]}; their lengths: active {lengths[1]}, idle (rest) "
        f"{lengths[2]}",
        f"  of the active lengths, with a start time: {fields[0]}; with an elapsed time: {fields[1]}; with a "
        f"timer time: {fields[2]}",
        f"  FIT files whose lengths can be laid on the clock (start and elapsed time, in order): {laid[0]}; "
        f"can't: {laid[1]}",
        f"  FIT files with length messages whose lengths are not used (a file can be in more than one): more "
        f"than one session {unused[0]}; not an indoor swim {unused[1]}; a pool length outside 10 to 150 m "
        f"{unused[2]}",
        f"  active lengths with a timer time of 0: {odd[0]} (no time by distance from such a file)",
        f"  active lengths faster than a swimmer (over the engine's swim top speed): {odd[1]} (a run of "
        "lengths with one gives no time)",
        f"  active lengths with a timer time above their elapsed time: {odd[2]} (up to a millisecond each is "
        "rounding; a run that is above by more has no race clock)",
        f"  active lengths cut short by the recording (the records hold fewer seconds of them than they "
        f"took): {odd[3]}; files it can't be said for: {cut_unknown}",
        f"  FIT files whose session names a pool length: {sum(pools)} (25 m {pools[0]}, 50 m {pools[1]}, "
        f"25 yd {pools[2]}, other {pools[3]})",
        f"  workouts with a stored best effort: 100 m {efforts[0]}, 400 m {efforts[1]}, 1500 m {efforts[2]}",
        f"  of them, with a stored race clock next to it: 100 m {races[0]}, 400 m {races[1]}, 1500 m "
        f"{races[2]}",
        f"  pool swims whose active lengths make it, with no stored effort: 100 m {missing[0]}, 400 m "
        f"{missing[1]}, 1500 m {missing[2]}",
        "  pool swims with a stored time and a time from the lengths; that time faster / same (within 1 s) / "
        "slower (swim time against the stored effort, race clock against the stored race clock):",
        *compared,
    ]


def all_time(holders: tuple[str, str, str], beats: tuple[tuple[str, str], ...], unread: int = 0,
             fresh: str = "yes", left_out: int = 0) -> list[str]:
    """The all-time section: who holds each stored record, whether the best times from the pool swims'
    lengths beat it (swim time, race clock), the pool files not read, and the swims he left out of the
    records."""
    words = ("100 m", "400 m", "1500 m")
    return ["ALL-TIME BEST (the stored swim records, as the records page shows them)",
            f"  the stored records are up to date: {fresh}",
            *(f"  {w}: held by: {holder}" for w, holder in zip(words, holders, strict=True)),
            "  the best time from the pool swims' lengths: swim time against the stored record, race clock "
            "against the best stored race clock of the pool swims",
            *(f"  {w}: the best time from the pool swims' lengths beats it: swim time (rests out) {swim}; "
              f"race clock (rests in) {race}" for w, (swim, race) in zip(words, beats, strict=True)),
            f"  pool swims whose files were not read (left out of the times from the lengths): {unread}",
            "  swims he left out of the records (left out of these times and of the best stored race "
            f"clock): {left_out}"]


TAMPERED = "2 (raw_file_changed 1, raw_file_missing 1)"
SEASON_REPORT = [
    "TRAILDEN SWIM CHECK",
    "reads only and changes nothing; fixed words and counts only (safe to paste)",
    f"engine version: {ENGINE_VERSION}",
    "swim workouts: 11 (from a file 10, without a file 1)",
    "  swims only by his own sport change: 1; swims he changed to another sport (left out): 1",
    "  stored best-effort rows that don't read (counted as no effort): 0",
    "files to read (each workout's primary, newest first, at most 500): 10",
    f"files read: 8; not read: {TAMPERED}",
    "",
    *all_time(("pool", "pool", "pool"), (("no", "no"),) * 3, unread=2),
    "",
    "BY KIND",
    *block("pool", 7, 5, 5, TAMPERED, (3, 2), (4, 190, 6), (1, 1, 1, 1), (7, 7, 3), races=(6, 6, 3),
           against=same(4, 4, 3)),
    *block("with GPS", 3, 3, 1, distance=(1, 0), efforts=(3, 3, 0)),
    *block("other", 1),
    "",
    "BY YEAR (of the workout's local day)",
    *block("2018", 2, 2, 0, efforts=(2, 2, 0)),
    *block("2019", 1, 1, 1, distance=(1, 0), efforts=(1, 1, 0)),
    *block("2023", 2, not_read=TAMPERED, efforts=(2, 2, 0), races=(2, 2, 0)),
    *block("2024", 3, 2, 2, distance=(1, 1), lengths=(1, 48, 1), pools=(0, 0, 0, 1), efforts=(2, 2, 1),
           races=(1, 1, 1), against=same(1, 1, 1)),
    *block("2025", 1, 1, 1, distance=(0, 1), lengths=(1, 66, 2), pools=(0, 0, 1, 0), efforts=(1, 1, 1),
           races=(1, 1, 1), against=same(1, 1, 1)),
    *block("2026", 2, 2, 2, distance=(2, 0), lengths=(2, 76, 3), pools=(1, 1, 0, 0), efforts=(2, 2, 1),
           races=(2, 2, 1), against=same(2, 2, 1)),
    "",
    "BY SOURCE AND FORMAT (of the workout's primary file)",
    *block("garmin_export fit", 5, 3, 3, TAMPERED, (2, 1), (2, 130, 5), (1, 0, 1, 0), (5, 5, 2),
           races=(4, 4, 2), against=same(2, 2, 2)),
    *block("garmin_export+strava_archive fit", 1, 1, 1, distance=(0, 1), lengths=(1, 48, 1),
           pools=(0, 0, 0, 1), efforts=(1, 1, 1), races=(1, 1, 1), against=same(1, 1, 1)),
    *block("strava_archive fit", 2, 2, 2, distance=(2, 0), lengths=(1, 12, 0), pools=(0, 1, 0, 0),
           efforts=(2, 2, 0), races=(1, 1, 0), against=same(1, 1, 0)),
    *block("strava_archive gpx", 1, 1, 0, efforts=(1, 1, 0)),
    *block("strava_archive tcx", 1, 1, 0, efforts=(1, 1, 0)),
    *block("no file", 1),
]

# The stored best efforts of the season, by letter (the table): what the counts above read.
EVERY = {"100m", "400m", "1500m"}
SHORT = {"100m", "400m"}
SEASON_EFFORTS = {"A": EVERY, "B": EVERY, "C": SHORT, "D": SHORT, "E": EVERY, "F": SHORT, "G": SHORT,
                  "H": SHORT, "I": SHORT, "J": SHORT, "K": set()}
# Each pool swim's stored times: (swim time, race clock) for 100, 400 and 1500 m (the module text's table).
SEASON_CLOCKS = {"A": ((80, 80), (320, 320), (1200, 1245)), "B": ((100, 100), (360, 360), (1320, 1350)),
                 "C": ((80, 80), (320, 320), None), "E": ((75, 75), (300, 300), (1125, 1140)),
                 "I": ((80, 80), (320, 320), None), "J": ((80, 80), (320, 320), None)}


def checked(*args: str) -> list[str]:
    out = io.StringIO()
    call_command("swim_check", *args, stdout=out)
    return out.getvalue().splitlines()


@pytest.mark.django_db
def test_every_count_of_the_season_has_its_known_answer(athlete: Athlete) -> None:
    found = season(athlete)
    # What the counts read is there: the stored efforts as the table says, his own changes, the kinds.
    for letter, names in SEASON_EFFORTS.items():
        row = BestEffort.objects.of(athlete).get(activity=found[letter])
        codes = {effort["code"] for effort in row.data["efforts"]}
        assert {name for name in ("100m", "400m", "1500m") if f"distance:{name}" in codes} == names, letter
    assert BestEffort.objects.of(athlete).get(activity=found["H"]).family == "swim"
    assert BestEffort.objects.of(athlete).get(activity=found["away"]).family == "run"
    assert [found[letter].indoor for letter in "ABCDEFGH"] == [True] * 5 + [False] * 3
    # The stored times the comparisons read (the table): swim time is the effort's value, the race clock is
    # next to it; the pool swim without lengths and the swims with GPS have no race clock.
    for letter, clocks in SEASON_CLOCKS.items():
        assert stored_clocks(athlete, found[letter]) == tuple(
            None if pair is None else pytest.approx(pair, abs=0.01) for pair in clocks), letter
    for letter in "DFGH":
        assert all(pair is None or pair[1] is None for pair in stored_clocks(athlete, found[letter])), letter
    # The stored records: E's swim times, with its race clock next to each; no swim with GPS is in a list.
    for name, clocks in zip(("100m", "400m", "1500m"), SEASON_CLOCKS["E"], strict=True):
        record = Achievement.objects.of(athlete).get(retired_at__isnull=True, family="swim", period="all",
                                                     effort=f"distance:{name}", rank_now=1)
        assert record.activity_id == found["E"].pk, name
        assert (record.value, record.race_s) == pytest.approx(clocks, abs=0.01), name
    with_gps = [found[letter].pk for letter in "FGH"]
    assert not Achievement.objects.of(athlete).filter(retired_at__isnull=True, activity_id__in=with_gps,
                                                      effort__startswith="distance:").exists()
    printed = checked()
    assert printed == SEASON_REPORT
    assert checked("--athlete-id", str(athlete.pk)) == SEASON_REPORT
    if DUMP:
        Path(DUMP).write_text("\n".join(printed) + "\n")


def stored_seconds(athlete: Athlete, activity: Activity) -> tuple[float | None, ...]:
    """The stored best efforts of a workout for 100, 400 and 1500 m, in seconds (None: none)."""
    data = BestEffort.objects.of(athlete).get(activity=activity).data
    found = {effort["code"]: effort["value"] for effort in data["efforts"]}
    return tuple(found.get(f"distance:{name}") for name in ("100m", "400m", "1500m"))


def stored_clocks(athlete: Athlete, activity: Activity) -> tuple[tuple[float, float | None] | None, ...]:
    """The stored (swim time, race clock) of a workout for 100, 400 and 1500 m (None: no effort)."""
    data = BestEffort.objects.of(athlete).get(activity=activity).data
    found = {effort["code"]: (effort["value"], effort.get("race_s")) for effort in data["efforts"]}
    return tuple(found.get(f"distance:{name}") for name in ("100m", "400m", "1500m"))


def set_stored(athlete: Athlete, activity: Activity, name: str, seconds: float,
               race: float | None = None) -> None:
    """Write a known time into a workout's stored best effort, and (when given) a known race clock next to
    it: the stored times are worked out from the same lengths the check reads, so the two never differ by
    themselves."""
    row = BestEffort.objects.of(athlete).get(activity=activity)
    data = row.data
    (effort,) = (effort for effort in data["efforts"] if effort["code"] == f"distance:{name}")
    effort["value"] = seconds
    if race is not None:
        effort["race_s"] = race
    BestEffort.objects.of(athlete).filter(pk=row.pk).update(data=data)


@pytest.mark.django_db
def test_the_lengths_against_the_stored_efforts_and_the_stored_records(athlete: Athlete) -> None:
    """Six pool swims, a fast GPS swim and a fast "generic" one, with stored times set by known amounts:

    - P1 to P4: 8 lengths of 25 m in 20 s (100 m from the lengths: 80 s on both clocks), the stored 100 m
      (swim time) set to 80.99 (the same: 0.99 s), 81.0 (the same: 1 s), 81.01 (faster: 1.01 s) and 78.99
      (slower: 1.01 s); the stored race clock of P2 set to 81.01 (faster) and of P4 to 78.99 (slower);
    - P5: the same with a 30 s rest after every 2 lengths: 80 s on swim time, 110 s on the race clock; its
      stored 100 m set to 110, as an engine before 0.1.2 would have stored it (the rests in): faster on swim
      time; the same on the race clock (its stored race clock, 110, is not touched);
    - P6: 60 lengths, its stored efforts taken away, as before the lengths were read: it makes 100, 400 and
      1500 m (80, 320 and 1200 s) with no stored effort;
    - G1: open water with GPS, 1.8 m/s for 100 s: 100 m in 55.6 s, and in no list (a swim with GPS);
    - O1: a "generic" swim without positions, 1.6 m/s for 300 s: the 100 and 400 m records (62.5 and 250 s;
      other).

    No time from the lengths beats the 100 or 400 m record (80 against 63, 320 against 250); there is no
    1500 m record, so P6's 1500 m beats nothing: no stored best. On the race clock the lengths' best 100 m (80
    s) does not beat the best stored race clock (78.99); for 400 and 1500 m no pool swim has a stored one."""
    pools = [pool(at(2026, 5, day), 8, 25.0, 20) for day in (4, 5, 6, 7)]
    resting = to_fit(Scenario(pool_lengths(8, 25.0, 20, rest_every=2, rest_s=30), "swimming", "lap_swimming",
                              start=at(2026, 5, 8), origin=None, start_altitude_m=None, lengths=True,
                              pool_length_m=25.0))
    long_swim = pool(at(2026, 5, 9), 60, 25.0, 20, record_distance=False)
    gps = open_water(at(2026, 5, 10), seconds=100, speed=1.8)
    generic = to_fit(Scenario((Leg(300, 1.6, 130),), "swimming", "generic", start=at(2026, 5, 11),
                              origin=None, start_altitude_m=None))
    _, stored = store_all(athlete, *pools, resting, long_swim, gps, generic, kind=GARMIN)
    run_jobs()
    swims = [activity_of(athlete, outcome.raw_file_id) for outcome in stored]
    assert stored_clocks(athlete, swims[4])[0] == pytest.approx((80, 110), abs=0.01)  # 1 rest in the 110
    assert stored_clocks(athlete, swims[5]) == tuple(pytest.approx(pair) for pair in (
        (80, 80), (320, 320), (1200, 1200)))
    for activity, seconds, race in zip(swims[:5], (80.99, 81.0, 81.01, 78.99, 110.0),
                                       (None, 81.01, None, 78.99, None), strict=True):
        set_stored(athlete, activity, "100m", seconds, race)
    row = BestEffort.objects.of(athlete).get(activity=swims[5])
    BestEffort.objects.of(athlete).filter(pk=row.pk).update(data={**row.data, "efforts": []})
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        records.recompute(athlete.pk)
    printed = checked()
    section = printed.index("ALL-TIME BEST (the stored swim records, as the records page shows them)")
    assert printed[section:section + 11] == all_time(
        ("other", "other", "none"), (("no", "no"), ("no", "no stored best"),
                                     ("no stored best", "no stored best")))
    kinds = printed[printed.index("BY KIND") + 1:printed.index("BY YEAR (of the workout's local day)") - 1]
    assert kinds == [
        *block("pool", 6, 6, 6, distance=(5, 1), lengths=(6, 100, 3), pools=(6, 0, 0, 0), efforts=(5, 0, 0),
               races=(5, 0, 0), missing=(1, 1, 1),
               against=(((2, 2, 1), (1, 3, 1)), NOTHING[1], NOTHING[2])),
        *block("with GPS", 1, 1, 1, distance=(1, 0), efforts=(1, 0, 0)),
        *block("other", 1, 1, 1, distance=(1, 0), efforts=(1, 1, 0))]


def everything_stored(data_dir: Path) -> tuple[dict[str, list[dict[str, Any]]], list[tuple[Any, ...]],
                                               list[tuple[str, int, int, bytes]]]:
    """Every row of the app's own tables, the job queue, and every file under the data folder (its path,
    size, time of change and bytes)."""
    rows = {model._meta.label: list(model._default_manager.order_by("pk").values())
            for app in ("core", "training") for model in apps.get_app_config(app).get_models()}
    with connection.cursor() as cursor:
        cursor.execute("SELECT id, status, task_name, args FROM procrastinate_jobs ORDER BY id")
        jobs = list(cursor.fetchall())
    found = [(str(path.relative_to(data_dir)), path.stat().st_size, path.stat().st_mtime_ns,
              path.read_bytes()) for path in sorted(data_dir.rglob("*")) if path.is_file()]
    return rows, jobs, found


@pytest.mark.django_db
def test_a_swim_he_left_out_of_the_records_is_left_out_of_the_best_times_and_counted(
        athlete: Athlete) -> None:
    """Swim records fix, part 2. Two pool swims with lengths: Q, 8 lengths of 25 m in 18 s (100 m in 72 s),
    and P, 8 in 20 s (80 s), whose stored race clock is set to 85 s. Q held the 100 m record; he left it out,
    so P holds it now (80 s). The best time from the lengths is then P's own (it equals the record: no);
    without the left-out Q it would be 72 s and "beat" it. On the race clock P's 80 s beats the best stored
    race clock of the pool swims (P's 85 s): Q's 72 s, left out, is not that best either. One swim left out,
    counted."""
    _, (quick, plain) = store_all(athlete, pool(at(2026, 5, 4), 8, 25.0, 18),
                                  pool(at(2026, 5, 5), 8, 25.0, 20), kind=GARMIN)
    run_jobs()
    quick_swim, plain_swim = activity_of(athlete, quick.raw_file_id), activity_of(athlete, plain.raw_file_id)
    set_stored(athlete, plain_swim, "100m", 80.0, 85.0)
    processing.set_records_choice(athlete.pk, quick_swim.pk, RECORDS_LEFT_OUT)
    run_jobs()
    printed = checked()
    section = printed.index("ALL-TIME BEST (the stored swim records, as the records page shows them)")
    assert printed[section:section + 11] == all_time(
        ("pool", "none", "none"), (("no", "yes"), ("no time from lengths",) * 2,
                                   ("no time from lengths",) * 2), left_out=1)


@pytest.mark.django_db
def test_a_swim_file_that_is_neither_lap_swimming_nor_with_gps_is_other(athlete: Athlete) -> None:
    """An old watch's "generic" swim without positions: the efforts treat it as a pool swim (indoor), the
    check counts it apart, as ``other``, so it is never taken for a real lap swim."""
    generic = to_fit(Scenario(pool_lengths(20, 25.0, 20), "swimming", "generic", start=at(2017, 5, 2),
                              origin=None, start_altitude_m=None))
    _, (stored,) = store_all(athlete, generic, kind=GARMIN)
    run_jobs()
    assert activity_of(athlete, stored.raw_file_id).indoor  # a pool swim to the efforts
    printed = checked()
    # It holds the 100 and 400 m records, and no pool swim has lengths to compare.
    section = printed.index("ALL-TIME BEST (the stored swim records, as the records page shows them)")
    assert printed[section:section + 11] == all_time(("other", "other", "none"),
                                                     (("no time from lengths",) * 2,) * 3)
    kinds = printed[printed.index("BY KIND") + 1:printed.index("BY YEAR (of the workout's local day)") - 1]
    assert kinds == [*block("pool", 0), *block("with GPS", 0),
                     *block("other", 1, 1, 1, distance=(1, 0), efforts=(1, 1, 0))]


@pytest.mark.django_db
def test_it_changes_nothing(athlete: Athlete, data_dir: Path) -> None:
    season(athlete)
    before = everything_stored(data_dir)
    assert len(before[2]) >= 20  # the files and their streams were there to be read
    checked()
    assert everything_stored(data_dir) == before


@pytest.mark.django_db(transaction=True)
def test_the_rows_are_read_in_a_read_only_transaction(athlete: Athlete,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """On the NAS the check's transaction is the outermost one: it is made read-only, so not even a slip in
    the check's own code could write a row."""
    real = swim_check._find_swims

    def write_then_read(athlete_id: int) -> swim_check.Found:
        Athlete.objects.create(email="slip@example.invalid")
        return real(athlete_id)

    monkeypatch.setattr(swim_check, "_find_swims", write_then_read)
    with pytest.raises(DatabaseError, match="read-only transaction"):
        checked()
    assert not Athlete.objects.filter(email="slip@example.invalid").exists()
    monkeypatch.setattr(swim_check, "_find_swims", real)
    assert checked()[3] == "swim workouts: 0 (from a file 0, without a file 0)"


@pytest.mark.django_db
def test_at_most_max_files_are_read_newest_first_with_a_progress_line_every_so_many(
        athlete: Athlete, monkeypatch: pytest.MonkeyPatch) -> None:
    season(athlete)
    monkeypatch.setattr(swim_check, "MAX_FILES", 4)
    monkeypatch.setattr(swim_check, "PROGRESS_EVERY", 2)
    printed = checked()
    # The newest four with a file: C, A (2026), B (2025), E (2024); the six older ones are not read.
    assert printed[6:10] == ["files to read (each workout's primary, newest first, at most 4): 4",
                             "  files done so far: 2 of 4", "  files done so far: 4 of 4",
                             "files read: 4; not read: 6 (over_the_limit 6)"]
    by_year = printed[printed.index("2023") + 1:printed.index("2024")]
    assert by_year[1] == "  files read: 0 (FIT 0); not read: 2 (over_the_limit 2)"


@pytest.mark.django_db
def test_which_athlete(athlete: Athlete, other_athlete: Athlete) -> None:
    with pytest.raises(CommandError, match=r"^swim_check: refused: athlete_ambiguous \(give --athlete-id\)$"):
        checked()
    with pytest.raises(CommandError, match=r"^swim_check: refused: no_such_athlete$"):
        checked("--athlete-id", "999999")
    with pytest.raises(CommandError, match=r"invalid"):
        checked("--athlete-id", "-1")
    season(other_athlete)
    assert checked("--athlete-id", str(athlete.pk))[3] == "swim workouts: 0 (from a file 0, without a file 0)"
    assert checked("--athlete-id", str(other_athlete.pk)) == SEASON_REPORT


@pytest.mark.django_db
def test_no_athlete_is_refused() -> None:
    with pytest.raises(CommandError, match=r"^swim_check: refused: no_athlete$"):
        checked()


# ------------------------------------------------------------------ one FIT file (fit_facts)


def length(kind: str, start_s: float | None, seconds: float | None, *, end: bool = True,
           late_s: float = 11.0) -> dict[str, Any]:
    """A decoded ``length`` message: its type, its start, its timer time (None: the field is missing) and,
    with ``end``, its elapsed time (what says when it ended). Its ``timestamp`` is ``late_s`` after its end,
    as a real watch writes it: the check must not read it."""
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    message: dict[str, Any] = {"length_type": kind}
    if start_s is not None:
        message["start_time"] = t0 + timedelta(seconds=start_s)
        if seconds is not None:
            message["timestamp"] = t0 + timedelta(seconds=start_s + seconds + late_s)
    if seconds is not None:
        message["total_timer_time"] = seconds
        if end:
            message["total_elapsed_time"] = seconds
    return message


def swim(count: int, pool_m: object = 50.0, **fields: Any) -> dict[str, list[dict[str, Any]]]:
    """Decoded messages of a pool swim: ``count`` active lengths of 60 s with a 30 s idle one after each."""
    lengths = []
    for n in range(count):
        lengths += [length("active", n * 90, 60, **fields), length("idle", n * 90 + 60, 30)]
    return {"session_mesgs": [{"pool_length": pool_m}], "length_mesgs": lengths, "record_mesgs": [{}]}


def test_the_records_distance_is_one_number_at_least() -> None:
    def records(*values: object) -> bool:
        return swim_check.fit_facts({"record_mesgs": [{"distance": v} for v in values]}).record_distance

    assert records(None, None, 12.5)
    assert records(0)
    assert not records(None, float("nan"), True, "12", [1.0])
    assert not swim_check.fit_facts({"record_mesgs": [{}, {"speed": 1.0}]}).record_distance
    assert not swim_check.fit_facts({}).record_distance


@pytest.mark.parametrize(("metres", "size"), [
    (25.0, "25 m"), (25.04, "25 m"), (24.96, "25 m"), (50.0, "50 m"), (22.86, "25 yd"), (22.9, "25 yd"),
    (33.33, "other"), (25.06, "other"), (45.72, "other"), (20.0, "other")])
def test_the_pool_sizes(metres: float, size: str) -> None:
    assert swim_check.fit_facts({"session_mesgs": [{"pool_length": metres}]}).pool == size


@pytest.mark.parametrize("value", [None, 0, -25.0, float("nan"), float("inf"), True, "25"])
def test_a_session_that_names_no_pool_length(value: object) -> None:
    facts = swim_check.fit_facts(swim(30, value))
    assert facts.pool is None
    assert (facts.with_lengths, facts.active, facts.idle) == (True, 30, 30)
    # No pool length: no metres, so no distance is made and there are no times.
    assert facts.makes == (False, False, False)
    assert facts.swim_time == facts.race_clock == (None, None, None)


def test_the_first_session_that_names_a_pool_length_counts() -> None:
    sessions = [{"pool_length": None}, {"pool_length": 50.0}, {"pool_length": 25.0}]
    assert swim_check.fit_facts({"session_mesgs": sessions}).pool == "50 m"


@pytest.mark.parametrize(("pool_m", "needed"), [
    (25.0, (4, 16, 60)), (50.0, (2, 8, 30)), (22.86, (5, 18, 66)), (33.33, (3, 12, 45)), (33.34, (3, 12, 45)),
    (31.17, (4, 13, 49))])
def test_the_lengths_a_distance_takes(pool_m: float, needed: tuple[int, int, int]) -> None:
    """Whole lengths. FIT keeps the pool length to 0.01 m: 3 lengths of a 33 1/3 m pool are 100 m, though
    3 x 33.33 is 99.99."""
    assert tuple(swim_check.lengths_needed(metres, pool_m) for metres in (100.0, 400.0, 1500.0)) == needed


def test_the_times_from_the_lengths() -> None:
    # 50 m lengths of 60 s, a 30 s rest after each: 2, 8 and 30 lengths in a row.
    both = swim_check.fit_facts(swim(30))
    assert both.makes == (True, True, True)
    assert both.swim_time == (120.0, 480.0, 1800.0)  # the rests out
    assert both.race_clock == (150.0, 690.0, 2670.0)  # the rests in: 1, 7 and 29 of them
    short = swim_check.fit_facts(swim(29))  # 1450 m
    assert short.makes == (True, True, False)
    assert (short.swim_time[2], short.race_clock[2]) == (None, None)
    yards = swim_check.fit_facts(swim(65, 22.86))  # 1485.9 m: 66 lengths make 1500 m
    assert yards.makes == (True, True, False)
    assert yards.swim_time[:2] == (300.0, 1080.0)  # 5 and 18 lengths: 114.3 and 411.5 m, so slow
    assert swim_check.fit_facts(swim(66, 22.86)).swim_time[2] == 3960.0
    thirds = swim_check.fit_facts(swim(45, 33.33))
    assert thirds.makes == (True, True, True)
    assert thirds.swim_time == (180.0, 720.0, 2700.0)
    assert not swim_check.fit_facts(swim(44, 33.33)).makes[2]
    idle_only = {"session_mesgs": [{"pool_length": 50.0}],
                 "length_mesgs": [length("idle", n * 60, 60) for n in range(40)]}
    assert swim_check.fit_facts(idle_only).makes == (False, False, False)  # rests make no metres


def test_the_fastest_run_of_lengths_counts() -> None:
    # 25 m lengths of 40, 20, 20, 20, 20 and 40 s, no rests: 100 m is best in lengths 2 to 5.
    lengths = [length("active", start, seconds) for start, seconds in
               ((0, 40), (40, 20), (60, 20), (80, 20), (100, 20), (120, 40))]
    facts = swim_check.fit_facts({"session_mesgs": [{"pool_length": 25.0}], "length_mesgs": lengths})
    assert (facts.swim_time[0], facts.race_clock[0]) == (80.0, 80.0)
    # A long rest in the middle: the race clock takes the run around it, swim time leaves rests out anyway.
    rested = [length("active", start, 20) for start in (0, 20, 40, 400, 420, 440)]
    facts = swim_check.fit_facts({"session_mesgs": [{"pool_length": 25.0}], "length_mesgs": rested})
    assert (facts.swim_time[0], facts.race_clock[0]) == (80.0, 420.0)


def test_each_clock_needs_its_own_fields() -> None:
    # No elapsed time of a length: the race clock can't tell when it ended (its timestamp is not its end);
    # swim time still can.
    no_ends = swim_check.fit_facts(swim(30, end=False))
    assert (no_ends.race_clock, no_ends.swim_time) == ((None, None, None), (120.0, 480.0, 1800.0))
    assert no_ends.makes == (True, True, True)  # made, whatever the times say
    assert (no_ends.with_start, no_ends.with_elapsed, no_ends.with_timer, no_ends.laid) == (30, 0, 30, False)
    whole = swim_check.fit_facts(swim(30))
    assert (whole.with_start, whole.with_elapsed, whole.with_timer, whole.laid) == (30, 30, 30, True)
    # No start time: no race clock either.
    no_starts = swim(30)
    for message in no_starts["length_mesgs"]:
        del message["start_time"]
    facts = swim_check.fit_facts(no_starts)
    assert (facts.race_clock, facts.swim_time) == ((None, None, None), (120.0, 480.0, 1800.0))
    assert (facts.with_start, facts.with_elapsed, facts.laid) == (0, 30, False)
    # No timer time of a length: swim time can't add the run up, and then there is no time by distance at
    # all, as in the engine (a faster run could hide behind the missing time). The lengths are still laid.
    messages = swim(30)
    for message in messages["length_mesgs"]:
        if message["length_type"] == "active":
            del message["total_timer_time"]
    no_timer = swim_check.fit_facts(messages)
    assert (no_timer.race_clock, no_timer.swim_time) == ((None, None, None), (None, None, None))
    assert (no_timer.with_timer, no_timer.laid, no_timer.makes) == (0, True, (True, True, True))
    # Lengths out of order on the clock: no race clock.
    shuffled = swim(30)
    shuffled["length_mesgs"].reverse()
    assert swim_check.fit_facts(shuffled).race_clock == (None, None, None)
    # A run that takes no time at all is no time on either clock.
    still = swim(30)
    t0 = still["length_mesgs"][0]["start_time"]
    for message in still["length_mesgs"]:
        message["start_time"] = message["timestamp"] = t0
        message["total_timer_time"] = message["total_elapsed_time"] = 0.0
    facts = swim_check.fit_facts(still)
    assert facts.swim_time == facts.race_clock == (None, None, None)


def test_a_length_ends_when_its_elapsed_time_is_over_not_at_its_timestamp() -> None:
    """As a real watch writes them: starts in whole seconds, times in milliseconds, the message written late
    (after the next length has started). The lengths are laid end to end on their own times."""
    times = (19.563, 20.437, 20.2, 19.8)  # they really start at 0, 19.563, 40.0 and 60.2
    lengths = [length("active", start, seconds, late_s=30.0)
               for start, seconds in zip((0, 20, 40, 60), times, strict=True)]
    assert lengths[0]["timestamp"] > lengths[2]["start_time"]  # read as an end, they would be out of order
    facts = swim_check.fit_facts({"session_mesgs": [{"pool_length": 25.0}], "length_mesgs": lengths})
    assert facts.laid
    assert facts.swim_time[0] == pytest.approx(80.0)
    assert facts.race_clock[0] == pytest.approx(80.0)  # not 79.8 (60 + 19.8): no second lost to rounding
    # A real gap (the timer paused) is kept: the next length starts on its own start.
    paused = [length("active", start, 20.0) for start in (0, 20, 40, 60 + 2.5)]
    facts = swim_check.fit_facts({"session_mesgs": [{"pool_length": 25.0}], "length_mesgs": paused})
    assert facts.race_clock[0] == pytest.approx(82.5)
    # A length that starts well before the one before ended: out of order, no race clock; swim time stays.
    crossed = [length("active", start, 20.0) for start in (0, 20, 37.5, 60)]
    facts = swim_check.fit_facts({"session_mesgs": [{"pool_length": 25.0}], "length_mesgs": crossed})
    assert (facts.laid, facts.race_clock[0], facts.swim_time[0]) == (False, None, 80.0)
    # A rest without its times is skipped: the length after it starts on its own start.
    rest = [length("active", 0, 20.0), length("active", 20, 20.0), {"length_type": "idle"},
            length("active", 70, 20.0), length("active", 90, 20.0)]
    facts = swim_check.fit_facts({"session_mesgs": [{"pool_length": 25.0}], "length_mesgs": rest})
    assert (facts.laid, facts.race_clock[0]) == (True, 110.0)


@pytest.mark.parametrize(("lengths_s", "stored_s", "word"), [
    (80.0, 80.0, "same"), (80.0, 80.99, "same"), (80.0, 81.0, "same"), (80.0, 81.01, "faster"),
    (80.0, 79.01, "same"), (80.0, 79.0, "same"), (80.0, 78.99, "slower"), (75.0, 1245.0, "faster")])
def test_faster_the_same_within_a_second_or_slower(lengths_s: float, stored_s: float, word: str) -> None:
    assert swim_check.against(lengths_s, stored_s) == word


@pytest.mark.parametrize(("best_s", "record_s", "word"), [
    (79.4, 80.0, "yes"), (79.5, 80.4, "no"), (79.6, 80.4, "no"), (80.0, 80.0, "no"), (80.5, 80.0, "no"),
    (78.6, 79.5, "yes"), (None, 80.0, "no time from lengths"), (None, None, "no time from lengths"),
    (79.0, None, "no stored best")])
def test_beating_a_record_takes_fewer_whole_seconds(best_s: float | None, record_s: float | None,
                                                    word: str) -> None:
    """As the records compare times: whole seconds, rounded half up; equalling a record is not beating it."""
    assert swim_check.beats(best_s, record_s) == word


def test_lengths_of_neither_type_are_neither_active_nor_idle() -> None:
    messages = {"length_mesgs": [length("active", 0, 60), length("idle", 60, 30), {"length_type": 7}, {}]}
    facts = swim_check.fit_facts(messages)
    assert (facts.with_lengths, facts.active, facts.idle) == (True, 1, 1)


# ------------------------------------------------------------------ the fix round after the review (14 Dec)

T_ZERO = datetime(2026, 1, 1, tzinfo=UTC)  # ``length``'s clock


def lengths_of(*times: float | tuple[float, float], pool_m: float = 25.0, first_s: float = 0.0,
               sessions: int = 1) -> dict[str, list[dict[str, Any]]]:
    """Decoded messages of active lengths one after the other from ``first_s``: each its seconds (timer and
    elapsed time), or (timer time, elapsed time)."""
    found, at = [], first_s
    for one in times:
        timer, whole = one if isinstance(one, tuple) else (one, one)
        message = length("active", at, whole)
        message["total_timer_time"] = timer
        found.append(message)
        at += whole
    return {"session_mesgs": [{"pool_length": pool_m}] * sessions, "length_mesgs": found,
            "record_mesgs": [{}]}


def test_the_checks_own_times_follow_the_engines_rules_for_odd_lengths() -> None:
    """So that "same" stays true for them. Each number is the review's (its probes 4 and 5), worked out by
    the check's own code."""
    # A length no swimmer swims (25 m in 2 s): the runs with it give no time. 100 m is four honest lengths.
    phantom = swim_check.fit_facts(lengths_of(25, 25, 2, 25, 25, 25, 25, 25, 25))
    assert (phantom.swim_time[0], phantom.race_clock[0]) == (100.0, 100.0)  # not 77 s
    # Exactly the top speed (25 m in 10 s) is a swimmer's.
    edge = swim_check.fit_facts(lengths_of(10, 10, 10, 10))
    assert (edge.swim_time[0], edge.race_clock[0]) == (40.0, 40.0)
    # A timer time of 0: as one without. No time by distance on either clock; the distance is still made.
    zero = swim_check.fit_facts(lengths_of(25, (0, 25), 25, 25, 25))
    assert (zero.makes[0], zero.swim_time[0], zero.race_clock[0]) == (True, None, None)  # not 75 s
    # A timer time above the elapsed time: such a run has no race clock (not "swim time 120, race clock 80").
    above = swim_check.fit_facts(lengths_of(*((30, 20),) * 4))
    assert (above.swim_time[0], above.race_clock[0]) == (120.0, None)
    mixed = swim_check.fit_facts(lengths_of((30, 20), 20, 20, 20, 20))
    assert (mixed.swim_time[0], mixed.race_clock[0]) == (80.0, 80.0)  # the run without it keeps its clock
    # One tick (a millisecond) above is rounding (review 2, K1): every run keeps its race clock. Two is not.
    tick = swim_check.fit_facts(lengths_of(*((20.001, 20),) * 60))
    for swim, race in zip(tick.swim_time, tick.race_clock, strict=True):  # and never below the swim time
        assert swim is not None
        assert race is not None
        assert race >= swim
        assert race == pytest.approx(swim, abs=1e-9)
    two = swim_check.fit_facts(lengths_of(*((20.002, 20),) * 4))
    assert (two.swim_time[0], two.race_clock[0]) == (pytest.approx(80.008), None)
    # More than one session, or a pool length outside 10 to 150 m: the lengths are not used, so they make
    # no distance here either (the engine reads such a file as it did before the lengths).
    for unused in (lengths_of(*[60] * 30, sessions=2), lengths_of(*[60] * 30, pool_m=9.99),
                   lengths_of(*[60] * 30, pool_m=150.01)):
        facts = swim_check.fit_facts(unused)
        assert (facts.makes, facts.swim_time, facts.race_clock) == ((False,) * 3, (None,) * 3, (None,) * 3)
    for used in (lengths_of(*[60] * 30, pool_m=10.0), lengths_of(*[60] * 30, pool_m=150.0)):
        assert swim_check.fit_facts(used).makes[0]


def test_the_odd_shapes_of_a_file_are_counted() -> None:
    def shapes(messages: dict[str, list[dict[str, Any]]]) -> tuple[int, bool, int, int, int]:
        facts = swim_check.fit_facts(messages)
        return facts.sessions, facts.pool_outside, facts.timer_zero, facts.too_fast, facts.timer_above

    assert shapes(lengths_of(25, 25, 25, 25)) == (1, False, 0, 0, 0)
    assert shapes(lengths_of(25, 25, 2, 25, 9.9, 10)) == (1, False, 0, 2, 0)
    assert shapes(lengths_of(25, (0, 25), (0, 25))) == (1, False, 2, 0, 0)
    assert shapes(lengths_of((30, 20), (20.0004, 20), (20.001, 20), (20.01, 20))) == (1, False, 0, 0, 3)
    assert shapes(lengths_of(25, 25, sessions=3)) == (3, False, 0, 0, 0)
    assert shapes(lengths_of(2, 2, pool_m=9.0)) == (1, True, 0, 0, 0)  # no pool length taken: none too fast
    assert shapes(lengths_of(25, pool_m=655.35)) == (1, True, 0, 0, 0)
    assert swim_check.fit_facts(lengths_of(25, pool_m=9.0)).pool == "other"  # still said as named
    both = lengths_of(25, 25)
    both["session_mesgs"] = [{"pool_length": 400.0}, {"pool_length": 25.0}]
    assert shapes(both) == (2, False, 0, 0, 0)  # one of them is in the range
    assert shapes({"session_mesgs": [{}], "length_mesgs": []}) == (1, False, 0, 0, 0)


def test_the_facts_of_a_file_print_no_time() -> None:
    """Review 2, K2 (as C4 for the engine's ``LengthEffort``): the times are for the comparisons only."""
    facts = swim_check.fit_facts(lengths_of(19.563, 20.437, 20.201, 19.799))
    assert facts.swim_time[0] is not None
    text = f"{facts!r} {facts}"
    assert "swim_time" not in text
    assert "race_clock" not in text
    assert re.search(r"\d\.\d", text) is None, text


def test_lengths_cut_short_by_the_recording_are_counted() -> None:
    """The review's S1 shape (its probe 2): fewer of a length's seconds are in the records, with the timer
    running, than the length took."""
    start = int(T_ZERO.timestamp())
    running = [True] * 200

    def cut(messages: dict[str, list[dict[str, Any]]], grid: Any = (start, running)) -> int | None:
        return swim_check.fit_facts(messages, grid).cut_short

    assert cut(lengths_of(40, 40, 40, 40)) == 0  # all inside the recording
    assert cut(lengths_of(40, 40, 40, 40, first_s=-28)) == 1  # the first started 28 s before the first record
    assert cut(lengths_of(40, first_s=172)) == 1  # it ends 12 s after the last record
    stopped = [not 45 <= second < 73 for second in range(200)]
    assert cut(lengths_of(40, 40, 40, 40), (start, stopped)) == 1  # the timer stopped inside the second
    # A first record written a second late is not that; two seconds late is.
    assert cut(lengths_of(40, 40, first_s=-1)) == 0
    assert cut(lengths_of(40, 40, first_s=-2.5)) == 1
    # A length whose elapsed time holds a pause its timer time leaves out, the records' timer stopped for it:
    # nothing is missing (its own time is its timer time).
    paused = [not 20 <= second < 40 for second in range(200)]
    assert cut(lengths_of((40, 60)), (start, paused)) == 0
    assert cut(lengths_of((40, 60)), (start, [not 20 <= second < 45 for second in range(200)])) == 1
    # A timer time of 0, or above the elapsed time: the length's own time is its elapsed time.
    assert cut(lengths_of((0, 40), (55, 40))) == 0
    # It can't be said without the records' seconds, or when the lengths are not laid on the clock.
    assert cut(lengths_of(40, 40), None) is None
    assert swim_check.fit_facts(lengths_of(40, 40)).cut_short is None
    unlaid = lengths_of(40, 40)
    del unlaid["length_mesgs"][1]["total_elapsed_time"]
    assert cut(unlaid) is None
    assert cut({"session_mesgs": [{"pool_length": 25.0}], "length_mesgs": [length("idle", 0, 30)]}) == 0


def odd_swim(start: datetime, seconds: tuple[int, ...], pool_m: float = 25.0, sub_sport: str = "lap_swimming",
             origin: tuple[float, float] | None = None) -> bytes:
    """A swim with a ``length`` message per leg, each ``pool_m`` in its seconds; records with no distance and
    no speed for a pool swim, the device's own for one with positions."""
    legs = tuple(Leg(one, pool_m / one, 130) for one in seconds)
    return to_fit(Scenario(legs, "swimming", sub_sport, start=start, origin=origin,
                           start_altitude_m=None if origin is None else 100.0,
                           device_distance=origin is not None, device_speed=origin is not None, lengths=True,
                           pool_length_m=pool_m))


@pytest.mark.django_db
def test_the_shapes_are_counted_and_the_times_still_read_same(athlete: Athlete) -> None:
    """Through the command, on made-up files: a pool swim with a miscounted length (25 m in 2 s), a pool swim
    in a 9 m pool, and a swim with GPS whose file also names a pool and has lengths."""
    phantom = (25, 25, 2, *[25] * 16)  # 100 m: 100 s; 400 m: the sixteen honest lengths, 400 s
    store_all(athlete, odd_swim(at(2026, 3, 2), phantom), odd_swim(at(2026, 3, 3), (20,) * 30, pool_m=9.0),
              odd_swim(at(2026, 3, 4), (40,) * 8, sub_sport="open_water", origin=ORIGIN), kind=GARMIN)
    run_jobs()
    first, tiny, lake = Activity.objects.of(athlete).order_by("start_time")
    # The engine's side: the miscounted length is in the count and in no time; the other two files read as
    # they did before the lengths were read.
    assert (first.distance_m, first.distance_source) == (475.0, "lengths")
    assert stored_clocks(athlete, first)[:2] == ((100.0, 100.0), (400.0, 400.0))
    assert (tiny.distance_m, tiny.distance_source) == (None, "none")
    assert (lake.indoor, lake.distance_source) == (False, "device")
    printed = checked()
    pool_block = printed[printed.index("pool"):printed.index("with GPS")]
    gps_block = printed[printed.index("with GPS"):printed.index("other")]
    assert pool_block[1:7] == block("pool", 2, 2, 2, distance=(0, 2), lengths=(2, 49, 0))[1:7]
    assert pool_block[7:12] == [
        "  FIT files with length messages whose lengths are not used (a file can be in more than one): "
        "more than one session 0; not an indoor swim 0; a pool length outside 10 to 150 m 1",
        "  active lengths with a timer time of 0: 0, in 0 files (no time by distance from such a file)",
        "  active lengths faster than a swimmer (over the engine's swim top speed): 1, in 1 files (a run of "
        "lengths with one gives no time)",
        "  active lengths with a timer time above their elapsed time: 0, in 0 files (up to a millisecond "
        "each is rounding; a run that is above by more has no race clock)",
        "  active lengths cut short by the recording (the records hold fewer seconds of them than they "
        "took): 0, in 0 files; files it can't be said for: 0"]
    # The 9 m pool makes no distance (its lengths are not used), so nothing is "made with no stored effort";
    # the swim with the miscounted length reads the same as its stored times on both clocks.
    assert pool_block[15:] == [
        "  pool swims whose active lengths make it, with no stored effort: 100 m 0, 400 m 0, 1500 m 0",
        "  pool swims with a stored time and a time from the lengths; that time faster / same (within 1 s) / "
        "slower (swim time against the stored effort, race clock against the stored race clock):",
        "    100 m: swim time (rests out) 1 = 0 / 1 / 0; race clock (rests in) 1 = 0 / 1 / 0",
        "    400 m: swim time (rests out) 1 = 0 / 1 / 0; race clock (rests in) 1 = 0 / 1 / 0",
        "    1500 m: swim time (rests out) 0 = 0 / 0 / 0; race clock (rests in) 0 = 0 / 0 / 0"]
    assert gps_block[4] == "  FIT files with length messages: 1; their lengths: active 8, idle (rest) 0"
    assert gps_block[7] == (
        "  FIT files with length messages whose lengths are not used (a file can be in more than one): "
        "more than one session 0; not an indoor swim 1; a pool length outside 10 to 150 m 0")
    assert ("  1500 m: the best time from the pool swims' lengths beats it: swim time (rests out) no time "
            "from lengths; race clock (rests in) no time from lengths") in printed
    assert ("  100 m: the best time from the pool swims' lengths beats it: swim time (rests out) no; race "
            "clock (rests in) no") in printed


@pytest.mark.django_db
def test_a_swim_whose_lengths_give_no_time_is_not_missing_an_effort(athlete: Athlete) -> None:
    """Review 2, K3: every run of this pool swim holds a length no swimmer swims (25 m in 2 s), so its lengths
    make 100 and 400 m and give no time, and it rightly has no stored effort. That is not "missing"."""
    store_all(athlete, odd_swim(at(2026, 3, 2), (25, 2) * 8), kind=GARMIN)
    run_jobs()
    swim = Activity.objects.of(athlete).get()
    assert (swim.distance_m, swim.distance_source) == (400.0, "lengths")
    assert stored_clocks(athlete, swim) == (None, None, None)
    printed = checked()
    pool_block = printed[printed.index("pool"):printed.index("with GPS")]
    assert "  pool swims whose active lengths make it, with no stored effort: 100 m 0, 400 m 0, 1500 m 0" \
        in pool_block


def test_the_one_public_lap_swim_has_none_of_the_odd_shapes() -> None:
    """A real Garmin lap swim (the engine tests' public sample): every active length lies inside the
    recording, none is too fast, none has a timer time of 0 or above its elapsed time. So the threshold
    of "cut short" (``CUT_SHORT_S``) does not count an ordinary watch's files."""
    samples = Path(__file__).resolve().parents[3] / "engine" / "tests" / ".public-samples"
    path = samples / "event_timestamp.fit"
    if not path.is_file():
        pytest.skip("public samples not fetched (run engine/scripts/fetch_public_samples.py)")
    loaded = swim_check.load_bytes(path.read_bytes())
    messages = swim_check.decode_fit(loaded.data)
    grid = swim_check._grid(loaded, messages)
    assert grid is not None
    facts = swim_check.fit_facts(messages, grid)
    assert facts.active > 100
    assert facts.laid
    assert (facts.sessions, facts.pool_outside) == (1, False)
    assert (facts.timer_zero, facts.too_fast, facts.timer_above, facts.cut_short) == (0, 0, 0, 0)
