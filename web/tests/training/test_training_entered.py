"""Workouts without a file (importer part 2): the rows of Strava's list entered by hand, as simple workouts.

Their identity (one per Strava row, a second import adds nothing, never joined to a workout from a file), the
numbers they take from the row, the "a row is missing" rules that must never fire for them, their load
(Strava's rating, his own over it, else the time alone), the pages, the totals and streaks, the fitness rows,
no records, and the recompute paths; and a TCX file stored as failed before the reader was tolerant, read
again by the recompute. Made-up data only (``trailden_engine.testing.archives.build_strava_export``). A test
compares values in locals where a failed assert would print a made-up name or date.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_helpers import ApiClient
from django.core.management import call_command
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from training_helpers import (
    T0,
    days,
    fresh_records,
    import_one_for_real,
    run,
    run_jobs,
    scratch,
    store_all,
    store_and_process,
)

from trailden_engine.archive import unpack
from trailden_engine.load import DEFAULT_FALLBACK_POINTS_PER_HOUR, Method
from trailden_engine.testing.archives import PERSONA, StravaExport, build_strava_export
from trailden_engine.testing.synth import Leg, Scenario, to_tcx
from trailden_engine.version import ENGINE_VERSION
from trailden_web import clock
from trailden_web.core.models import Athlete
from trailden_web.training import (
    activities_read,
    calendar_read,
    display_read,
    entered,
    fitness,
    freshness_read,
    locks,
    merge_entered,
    processing,
    recompute,
    records,
    records_read,
    routes,
)
from trailden_web.training.codes import ConnectionKind, RawFileStatus
from trailden_web.training.entered import EnteredWorkout
from trailden_web.training.importers import strava, strava_csv
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityEdit,
    ActivityLoad,
    BestEffort,
    MetricSnapshot,
    RawFile,
    SourceConnection,
    SourceRecord,
    with_file,
)

STAMP = "20311231T235959Z"
# The made-up export's rows without a file that come in (their index in ``export.rows``), and those that
# don't: an unknown date shape, no date at all, no time, a type Strava has not.
COMING = (2, 12, 13, *range(22, 32))
NOT_COMING = (14, 20, 32, 33)
RPE_AT_THRESHOLD = 7.0


def _unpacked(root: Path) -> tuple[StravaExport, Path]:
    export = build_strava_export(root / "export_Zorbald_Quixley.zip")
    folder = root / "unpacked" / STAMP
    folder.parent.mkdir()
    unpack(export.path, folder)
    return export, folder


@pytest.fixture
def unpacked(tmp_path: Path) -> tuple[StravaExport, Path]:
    return _unpacked(tmp_path)


def real_run(folder: Path, *args: str) -> dict[str, int]:
    printed = import_one_for_real("strava", folder, *args)
    found = {}
    counts, _, audit = printed.partition("\n\n")  # the counts, then the merge's audit (part 4a)
    assert audit.startswith(merge_entered.AUDIT_TITLE)
    for line in counts.splitlines()[1:]:
        key, _, value = line.strip().partition(": ")
        found[key] = int(value)
    return found


def rewrite_csv(folder: Path, change: Any) -> None:
    path = folder / "activities.csv"
    rows = list(csv.reader(io.StringIO(path.read_text(), newline="")))
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(change(rows))
    path.write_text(out.getvalue())


def by_hand(athlete: Athlete) -> dict[str, Activity]:
    """The athlete's workouts without a file, by their Strava id."""
    found = {}
    for record in SourceRecord.objects.of(athlete).filter(activity__isnull=False).select_related("activity"):
        assert record.activity is not None
        found[record.source_id] = record.activity
    return found


def job_count() -> int:
    with connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM procrastinate_jobs")
        row = cursor.fetchone()
    return int(row[0]) if row else -1


def rpe_points(seconds: float, rating: float) -> float:
    return seconds / 60 * rating * 100 / (60 * RPE_AT_THRESHOLD)


def hand_workout(**changes: Any) -> EnteredWorkout:
    values: dict[str, Any] = {
        "start": T0, "family": "run", "sport": "Run", "indoor": False, "elapsed_s": 3600.0,
        "moving_s": 3500.0, "distance_m": 10000.0, "climb_m": 80.0, "rating": None}
    values.update(changes)
    return EnteredWorkout(**values)


def make(athlete: Athlete, *workouts: EnteredWorkout, names: tuple[str, ...] = ()) -> list[Activity]:
    """Workouts without a file, stored through the real path (as the importer and the made-up athlete do)."""
    made = []
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        connection_, _ = SourceConnection.objects.of(athlete).get_or_create(
            athlete=athlete, kind=ConnectionKind.MADE_UP.value)
        start = SourceRecord.objects.of(athlete).count()
        for number, workout in enumerate(workouts, start=start + 1):
            name = names[number - start - 1] if number - start - 1 < len(names) else ""
            made.append(entered.create(connection_, f"hand-{number}", name, workout))
    return made


# ------------------------------------------------------------------ identity, through the importer


