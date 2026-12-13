"""The swim check (``trailden-web swim_check``): every count it prints, with a known answer; that it changes
nothing; its limit and progress lines; its refusals; and the counting of one FIT file (``fit_facts``).

The made-up season (``season``), stored through the real paths and read by the real jobs; every value made up:

=====  ==================  ======================  ====  =======  ===========  ======  ==================
swim   file                source                  year  records  lengths      pool    stored efforts
=====  ==================  ======================  ====  =======  ===========  ======  ==================
A      pool FIT            garmin_export           2026  dist.    64 / 3 rest  25 m    100, 400, 1500
B      pool FIT            garmin_export           2025  none     66 / 2 rest  25 yd   none
C      pool FIT            strava_archive          2026  dist.    12 / 0       50 m    100, 400
D      pool FIT (no lens)  strava_archive          2024  dist.    none         none    100, 400
E      pool FIT            both exports (same)     2024  none     48 / 1 rest  33.33   none
F      open water FIT      garmin_export           2019  dist.    none         none    100, 400
G      open water GPX      strava_archive          2018  -        -            -       100, 400
H      TCX "Other", swim   strava_archive          2018  -        -            -       100, 400
       by his own change
I      pool FIT, its       garmin_export           2023  dist.    20 / 0       25 m    100, 400
       stored file gone
J      pool FIT, its       garmin_export           2023  none     20 / 0       25 m    none
       stored file changed
K      by hand, no file    strava_archive          2024  -        -            -       none
=====  ==================  ======================  ====  =======  ===========  ======  ==================

Not swims: a run, and an open-water FIT he changed to a run (counted as left out). Apart
(``test_a_swim_file_that_is_neither_lap_swimming_nor_with_gps_is_other``): a "generic" swim without positions.

The times from the lengths (whole lengths: 4, 16 and 60 of 25 m; 5, 18 and 66 of 25 yd; 2 and 8 of 50 m; 3, 12
and 45 of 33.33 m), swim time / race clock in seconds, against the stored efforts:

=====  ===================  ===================  ====================  ==========================
swim   100 m                400 m                1500 m                stored 100 / 400 / 1500
=====  ===================  ===================  ====================  ==========================
A      80 / 80              320 / 320            1200 / 1245 (3 rests)  80 / 320 / 1245
B      100 / 100            360 / 360            1320 / 1350 (2 rests)  none
C      80 / 80              320 / 320            (600 m only)           80 / 320 / none
E      75 / 75              300 / 300            1125 / 1140 (1 rest)   none
=====  ===================  ===================  ====================  ==========================

So against the stored efforts: A and C the same (within 1 s) at 100 and 400 m, A faster at 1500 m on swim
time and the same on the race clock; B and E make all three with no stored effort. The stored records: I
holds 100 and 400 m (80 and 320 s, tied with A, C and D in whole seconds: the earliest stays ahead), A holds
1500 m; all pool. The best times from the lengths (E's) beat all three on both clocks. I and J have lengths
but are not read: 2 pool files left out of the times from the lengths.
"""

from __future__ import annotations

import io
import os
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
from trailden_web.training.codes import ConnectionKind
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
SEASON_AGAINST: tuple[Clocks, Clocks, Clocks] = (
    ((0, 2, 0), (0, 2, 0)), ((0, 2, 0), (0, 2, 0)), ((1, 0, 0), (0, 1, 0)))  # A and C; A alone at 1500 m


def block(name: str, workouts: int, read: int = 0, fit: int = 0, not_read: str = "0",
          distance: tuple[int, int] = (0, 0), lengths: tuple[int, int, int] = (0, 0, 0),
          pools: tuple[int, int, int, int] = (0, 0, 0, 0), efforts: tuple[int, int, int] = (0, 0, 0), *,
          missing: tuple[int, int, int] = (0, 0, 0),
          against: tuple[Clocks, Clocks, Clocks] = NOTHING) -> list[str]:
    """One group's lines, as the module text's tables say they must read: ``missing``, the pool swims whose
    lengths make 100, 400, 1500 m with no stored effort; ``against``, per distance, the pool swims whose time
    from the lengths is faster, the same or slower than their stored effort, on each clock."""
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
        f"  FIT files whose session names a pool length: {sum(pools)} (25 m {pools[0]}, 50 m {pools[1]}, "
        f"25 yd {pools[2]}, other {pools[3]})",
        f"  workouts with a stored best effort: 100 m {efforts[0]}, 400 m {efforts[1]}, 1500 m {efforts[2]}",
        f"  pool swims whose active lengths make it, with no stored effort: 100 m {missing[0]}, 400 m "
        f"{missing[1]}, 1500 m {missing[2]}",
        "  pool swims with a stored effort and a time from the lengths; that time faster / same (within 1 s) "
        "/ slower:",
        *compared,
    ]


