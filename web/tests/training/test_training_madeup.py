"""The made-up athlete: the command, through the real store path and a real worker, on the test database."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from pytest_django.fixtures import Settings
from training_helpers import fresh_records, scratch, stored_records

from trailden_web.core.models import Athlete
from trailden_web.training import days, display_read, fitness, fitness_read, madeup, recompute, records_read
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityCurves,
    ActivityLoad,
    ActivityRoute,
    BestEffort,
    FitnessRecomputeMark,
    ImportBatch,
    MetricSnapshot,
    RawFile,
    RecordsRecomputeMark,
    ThresholdEntry,
)

EMAIL = "made-up-athlete@example.invalid"
DAYS = 21  # three weeks: a year is only the command's default


@pytest.fixture
def allowed(settings: Settings) -> Iterator[None]:
    settings.TRAILDEN_MADE_UP_DATA_ALLOWED = True
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_periodic_defers")
            cursor.execute("DELETE FROM procrastinate_jobs")


def make(*args: str) -> str:
    out = io.StringIO()
    call_command("made_up_athlete", *args, stdout=out)
    return out.getvalue()


def everything(data_dir: Path) -> tuple[object, ...]:
    """What the command could change: the rows and the files."""
    tables = (Athlete, RawFile, Activity, ActivityLoad, ActivityCurves, ImportBatch, ThresholdEntry,
              MetricSnapshot, BestEffort, Achievement, ActivityRoute)
    return (tuple(model.objects.count() for model in tables),
            sorted(str(p) for p in data_dir.rglob("*") if p.is_file()))


def test_the_plan_of_three_weeks_counted_by_hand() -> None:
    """Monday rest; Tuesday and Thursday runs; Wednesday and Saturday rides; a swim on Friday in weeks 0
    and 2; a hike on the Sunday of week 0, long runs on the others."""
    plan = madeup.plan(days=DAYS)
    assert Counter(w.family for w in plan) == {"run": 8, "ride": 6, "swim": 2, "walk_hike": 1}
    assert Counter(w.fmt for w in plan) == {"fit": 14, "gpx": 2, "tcx": 1}  # GPX: hills (week 1), the hike
    assert [madeup.block_of(day, DAYS) for day in (5, 7, 9, 12, 13, 16, 17)] == [
        "normal", "easy", "easy", "normal", "hard", "hard", "normal"]
    assert madeup.ftp_change_day(DAYS) == 17
    assert madeup.plan(days=DAYS) == plan  # the same seed: the same plan
    assert [w.file_bytes() for w in plan[:3]] == [w.file_bytes() for w in madeup.plan(days=DAYS)[:3]]
    assert madeup.plan(seed=2, days=DAYS) != plan
    assert madeup.DEFAULT_START.weekday() == 0
    assert madeup.DEFAULT_DAYS == 365


def test_the_trip_of_three_weeks_counted_by_hand() -> None:
    """The trip: nine days from day 3 (the first at 10 % of 21), in New York. The watch's files there carry
    UTC-5: the Thursday run, the Friday swim, the Saturday ride, the next Tuesday's run. At home a watch's
    file carries Budapest's +1 (December); GPX, TCX and the three indoor rides carry none."""
    assert madeup.trip_days(DAYS) == range(3, 12)
    plan = madeup.plan(days=DAYS)
    offsets = {w.day: w.scenario.utc_offset_s for w in plan}
    assert [day for day, offset in offsets.items() if offset == -5 * 3600] == [3, 4, 5, 8]
    assert Counter(offsets.values()) == {3600: 7, None: 6, -5 * 3600: 4}
    # The runs on the trip are at 23:15 in New York: 04:15 UTC the next day.
    runs = {w.day: w.scenario.start for w in plan if w.family == "run" and w.day in madeup.trip_days(DAYS)}
    assert runs == {3: datetime(2025, 12, 5, 4, 15, tzinfo=UTC), 8: datetime(2025, 12, 10, 4, 15, tzinfo=UTC),
                    10: datetime(2025, 12, 12, 4, 15, tzinfo=UTC)}  # day 10: the hills, a GPX file
    assert madeup.trip_days(365) == range(37, 46)
    assert madeup.trip_days(5) == range(1, 5)  # a short span still has one, cut at its end


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("allowed")
def test_the_command_makes_the_athlete_and_a_second_run_changes_nothing(data_dir: Path) -> None:
    out = make("--days", str(DAYS))
    athlete = Athlete.objects.get(email=EMAIL)
    assert out == (f"made-up athlete {athlete.pk}: received=17 new=17 duplicate=0 processed=17 failed=0 "
                   "waiting=0\n")
    families = Counter(Activity.objects.of(athlete).values_list("family", flat=True))
    assert families == {"run": 8, "ride": 6, "swim": 2, "walk_hike": 1}
    assert ActivityLoad.objects.of(athlete).count() == 17
    assert ActivityCurves.objects.of(athlete).count() == 17
    assert set(RawFile.objects.of(athlete).values_list("status", flat=True)) == {"processed"}
    assert RawFile.objects.of(athlete).filter(gzipped=True).count() >= 1
    # Typed-in thresholds (not suggestions): the first set, and the higher FTP after the hard block.
    entries = ThresholdEntry.objects.of(athlete)
    assert set(entries.values_list("basis", flat=True)) == {"manual"}
    later = datetime(2025, 12, 18, tzinfo=UTC)  # day 17
    assert entries.get(key="ride.ftp", valid_from=later).value == madeup.FTP_AFTER_HARD_BLOCK
    for load in ActivityLoad.objects.of(athlete).select_related("activity"):
        expected = later if load.activity.start_time >= later else datetime(2025, 12, 1, tzinfo=UTC)
        assert load.thresholds_valid_from == expected
        if load.family == "ride":
            assert load.picked_method == "power" or load.activity.avg_power is None
    assert ActivityLoad.objects.of(athlete).filter(family="run", picked_method="grade_adjusted_pace").exists()
    assert ActivityLoad.objects.of(athlete).filter(family="ride", picked_method="heart_rate").exists()
    # Which day: every workout on the day it was planned for (the trip's runs too, at 04:15 UTC the next day),
    # except the GPX run on the trip: its file recorded no offset, so the home zone puts it on the next day.
    activities = list(Activity.objects.of(athlete))
    assert Counter(a.utc_offset_min for a in activities) == {60: 7, None: 6, -300: 4}
    found = days.days_of(athlete, activities)
    by_start = {a.start_time: found[a.pk] for a in activities}
    planned = {w.scenario.start: madeup.DEFAULT_START + timedelta(days=w.day) for w in madeup.plan(days=DAYS)}
    planned[datetime(2025, 12, 12, 4, 15, tzinfo=UTC)] = date(2025, 12, 12)  # day 10 is the 11th
    assert by_start == planned
    assert by_start[datetime(2025, 12, 5, 4, 15, tzinfo=UTC)] == date(2025, 12, 4)  # it crosses midnight
    # The fitness rows (step 5b): there, a full run's, from the first workout's day to the last one's.
    stored = MetricSnapshot.objects.of(athlete).order_by("date", "scope", "key")
    rows = [fitness.metric_row(r) for r in stored]
    assert rows == scratch(athlete)
    assert (rows[0].date, rows[-1].date) == (min(found.values()), max(found.values()))
    assert {r.scope for r in rows} == {"all", "sport:run", "sport:ride", "sport:swim", "sport:walk_hike"}
    assert not FitnessRecomputeMark.objects.of(athlete).exists()
    # And what a page reads goes on to today.
    today = fitness_read.local_today(days.home_zone_of(athlete))
    assert fitness_read.series(athlete, madeup.DEFAULT_START, today).days[-1].date == today
    # The best efforts and the records (step 5c): there, a fresh records_of's; streaks and totals read.
    assert BestEffort.objects.of(athlete).count() == 17
    assert Achievement.objects.of(athlete).filter(retired_at__isnull=True).exists()
    assert stored_records(athlete) == fresh_records(athlete)
    assert not RecordsRecomputeMark.objects.of(athlete).exists()
    assert records_read.family_records(athlete, "run").efforts
    assert records_read.streaks(athlete).streaks.days_longest.length >= 2
    months = records_read.totals(athlete, "month", madeup.DEFAULT_START, max(found.values())).totals
    assert sum(t.count for t in months) == 17
    # The route lines (step 7): one row per workout, a line for each outdoor one (the runs, the outdoor rides,
    # the hike), none for the indoor rides and the pool swims (no positions); the heatmap draws the lines.
    # The made-up files' positions run due north from one made-up spot: two points a segment.
    lines = ActivityRoute.objects.of(athlete)
    assert lines.count() == 17
    assert lines.filter(detail__isnull=False).count() == 12
    assert sorted(lines.filter(detail__isnull=True).values_list("family", "indoor")) == [
        ("ride", True)] * 3 + [("swim", True)] * 2  # a pool is indoors
    assert recompute.stale_raw_files(athlete.pk, everything=False) == []
    heatmap = display_read.heatmap(athlete, (-90.0, -180.0, 90.0, 180.0))
    assert (len(heatmap.lines), heatmap.pending, heatmap.outdated) == (12, False, False)
    assert {len(segment) for line in heatmap.lines for segment in line.segments} == {2}
    first_run = lines.filter(family="run").order_by("activity__start_time").first()
    assert first_run is not None
    page = display_read.route(athlete, first_run.activity_id)
    assert page is not None
    assert page.state == display_read.ROUTE

    before = everything(data_dir)
    with pytest.raises(CommandError, match="exists already"):
        make("--days", str(DAYS))
    assert everything(data_dir) == before