@pytest.mark.django_db
def test_one_workout_per_row_without_a_file_and_the_numbers_it_takes(unpacked: tuple[StravaExport, Path],
                                                                    athlete: Athlete) -> None:
    export, folder = unpacked
    counts = real_run(folder)
    assert (counts["entered_new"], counts["entered_unchanged"], counts["entered_renamed"]) == (13, 0, 0)
    found = by_hand(athlete)
    assert sorted(found) == sorted(export.ids[i] for i in COMING)
    assert not any(export.ids[i] in found for i in NOT_COMING)
    both = SourceRecord.objects.of(athlete).filter(activity__isnull=False, raw_file__isnull=False)
    assert both.count() == 0
    assert Activity.objects.of(athlete).filter(has_file=False).count() == 13
    for activity in found.values():
        assert (activity.has_file, activity.streams_path, activity.sample_count, activity.has_gps) == (
            False, "", 0, False)
        assert activity.utc_offset_min is None  # no offset recorded: the home zone decides the day
        assert ActivityLoad.objects.of(athlete).filter(activity=activity).exists()
        assert BestEffort.objects.of(athlete).filter(activity=activity).exists()

    def numbers(index: int) -> tuple[object, ...]:
        a = found[export.ids[index]]
        return (a.family, a.indoor, a.elapsed_s, a.timer_s, a.distance_m, a.ascent_m)

    assert numbers(22) == ("run", False, 3000.0, 2950.0, 8000.0, 45.0)
    # The swim's first Distance is metres with a comma: never read. The second copy (metres) is.
    assert numbers(24) == ("swim", False, 2400.0, 2100.0, 1500.0, None)
    assert numbers(27) == ("strength", False, 3600.0, 3600.0, None, None)  # no distance at all
    assert numbers(28) == ("other", False, 1800.0, None, 0.0, None)  # no moving time
    assert numbers(29) == ("walk_hike", False, 7200.0, 6800.0, 9000.0, 650.0)  # elapsed from column 6
    assert numbers(30) == ("run", True, 2700.0, 2700.0, 10000.0, None)  # a virtual run: indoors
    assert numbers(31) == ("run", False, 1900.0, 1800.0, None, None)  # a comma and a word: left empty
    start = found[export.ids[22]].start_time
    on_its_day = start == datetime(2031, 7, 16, 7, 0, tzinfo=UTC)  # Activity Date, UTC
    assert on_its_day
    # The source's rating: kept for a workout without a file only; one over 10 is no rating.
    ratings = dict(SourceRecord.objects.of(athlete).filter(activity__isnull=False)
                   .values_list("source_id", "perceived_exertion"))
    assert ratings[export.ids[2]] == 7.0
    assert ratings[export.ids[22]] == 6.0
    assert ratings[export.ids[23]] is None
    assert ratings[export.ids[31]] is None
    assert SourceRecord.objects.of(athlete).filter(raw_file__isnull=False,
                                                   perceived_exertion__isnull=False).count() == 0
    # The source's name, never his own edit.
    names = dict(SourceRecord.objects.of(athlete).filter(activity__isnull=False).values_list("source_id",
                                                                                            "name"))
    named = names[export.ids[22]] == f"{PERSONA.first_name} by hand"
    assert named
    assert not ActivityEdit.objects.of(athlete).exists()


@pytest.mark.django_db
def test_a_second_import_adds_nothing_and_writes_nothing(unpacked: tuple[StravaExport, Path],
                                                         athlete: Athlete) -> None:
    _, folder = unpacked
    real_run(folder)
    run_jobs()
    before = (Activity.objects.count(), SourceRecord.objects.count(), ActivityLoad.objects.count(),
              BestEffort.objects.count(), MetricSnapshot.objects.count(), job_count())
    with CaptureQueriesContext(connection) as queries:
        counts = real_run(folder)
    assert (counts["entered_new"], counts["entered_unchanged"], counts["files_new"]) == (0, 13, 0)
    writes = [q["sql"] for q in queries.captured_queries
              if q["sql"].lstrip().split(None, 1)[0].upper() in ("INSERT", "UPDATE", "DELETE")]
    assert writes == []
    after = (Activity.objects.count(), SourceRecord.objects.count(), ActivityLoad.objects.count(),
             BestEffort.objects.count(), MetricSnapshot.objects.count(), job_count())
    assert after == before


@pytest.mark.django_db
def test_a_renamed_row_changes_its_name_only(unpacked: tuple[StravaExport, Path], athlete: Athlete) -> None:
    export, folder = unpacked
    real_run(folder)
    activity = by_hand(athlete)[export.ids[22]]
    before = (activity.elapsed_s, activity.timer_s, activity.distance_m, activity.updated_at)
    rewrite_csv(folder, lambda rows: [*rows[:23], [*rows[23][:2], "Later name", *rows[23][3:]], *rows[24:]])
    counts = real_run(folder)
    assert (counts["entered_renamed"], counts["entered_new"]) == (1, 0)
    renamed = SourceRecord.objects.of(athlete).get(source_id=export.ids[22]).name == "Later name"
    assert renamed
    again = Activity.objects.of(athlete).get(pk=activity.pk)
    assert (again.elapsed_s, again.timer_s, again.distance_m, again.updated_at) == before