def all_time(holders: tuple[str, str, str], beats: tuple[tuple[str, str], ...], unread: int = 0,
             fresh: str = "yes") -> list[str]:
    """The all-time section: who holds each stored record, whether the best times from the pool swims'
    lengths beat it (swim time, race clock), and the pool files not read."""
    words = ("100 m", "400 m", "1500 m")
    return ["ALL-TIME BEST (the stored swim records, as the records page shows them)",
            f"  the stored records are up to date: {fresh}",
            *(f"  {w}: held by: {holder}" for w, holder in zip(words, holders, strict=True)),
            *(f"  {w}: the best time from the pool swims' lengths beats it: swim time (rests out) {swim}; "
              f"race clock (rests in) {race}" for w, (swim, race) in zip(words, beats, strict=True)),
            f"  pool swims whose files were not read (left out of the times from the lengths): {unread}"]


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
    *all_time(("pool", "pool", "pool"), (("yes", "yes"),) * 3, unread=2),
    "",
    "BY KIND",
    *block("pool", 7, 5, 5, TAMPERED, (3, 2), (4, 190, 6), (1, 1, 1, 1), (4, 4, 1), missing=(2, 2, 2),
           against=SEASON_AGAINST),
    *block("with GPS", 3, 3, 1, distance=(1, 0), efforts=(3, 3, 0)),
    *block("other", 1),
    "",
    "BY YEAR (of the workout's local day)",
    *block("2018", 2, 2, 0, efforts=(2, 2, 0)),
    *block("2019", 1, 1, 1, distance=(1, 0), efforts=(1, 1, 0)),
    *block("2023", 2, not_read=TAMPERED, efforts=(1, 1, 0)),
    *block("2024", 3, 2, 2, distance=(1, 1), lengths=(1, 48, 1), pools=(0, 0, 0, 1), efforts=(1, 1, 0),
           missing=(1, 1, 1)),
    *block("2025", 1, 1, 1, distance=(0, 1), lengths=(1, 66, 2), pools=(0, 0, 1, 0), missing=(1, 1, 1)),
    *block("2026", 2, 2, 2, distance=(2, 0), lengths=(2, 76, 3), pools=(1, 1, 0, 0), efforts=(2, 2, 1),
           against=SEASON_AGAINST),
    "",
    "BY SOURCE AND FORMAT (of the workout's primary file)",
    *block("garmin_export fit", 5, 3, 3, TAMPERED, (2, 1), (2, 130, 5), (1, 0, 1, 0), (3, 3, 1),
           missing=(1, 1, 1),
           against=(((0, 1, 0), (0, 1, 0)), ((0, 1, 0), (0, 1, 0)), ((1, 0, 0), (0, 1, 0)))),
    *block("garmin_export+strava_archive fit", 1, 1, 1, distance=(0, 1), lengths=(1, 48, 1),
           pools=(0, 0, 0, 1), missing=(1, 1, 1)),
    *block("strava_archive fit", 2, 2, 2, distance=(2, 0), lengths=(1, 12, 0), pools=(0, 1, 0, 0),
           efforts=(2, 2, 0), against=(((0, 1, 0), (0, 1, 0)), ((0, 1, 0), (0, 1, 0)), NOTHING[2])),
    *block("strava_archive gpx", 1, 1, 0, efforts=(1, 1, 0)),
    *block("strava_archive tcx", 1, 1, 0, efforts=(1, 1, 0)),
    *block("no file", 1),
]

# The stored best efforts of the season, by letter (the table): what the counts above read.
SEASON_EFFORTS = {"A": {"100m", "400m", "1500m"}, "B": set(), "C": {"100m", "400m"}, "D": {"100m", "400m"},
                  "E": set(), "F": {"100m", "400m"}, "G": {"100m", "400m"}, "H": {"100m", "400m"},
                  "I": {"100m", "400m"}, "J": set(), "K": set()}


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
    # The stored times the comparisons read (the table), and the stored records: the best stored effort of
    # each distance, in whole seconds, held by the earliest of those that tie.
    assert stored_seconds(athlete, found["A"]) == pytest.approx((80, 320, 1245), abs=0.01)
    assert stored_seconds(athlete, found["C"])[:2] == pytest.approx((80, 320), abs=0.01)
    assert stored_seconds(athlete, found["C"])[2] is None
    for name, holder in (("100m", "I"), ("400m", "I"), ("1500m", "A")):
        record = Achievement.objects.of(athlete).get(retired_at__isnull=True, family="swim", period="all",
                                                     effort=f"distance:{name}", rank_now=1)
        assert record.activity_id == found[holder].pk, name
        best = min(round(effort["value"]) for data in BestEffort.objects.of(athlete).filter(family="swim")
                   .values_list("data", flat=True) for effort in data["efforts"]
                   if effort["code"] == f"distance:{name}")
        assert round(record.value) == best, name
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