@pytest.mark.django_db
@pytest.mark.usefixtures("allowed")
@pytest.mark.parametrize("email", ["someone@example.com", "x@example.invalid.example.com",
                                   "x@sub.example.invalid", "not an email"])
def test_an_email_outside_example_invalid_is_refused(email: str, data_dir: Path) -> None:
    with pytest.raises(CommandError, match=r"example\.invalid"):
        make("--email", email, "--days", "7")
    assert not Athlete.objects.exists()
    assert not any(data_dir.iterdir())


@pytest.mark.django_db
def test_without_the_development_settings_it_refuses(data_dir: Path) -> None:
    with pytest.raises(CommandError, match="development settings only"):
        make("--days", "7")
    assert not Athlete.objects.exists()
    assert not any(data_dir.iterdir())


@pytest.mark.django_db
def test_a_production_data_folder_is_refused(settings: Settings) -> None:
    settings.TRAILDEN_MADE_UP_DATA_ALLOWED = True
    settings.TRAILDEN_DATA_DIR = Path("/srv/training/data")
    with pytest.raises(CommandError, match="production"):
        make("--days", "7")
    assert not Athlete.objects.exists()


def test_the_production_settings_refuse_it_before_touching_anything(tmp_path: Path) -> None:
    """The real command line, with the production settings: refused before the database is even asked."""
    env = {"PATH": os.environ["PATH"], "DJANGO_SETTINGS_MODULE": "trailden_web.settings",
           "TRAILDEN_SECRET_KEY": "k" * 40, "TRAILDEN_DB_HOST": "/nonexistent/no-database-here",
           "TRAILDEN_DATA_DIR": str(tmp_path / "prod-data")}
    reply = subprocess.run([sys.executable, "-m", "trailden_web.manage", "made_up_athlete", "--days", "7"],
                           env=env, capture_output=True, text=True, check=False, timeout=120)
    assert reply.returncode != 0
    assert "refused: made-up data is for the development settings only" in reply.stderr
    assert not (tmp_path / "prod-data").exists()


def test_the_development_settings_allow_it_and_keep_files_in_an_ignored_folder_of_the_checkout() -> None:
    import trailden_web.settings_dev as dev

    repo = Path(dev.__file__).resolve().parents[3]
    assert dev.TRAILDEN_MADE_UP_DATA_ALLOWED is True
    if "TRAILDEN_DATA_DIR" not in os.environ:
        assert repo / "data" / "dev" == dev.TRAILDEN_DATA_DIR
    assert "/data/" in (repo / ".gitignore").read_text().splitlines()
    assert date(2025, 12, 1) == madeup.DEFAULT_START