@pytest.mark.django_db
def test_an_id_never_joins_a_file_and_a_workout_without_one(unpacked: tuple[StravaExport, Path],
                                                           athlete: Athlete) -> None:
    export, folder = unpacked
    real_run(folder)
    held = by_hand(athlete)[export.ids[2]]
    filed = SourceRecord.objects.of(athlete).get(source_id=export.ids[0])
    assert filed.raw_file_id is not None
    hike = export.filenames[4]
    # A later export: the row entered by hand now names a file, and the first row (with a file) names none.
    rewrite_csv(folder, lambda rows: [
        rows[0], [*rows[1][:12], "", *rows[1][13:]], rows[2], [*rows[3][:12], hike, *rows[3][13:]],
        *rows[4:5], *rows[6:]])
    counts = real_run(folder)
    assert counts["files_held_by_a_workout_without_a_file"] == 1
    assert counts["entered_held_by_a_file"] == 1
    record = SourceRecord.objects.of(athlete).get(source_id=export.ids[2])
    assert (record.activity_id, record.raw_file_id) == (held.pk, None)
    assert SourceRecord.objects.of(athlete).get(source_id=export.ids[0]).activity_id is None
    assert Activity.objects.of(athlete).filter(has_file=False).count() == 13


@pytest.mark.django_db
def test_a_deleted_workout_comes_back_with_the_next_import(unpacked: tuple[StravaExport, Path],
                                                          athlete: Athlete) -> None:
    export, folder = unpacked
    real_run(folder)
    Activity.objects.of(athlete).filter(pk=by_hand(athlete)[export.ids[23]].pk).delete()
    assert SourceRecord.objects.of(athlete).get(source_id=export.ids[23]).activity_id is None
    counts = real_run(folder)
    assert (counts["entered_new"], counts["entered_unchanged"]) == (1, 12)
    assert export.ids[23] in by_hand(athlete)


@pytest.mark.django_db
def test_an_entry_that_gets_a_file_keeps_its_name_only(unpacked: tuple[StravaExport, Path],
                                                       athlete: Athlete) -> None:
    # The gym session entered by hand (rated) is deleted; a later export gives its row a file (the hike's,
    # whose own row is gone): the entry takes the file and drops the rating it kept (an entry with a file
    # keeps its name only, and the database refuses the two together).
    export, folder = unpacked
    real_run(folder)
    Activity.objects.of(athlete).filter(pk=by_hand(athlete)[export.ids[2]].pk).delete()
    hike = export.filenames[4]
    rewrite_csv(folder, lambda rows: [*rows[:3], [*rows[3][:12], hike, *rows[3][13:]], rows[4], *rows[6:]])
    counts = real_run(folder)
    assert counts["files_held_by_a_workout_without_a_file"] == 0
    record = SourceRecord.objects.of(athlete).get(source_id=export.ids[2])
    assert (record.activity_id, record.perceived_exertion) == (None, None)
    assert record.raw_file_id is not None


@pytest.mark.parametrize(("text", "code"), [
    ("Jul 15, 1990, 6:00:00 AM", strava_csv.DateCode.ENGLISH),
    ("Jul 15, 9998, 6:00:00 AM", strava_csv.DateCode.INVALID),
    ("0203-07-15 06:00:00", strava_csv.DateCode.INVALID),
])
def test_a_row_of_an_impossible_year_has_no_start(text: str, code: strava_csv.DateCode) -> None:
    found, moment = strava_csv.parse_date(text)
    assert found == code
    assert (moment is None) == (code is strava_csv.DateCode.INVALID)


def _cells(**changes: str) -> dict[str, str]:
    cells = {"activity_id": "1", "date": "Jul 16, 2031, 7:00:00 AM", "type": "Run", "elapsed_time_1": "3600",
             "elapsed_time_2": "3600.0", "moving_time": "3500.0", "distance_1": "10.00",
             "distance_2": "10000.0", "elevation_gain": "", "perceived_exertion": ""}
    cells.update(changes)
    return cells


def _facts(**changes: str) -> strava.EnteredFacts:
    moment = datetime(2031, 7, 16, 7, 0, tzinfo=UTC)
    return strava._entered_facts(_cells(**changes), "1", False, moment, "run")


def test_the_first_elapsed_time_is_read_only_when_the_second_is_missing() -> None:
    missing = _facts(elapsed_time_2="")
    assert missing.workout is not None
    assert (missing.elapsed_6, missing.workout.elapsed_s) == (strava_csv.NumberCode.READ, 3600.0)
    # The second copy there but not a number: left empty, and the first copy is not read in its place.
    unreadable = _facts(elapsed_time_2="1 h")
    assert unreadable.workout is not None
    assert (unreadable.elapsed_16, unreadable.elapsed_6, unreadable.workout.elapsed_s) == (
        strava_csv.NumberCode.UNREADABLE, None, None)
    assert unreadable.workout.moving_s == 3500.0  # it still comes in: its moving time reads