def set_stored(athlete: Athlete, activity: Activity, name: str, seconds: float) -> None:
    """Write a known time into a workout's stored best effort (the made-up watch writes its record distance
    from the same legs as its lengths, so the two never differ by themselves)."""
    row = BestEffort.objects.of(athlete).get(activity=activity)
    data = row.data
    (effort,) = (effort for effort in data["efforts"] if effort["code"] == f"distance:{name}")
    effort["value"] = seconds
    BestEffort.objects.of(athlete).filter(pk=row.pk).update(data=data)


@pytest.mark.django_db
def test_the_lengths_against_the_stored_efforts_and_the_stored_records(athlete: Athlete) -> None:
    """Six pool swims, a fast GPS swim and a fast "generic" one, with stored times set by known amounts:

    - P1 to P4: 8 lengths of 25 m in 20 s (100 m from the lengths: 80 s on both clocks), stored 100 m set to
      80.99 (the same: 0.99 s), 81.0 (the same: 1 s), 81.01 (faster: 1.01 s) and 78.99 (slower: 1.01 s);
    - P5: the same with a 30 s rest after every 2 lengths: 80 s on swim time, 110 s on the race clock, stored
      110 (faster on swim time, the same on the race clock);
    - P6: 60 lengths, its records without a distance: no stored effort; 80, 320 and 1200 s from its lengths;
    - G1: open water with GPS, 1.8 m/s for 100 s: 100 m in 55.6 s, the stored 100 m record (with GPS);
    - O1: a "generic" swim without positions, 1.6 m/s for 300 s: the 400 m record (250 s; other).

    No time from the lengths beats the 100 or 400 m record (80 against 56, 320 against 250); there is no
    1500 m record, so P6's 1500 m beats nothing: no stored best."""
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
    assert stored_seconds(athlete, swims[4])[0] == pytest.approx(110, abs=0.01)  # the rests in: 1 rest
    for activity, seconds in zip(swims[:5], (80.99, 81.0, 81.01, 78.99, 110.0), strict=True):
        set_stored(athlete, activity, "100m", seconds)
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        records.recompute(athlete.pk)
    printed = checked()
    section = printed.index("ALL-TIME BEST (the stored swim records, as the records page shows them)")
    assert printed[section:section + 9] == all_time(
        ("with GPS", "other", "none"), (("no", "no"), ("no", "no"), ("no stored best", "no stored best")))
    kinds = printed[printed.index("BY KIND") + 1:printed.index("BY YEAR (of the workout's local day)") - 1]
    assert kinds == [
        *block("pool", 6, 6, 6, distance=(5, 1), lengths=(6, 100, 3), pools=(6, 0, 0, 0), efforts=(5, 0, 0),
               missing=(1, 1, 1), against=(((2, 2, 1), (1, 3, 1)), NOTHING[1], NOTHING[2])),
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
    assert printed[section:section + 9] == all_time(("other", "other", "none"),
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


def length(kind: str, start_s: float | None, seconds: float | None, *, end: bool = True) -> dict[str, Any]:
    """A decoded ``length`` message: its type, its start, its timer time (None: the field is missing)."""
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    message: dict[str, Any] = {"length_type": kind}
    if start_s is not None:
        message["start_time"] = t0 + timedelta(seconds=start_s)
        if end and seconds is not None:
            message["timestamp"] = t0 + timedelta(seconds=start_s + seconds)
    if seconds is not None:
        message["total_timer_time"] = seconds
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
    # No end of a length: the race clock can't tell how long a run took; swim time still can.
    no_ends = swim_check.fit_facts(swim(30, end=False))
    assert (no_ends.race_clock, no_ends.swim_time) == ((None, None, None), (120.0, 480.0, 1800.0))
    assert no_ends.makes == (True, True, True)  # made, whatever the times say
    # No timer time of a length: swim time can't add the run up; the race clock still can.
    messages = swim(30)
    for message in messages["length_mesgs"]:
        if message["length_type"] == "active":
            del message["total_timer_time"]
    no_timer = swim_check.fit_facts(messages)
    assert (no_timer.race_clock, no_timer.swim_time) == ((150.0, 690.0, 2670.0), (None, None, None))
    # Lengths out of order on the clock: no race clock.
    shuffled = swim(30)
    shuffled["length_mesgs"].reverse()
    assert swim_check.fit_facts(shuffled).race_clock == (None, None, None)
    # A run that takes no time at all is no time on either clock.
    still = swim(30)
    t0 = still["length_mesgs"][0]["start_time"]
    for message in still["length_mesgs"]:
        message["start_time"] = message["timestamp"] = t0
        message["total_timer_time"] = 0.0
    facts = swim_check.fit_facts(still)
    assert facts.swim_time == facts.race_clock == (None, None, None)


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