@pytest.mark.parametrize(("first", "second", "code", "metres"), [
    ("16.10", "", "missing", None),  # the first copy reads, the second is missing: no distance, never 16.1 km
    ("1,500", "1500.0", "read", 1500.0),  # metres with a comma in the first copy: only the second is read
    ("10.00", "16093.4", "read", 16093.4),  # miles in the first copy: the second (metres) is read
    ("16.10", "16,100.0", "unreadable_comma", None),
    ("16.10", "-5.0", "negative", None),
    ("16.10", "99999999999", "too_large", None),
])
def test_the_distance_is_column_18_and_never_column_7(first: str, second: str, code: str,
                                                      metres: float | None) -> None:
    found = _facts(distance_1=first, distance_2=second)
    assert found.workout is not None
    assert (found.distance.value, found.workout.distance_m) == (code, metres)


@pytest.mark.django_db
def test_the_day_is_the_home_zones(athlete: Athlete) -> None:
    from trailden_web.training import days as home_days

    # 23:30 UTC: the next day in Budapest (the default home zone), the same day in New York.
    late = datetime(2026, 3, 2, 23, 30, tzinfo=UTC)
    (activity,) = make(athlete, hand_workout(start=late))
    run_jobs()
    in_budapest = activities_read.page(athlete).items[0].day
    assert in_budapest == date(2026, 3, 3)
    home_days.set_home_zone(athlete, "America/New_York")
    assert activities_read.page(athlete).items[0].day == date(2026, 3, 2)
    totals = records_read.totals(athlete, "week", date(2026, 3, 2), date(2026, 3, 2))
    assert [t.count for t in totals.totals if t.scope == "all"] == [1]
    assert activity.utc_offset_min is None


@pytest.mark.django_db
def test_the_dry_run_counts_the_rows_without_a_file(unpacked: tuple[StravaExport, Path],
                                                    athlete: Athlete) -> None:
    _, folder = unpacked
    report = strava.dry_run_report(strava.analyse(folder), None, number=1).to_dict()
    lines = report["rows without a file (entered by hand): simple workouts"]
    assert (lines["rows without a file"], lines["would come in"]) == (17, 13)
    assert {key: value for key, value in lines.items() if key.startswith("would not come in")} == {
        "would not come in: id_not_valid": 0, "would not come in: id_repeated": 0,
        "would not come in: date_not_read": 2, "would not come in: type_not_mapped": 1,
        "would not come in: no_time": 1}
    dates = {key.rsplit(": ", 1)[1]: value for key, value in lines.items()
             if key.startswith("Activity Date: ")}
    assert dates == {"english": 13, "english_narrow_space": 1, "iso": 1, "missing": 1, "unknown_shape": 1,
                     "invalid": 0}
    types = {key.rsplit(": ", 1)[1]: value for key, value in lines.items()
             if key.startswith("Activity Type: ")}
    assert types == {"mapped": 16, "unknown": 1, "missing": 0}
    assert (lines["Distance (18, metres): read"], lines["Distance (18, metres): missing"],
            lines["Distance (18, metres): unreadable_comma"]) == (14, 2, 1)
    assert (lines["Elapsed Time (16): read"], lines["Elapsed Time (6, where 16 is missing): read"]) == (14, 1)
    assert (lines["Moving Time (17): read"], lines["Moving Time (17): missing"]) == (15, 2)
    assert (lines["Elevation Gain (21): read"], lines["Elevation Gain (21): unreadable"]) == (4, 1)
    assert (lines["Perceived Exertion: present"], lines["Perceived Exertion: invalid"]) == (6, 1)
    assert (lines["coming in with a rating (load from it)"],
            lines["coming in without one (load from the time alone)"]) == (6, 7)
    assert lines["coming in without a moving time: the elapsed time counts"] == 1
    distances = (lines["coming in with a distance from column 18"], lines["coming in without a distance"])
    assert distances == (11, 2)
    assert lines["coming in indoors (a virtual type)"] == 1
    families = {key.rsplit(": ", 1)[1]: value for key, value in lines.items()
                if key.startswith("coming in, family: ")}
    assert families == {"ride": 1, "run": 3, "swim": 2, "walk_hike": 2, "ski": 1, "row": 1, "other": 1,
                        "multisport": 0, "strength": 2}
    assert report["rows"]["rows the real import would store, without a file"] == 13
    # The dry run writes nothing for them either.
    assert Activity.objects.count() == 0


# ------------------------------------------------------------------ the "a row is missing" rules


@pytest.mark.django_db
def test_no_missing_row_rule_fires_for_a_workout_without_a_file(athlete: Athlete) -> None:
    (activity,) = make(athlete, hand_workout())
    run_jobs()
    now = clock.now()
    answer = freshness_read.freshness(athlete, now=now)
    assert (answer.pending, answer.outdated, answer.stalled) == (False, False, False)
    assert records_read.freshness(athlete).up_to_date
    route = display_read.route(athlete, activity.pk)
    assert route is not None
    assert (route.state, route.route, route.outdated) == (display_read.NO_ROUTE, None, False)
    chart = display_read.chart(athlete, activity.pk)
    assert chart is not None
    assert (chart.chart, chart.problem) == (None, "")
    heatmap = display_read.heatmap(athlete, (-90.0, -180.0, 90.0, 180.0))
    assert (heatmap.lines, heatmap.pending, heatmap.outdated, heatmap.missing) == ((), False, False, False)
    by_days = display_read.heatmap(athlete, (-90.0, -180.0, 90.0, 180.0), first=T0.date() - days(1),
                                   last=T0.date() + days(1))
    assert (by_days.pending, by_days.missing) == (False, False)
    for rule in (recompute.missing_rows(), recompute.outdated_rows(), recompute.stale_activity(),
                 routes.stale_route()):
        assert not Activity.objects.of(athlete).filter(rule).exists()
    assert recompute.stale_raw_files(athlete.pk, everything=False) == []
    assert recompute.stale_entered(athlete.pk, everything=False) == []
    assert not Activity.objects.of(athlete).filter(with_file()).exists()
    detail = activities_read.detail(athlete, activity.pk)
    assert detail is not None
    assert (detail.workout.pending, detail.outdated, detail.workout.has_file) == (False, False, False)


@pytest.mark.django_db
def test_with_a_recompute_running_still_nothing_is_pending_for_it(athlete: Athlete) -> None:
    from trailden_web.training import jobs

    (activity,) = make(athlete, hand_workout())
    run_jobs()
    jobs.recompute_stale.defer(athlete_id=athlete.pk, everything=False)
    route = display_read.route(athlete, activity.pk)
    assert route is not None
    assert route.state == display_read.NO_ROUTE
    answer = freshness_read.freshness(athlete, now=clock.now())
    assert (answer.pending, answer.outdated) == (False, False)


@pytest.mark.django_db
def test_a_missing_route_of_a_workout_from_a_file_is_still_missing(athlete: Athlete) -> None:
    make(athlete, hand_workout())
    store_and_process(athlete, run(T0 + days(1)))
    filed = Activity.objects.of(athlete).get(has_file=True)
    filed.route.delete()
    answer = freshness_read.freshness(athlete, now=clock.now())
    assert answer.outdated  # nothing waits to make it: the next update does
    assert list(Activity.objects.of(athlete).filter(routes.stale_route()).values_list("id", flat=True)) == [
        filed.pk]


# ------------------------------------------------------------------ load and the edit form


@pytest.mark.django_db
def test_the_load_is_the_rating_else_the_time_alone(athlete: Athlete) -> None:
    rated, unrated, no_moving = make(athlete, hand_workout(rating=6.0),
                                     hand_workout(family="strength", sport="Yoga", distance_m=None,
                                                  climb_m=None, start=T0 + days(1)),
                                     hand_workout(family="other", moving_s=None, elapsed_s=1800.0,
                                                  rating=8.5, start=T0 + days(2)))
    loads = {load.activity_id: load for load in ActivityLoad.objects.of(athlete)}
    assert loads[rated.pk].picked_method == Method.RPE.value
    assert loads[rated.pk].picked_points == pytest.approx(rpe_points(3500, 6.0))
    assert loads[unrated.pk].picked_method == Method.FALLBACK.value
    assert loads[unrated.pk].picked_points == pytest.approx(3500 / 3600
                                                            * DEFAULT_FALLBACK_POINTS_PER_HOUR["strength"])
    # No moving time: the elapsed time counts.
    assert loads[no_moving.pk].picked_points == pytest.approx(rpe_points(1800, 8.5))
    for load in loads.values():
        assert load.thresholds_valid_from is None
        assert load.engine_version == ENGINE_VERSION
        methods = {m["method"]: m for m in load.data["methods"]}
        assert methods["fallback"]["possible"]
        for name, method in methods.items():
            if name not in ("rpe", "fallback"):
                assert method["reasons"] == ["no_recording"]


@pytest.mark.django_db
def test_his_own_rating_overrides_the_sources_and_the_sport_follows_his_edit(athlete: Athlete) -> None:
    (activity,) = make(athlete, hand_workout(rating=6.0))
    run_jobs()

    def picked() -> tuple[str, float, str]:
        load = ActivityLoad.objects.of(athlete).get(activity=activity)
        return load.picked_method, load.picked_points, load.family

    assert picked() == ("rpe", pytest.approx(rpe_points(3500, 6.0)), "run")
    assert processing.edit_workout(athlete.pk, activity.pk, name="", sport_override="", rpe=9.0)
    assert picked() == ("rpe", pytest.approx(rpe_points(3500, 9.0)), "run")
    assert fitness_marked(athlete)
    # His rating cleared: Strava's counts again.
    processing.edit_workout(athlete.pk, activity.pk, name="", sport_override="", rpe=None)
    assert picked() == ("rpe", pytest.approx(rpe_points(3500, 6.0)), "run")
    # Another sport: the load and the stage-A row follow.
    processing.edit_workout(athlete.pk, activity.pk, name="", sport_override="ride", rpe=None)
    assert picked()[2] == "ride"
    assert BestEffort.objects.of(athlete).get(activity=activity).family == "ride"
    detail = activities_read.detail(athlete, activity.pk)
    assert detail is not None
    assert (detail.workout.sport, detail.workout.pending, detail.outdated) == ("ride", False, False)
    # A new name alone: written, nothing worked out again.
    load_before = ActivityLoad.objects.of(athlete).get(activity=activity).computed_at
    done = processing.save_edit(Activity.objects.of(athlete).get(pk=activity.pk), name="Mine",
                                sport_override="ride", rpe=None)
    assert done == processing.EDIT_NAME
    assert ActivityLoad.objects.of(athlete).get(activity=activity).computed_at == load_before
    shown = activities_read.page(athlete).items[0].name == "Mine"
    assert shown


def fitness_marked(athlete: Athlete) -> bool:
    from trailden_web.training.models import FitnessRecomputeMark

    return FitnessRecomputeMark.objects.of(athlete).exists()


@pytest.mark.django_db
def test_the_fitness_rows_count_them(athlete: Athlete) -> None:
    make(athlete, hand_workout(rating=6.0), hand_workout(family="swim", sport="Swim", start=T0 + days(3)))
    store_and_process(athlete, run(T0 + days(1)))
    run_jobs()
    stored = [fitness.metric_row(r) for r in MetricSnapshot.objects.of(athlete).order_by("date", "scope",
                                                                                          "key")]
    assert stored == scratch(athlete)
    assert {row.scope for row in stored} >= {"all", "sport:run", "sport:swim"}
    assert stored[-1].date == T0.date() + days(3)


# ------------------------------------------------------------------ the pages, the totals, the streaks


@pytest.mark.django_db
def test_the_list_the_calendar_and_the_detail_show_them(athlete: Athlete) -> None:
    (activity,) = make(athlete, hand_workout(rating=6.0, moving_s=None, elapsed_s=3000.0),
                       names=("Hand run",))
    store_and_process(athlete, run(T0 + days(1)))
    page = activities_read.page(athlete)
    by_id = {w.id: w for w in page.items}
    mine = by_id[activity.pk]
    assert (mine.has_file, mine.pending, mine.sport, mine.indoor) == (False, False, "run", False)
    assert (mine.distance_m, mine.moving_s, mine.climb_m) == (10000.0, 3000, 80.0)
    assert mine.avg_speed_mps == pytest.approx(10000.0 / 3000)
    assert mine.load_points == pytest.approx(rpe_points(3000, 6.0))
    assert mine.day == date(2026, 3, 2)  # the home zone (Budapest): 08:00 there
    shown = mine.name == "Hand run"
    assert shown
    assert all(w.has_file for w in page.items if w.id != activity.pk)
    grid = calendar_read.month_grid(athlete, (2026, 3), now=datetime(2026, 3, 20, tzinfo=UTC))
    week = next(w for w in grid.weeks if w.start == date(2026, 3, 2))
    assert (week.totals.workouts, week.totals.pending) == (2, 0)
    assert week.totals.moving_s == 3000 + sum(w.moving_s or 0 for w in page.items if w.has_file)
    detail = activities_read.detail(athlete, activity.pk)
    assert detail is not None
    recorded = detail.as_recorded
    assert (recorded.elapsed_s, recorded.timer_s, recorded.distance_m, recorded.ascent_m) == (
        3000.0, None, 10000.0, 80.0)
    assert (recorded.distance_source, recorded.perceived_exertion, recorded.avg_heart_rate) == (
        "entered", 6.0, None)
    assert (detail.load_method, detail.own_name, detail.rpe) == ("rpe", "", None)


@pytest.mark.django_db
def test_the_totals_and_the_streaks_count_them(athlete: Athlete) -> None:
    make(athlete, *(hand_workout(start=T0 + days(n), distance_m=5000.0, moving_s=1800.0) for n in range(4)))
    store_and_process(athlete, run(T0 + days(4)))
    filed = BestEffort.objects.of(athlete).get(activity__has_file=True)
    totals = records_read.totals(athlete, "week", T0.date(), T0.date())
    (week,) = [t for t in totals.totals if t.scope == "all"]
    assert week.count == 5
    assert week.distance_m == pytest.approx(4 * 5000.0 + (filed.distance_m or 0.0))
    assert week.moving_s == 4 * 1800 + filed.moving_s
    assert week.without_points == 0
    assert totals.freshness.up_to_date
    streaks = records_read.streaks(athlete, now=T0 + days(4) + timedelta(hours=12))
    assert streaks.streaks.days_current.length == 5


@pytest.mark.django_db
def test_no_record_comes_from_a_workout_without_a_file(athlete: Athlete) -> None:
    # Longer, further and higher than the run from a file: still no entry of its own.
    (long_one,) = make(athlete, hand_workout(elapsed_s=4 * 3600.0, moving_s=4 * 3600.0, distance_m=42195.0,
                                             climb_m=900.0))
    store_and_process(athlete, run(T0 + days(1)))
    run_jobs()
    assert Achievement.objects.of(athlete).exists()
    assert not Achievement.objects.of(athlete).filter(activity=long_one).exists()
    entries = records_read.activity_entries(athlete, long_one.pk)
    assert entries.records == ()
    from training_helpers import stored_records

    assert stored_records(athlete) == fresh_records(athlete)
    assert not records.mark_if_outdated(athlete.pk)  # nothing for the records to do: no mark, no job


@pytest.mark.django_db
def test_only_workouts_without_a_file_mark_no_records(athlete: Athlete) -> None:
    make(athlete, hand_workout())
    assert not records.mark_if_outdated(athlete.pk)
    from trailden_web.training.models import RecordsRecomputeMark

    assert not RecordsRecomputeMark.objects.of(athlete).exists()


# ------------------------------------------------------------------ the recompute paths


@pytest.mark.django_db
def test_a_threshold_recompute_keeps_their_load(athlete: Athlete) -> None:
    rated, unrated = make(athlete, hand_workout(rating=6.0), hand_workout(start=T0 + days(1)))
    before = dict(ActivityLoad.objects.of(athlete).values_list("activity_id", "picked_points"))
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        done = recompute.recompute_load_since(athlete.pk, T0 - days(1))
    assert (done.done, done.unreadable) == (2, 0)
    assert dict(ActivityLoad.objects.of(athlete).values_list("activity_id", "picked_points")) == before
    assert {rated.pk, unrated.pk} == set(before)


@pytest.mark.django_db
def test_a_version_recompute_and_a_later_entry_keep_his_own_sport_and_rating(athlete: Athlete) -> None:
    """Final check, reviewer 4's M11 and M12: nothing held these two places to his edit."""
    (activity,) = make(athlete, hand_workout(rating=6.0))
    processing.edit_workout(athlete.pk, activity.pk, name="", sport_override="ride", rpe=9.0)
    run_jobs()

    def picked() -> tuple[float, str]:
        load = ActivityLoad.objects.of(athlete).get(activity=activity)
        return load.picked_points, load.family

    his = (pytest.approx(rpe_points(3500, 9.0)), "ride")
    assert picked() == his
    ActivityLoad.objects.of(athlete).update(picked_points=1.0, engine_version="0.0.0+made-up-older")
    assert recompute.recompute_stale(athlete.pk).activities == 1
    assert picked() == his
    ActivityLoad.objects.of(athlete).update(picked_points=1.0)
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        entered.show(Activity.objects.of(athlete).get(), hand_workout(rating=6.0, sport="walk"))
    assert picked() == his


@pytest.mark.django_db
def test_a_version_recompute_brings_them_up_and_then_finds_nothing(athlete: Athlete) -> None:
    made = make(athlete, hand_workout(rating=6.0), hand_workout(start=T0 + days(1)))
    run_jobs()
    before = dict(ActivityLoad.objects.of(athlete).values_list("activity_id", "picked_points"))
    older = "0.0.0+made-up-older"
    Activity.objects.of(athlete).filter(pk=made[0].pk).update(engine_version=older)
    ActivityLoad.objects.of(athlete).filter(activity=made[1]).update(engine_version=older)
    assert sorted(recompute.stale_entered(athlete.pk, everything=False)) == sorted(a.pk for a in made)
    detail = activities_read.detail(athlete, made[0].pk)
    assert detail is not None
    assert detail.outdated
    counts = recompute.recompute_stale(athlete.pk)
    assert (counts.activities, counts.failed) == (2, 0)
    assert set(Activity.objects.of(athlete).values_list("engine_version", flat=True)) == {ENGINE_VERSION}
    assert set(ActivityLoad.objects.of(athlete).values_list("engine_version", flat=True)) == {ENGINE_VERSION}
    assert dict(ActivityLoad.objects.of(athlete).values_list("activity_id", "picked_points")) == before
    assert recompute.recompute_stale(athlete.pk).activities == 0
    assert recompute.recompute_stale(athlete.pk, everything=True).activities == 2
    assert recompute.athletes_with_data() == [athlete.pk]  # no raw file, still looked at


# ------------------------------------------------------------------ a TCX stored as failed before part 2

SPACED_TCX = b"          " + to_tcx(Scenario((Leg(600, 3.0, 150),), "running", start=T0, origin=(46.2, 14.1)))


def failed_tcx(athlete: Athlete, engine_version: str) -> RawFile:
    """A TCX with white space before its declaration, stored and marked failed as the reader before part 2
    left it (``xml_malformed``), by ``engine_version``."""
    _, (outcome,) = store_all(athlete, SPACED_TCX)
    RawFile.objects.of(athlete).filter(pk=outcome.raw_file_id).update(
        status=RawFileStatus.FAILED.value, error_code="xml_malformed", engine_version=engine_version)
    with connection.cursor() as cursor:  # its processing job, as if it had run then
        cursor.execute("DELETE FROM procrastinate_jobs WHERE status = 'todo'")
    return RawFile.objects.of(athlete).get(pk=outcome.raw_file_id)


@pytest.mark.django_db
def test_a_tcx_failed_under_an_older_engine_is_read_by_the_version_recompute(athlete: Athlete) -> None:
    raw = failed_tcx(athlete, "0.0.0+made-up-older")
    assert recompute.stale_raw_files(athlete.pk, everything=False) == [raw.pk]
    counts = recompute.recompute_stale(athlete.pk)
    assert (counts.retried, counts.failed) == (1, 0)
    again = RawFile.objects.of(athlete).get(pk=raw.pk)
    assert (again.status, again.error_code, again.engine_version) == ("processed", "", ENGINE_VERSION)
    assert Activity.objects.of(athlete).filter(sources__raw_file=raw).exists()
    assert recompute.recompute_stale(athlete.pk).retried == 0


@pytest.mark.django_db
def test_a_tcx_failed_under_this_engine_is_read_by_recompute_all(athlete: Athlete) -> None:
    raw = failed_tcx(athlete, ENGINE_VERSION)
    # Under this version a failure is final for the plain recompute (it would fail the same way)...
    assert recompute.stale_raw_files(athlete.pk, everything=False) == []
    assert recompute.recompute_stale(athlete.pk).retried == 0
    # ... and "recompute --all" reads it again.
    out = io.StringIO()
    call_command("recompute", "--all", "--athlete-id", str(athlete.pk), stdout=out)
    assert "retried=1" in out.getvalue()
    assert RawFile.objects.of(athlete).get(pk=raw.pk).status == "processed"


# ------------------------------------------------------------------ the API


@pytest.mark.django_db
def test_the_api_answers_for_a_workout_without_a_file(api: ApiClient, owner: Athlete) -> None:
    (activity,) = make(owner, hand_workout(rating=6.0, moving_s=None, elapsed_s=3000.0))
    run_jobs()
    page = json.loads(api.get(f"workouts/{activity.pk}").content)
    assert page["workout"]["has_file"] is False
    assert (page["workout"]["pending"], page["workout"]["moving_s"]) == (False, 3000)
    assert page["as_recorded"]["timer_s"] is None
    assert (page["as_recorded"]["elapsed_s"], page["as_recorded"]["perceived_exertion"]) == (3000.0, 6.0)
    assert (page["avg_heart_rate"], page["avg_power"], page["records"]) == (None, None, [])
    assert (page["load_method"], page["outdated"]) == ("rpe", False)
    route = api.get(f"workouts/{activity.pk}/route")
    assert route.status_code == 200
    assert json.loads(route.content) == {"state": "none", "outdated": False, "indoor": None, "box": None,
                                         "segments": []}
    chart = api.get(f"workouts/{activity.pk}/chart")
    assert chart.status_code == 200
    assert json.loads(chart.content) == {"chart": None, "problem": None}
    listed = json.loads(api.get("workouts").content)["items"]
    assert [w["has_file"] for w in listed] == [False]
    edited = api.put(f"workouts/{activity.pk}/edit", {"name": "Mine", "sport_override": "ride", "rpe": 8.0})
    assert edited.status_code == 200
    answer = json.loads(edited.content)
    assert (answer["workout"]["sport"], answer["edit"]["rpe"], answer["workout"]["load_points"]) == (
        "ride", 8.0, pytest.approx(rpe_points(3000, 8.0)))


# ------------------------------------------------------------------ the database's rules


@pytest.mark.django_db
def test_the_database_keeps_a_workout_without_a_file_simple(athlete: Athlete) -> None:
    from django.db import IntegrityError

    (activity,) = make(athlete, hand_workout())

    def write_and_check(change: Any) -> None:
        with transaction.atomic():
            change()
            with connection.cursor() as cursor:  # the keys are checked at the commit: now
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    def refused(change: Any) -> None:
        with pytest.raises(IntegrityError):
            write_and_check(change)

    rows = Activity.objects.of(athlete).filter(pk=activity.pk)
    refused(lambda: rows.update(streams_path="made/up/x.npz"))  # no streams without a file
    refused(lambda: rows.update(sample_count=10))
    refused(lambda: rows.update(elapsed_s=None, timer_s=None))  # a time, at least
    refused(lambda: rows.update(has_file=True))  # a file has its streams and both times
    record = SourceRecord.objects.of(athlete).get(activity=activity)
    _, (outcome,) = store_all(athlete, run(T0 + days(1)))
    refused(lambda: SourceRecord.objects.filter(pk=record.pk).update(raw_file_id=outcome.raw_file_id))
    refused(lambda: SourceRecord.objects.filter(pk=record.pk).update(perceived_exertion=11.0))
    # A second entry of the same list may share the workout since part 4b (the same workout entered twice).
    twice = SourceRecord.objects.create(athlete=athlete, connection=record.connection, source_id="another",
                                        activity=activity, tier="same_source_twice")
    twice.delete()
    other = Athlete.objects.create(email="three@example.invalid")
    their_connection = SourceConnection.objects.of(other).create(athlete=other,
                                                                 kind=ConnectionKind.MADE_UP.value)
    SourceRecord.objects.filter(pk=record.pk).update(activity=None)  # the workout free of its own entry
    refused(lambda: SourceRecord.objects.create(athlete=other, connection=their_connection, source_id="x",
                                                activity=activity))  # another athlete's workout


def test_a_workout_without_a_file_is_refused_without_a_time() -> None:
    with pytest.raises(ValueError, match="a workout has a time"):
        hand_workout(elapsed_s=None, moving_s=0.0)
    with pytest.raises(ValueError, match="not negative"):
        hand_workout(distance_m=-1.0)
    with pytest.raises(ValueError, match="a rating"):
        hand_workout(rating=10.5)
    with pytest.raises(ValueError, match="family"):
        hand_workout(family="football")
