"""Which local day a workout belongs to: the stored offset, the home zone, and ``days.days_of``.

The workouts here start near midnight on purpose: a midday workout has the same day in every zone and proves
nothing. Every file goes through the real store path and job.
"""

from __future__ import annotations

import io
import re
import sys
import zoneinfo
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, available_timezones

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from training_helpers import T0, days, queued, ride, run, run_jobs, store_and_process

from trailden_web.core.models import Athlete
from trailden_web.training import thresholds
from trailden_web.training.days import day_of, days_of, home_zone_of, set_home_zone
from trailden_web.training.jobs import RECOMPUTE_FITNESS_TASK, RECOMPUTE_RECORDS_TASK
from trailden_web.training.models import Activity, ActivityCurves, ActivityLoad, AthleteProfile
from trailden_web.training.zones import (
    DEFAULT_HOME_ZONE,
    MAX_ZONE_NAME,
    NOT_A_PLACE,
    ZONE_NAME_SHAPE,
    ZoneRefused,
    checked_zone,
)

H = 3600
# 23:30 on the watch's clock at UTC-5 (New York in winter): 04:30 UTC the next day, 05:30 in Budapest.
NEW_YORK_EVENING = datetime(2026, 1, 16, 4, 30, tzinfo=UTC)
# 00:30 on the watch's clock at UTC+10 (Brisbane): 14:30 UTC the day before, 15:30 in Budapest.
BRISBANE_NIGHT = datetime(2026, 1, 15, 14, 30, tzinfo=UTC)
# 22:30 UTC around the start of summer time in Budapest (Sunday 29 March 2026): 23:30 the day before it, 00:30
# the next day after it. The same UTC clock, a different local day: only this time of night tells them apart.
BEFORE_SUMMER_TIME = datetime(2026, 3, 28, 22, 30, tzinfo=UTC)
AFTER_SUMMER_TIME = datetime(2026, 3, 29, 22, 30, tzinfo=UTC)


def by_start(athlete: Athlete) -> dict[datetime, Activity]:
    return {a.start_time: a for a in Activity.objects.of(athlete)}


def days_by_start(athlete: Athlete) -> dict[datetime, date]:
    activities = list(Activity.objects.of(athlete))
    found = days_of(athlete, activities)
    return {a.start_time: found[a.pk] for a in activities}


# ------------------------------------------------------------------ the offset, stored


@pytest.mark.django_db
def test_the_offset_the_watch_recorded_is_stored_and_none_otherwise(athlete: Athlete) -> None:
    store_and_process(athlete, run(NEW_YORK_EVENING, utc_offset_s=-5 * H),
                      run(BRISBANE_NIGHT, utc_offset_s=10 * H), run(T0), run(T0 + days(1), fmt="gpx"),
                      run(T0 + days(2), fmt="tcx"),
                      run(T0 + days(3), utc_offset_s=61 * 60))  # not a 15-minute step: no offset
    offsets = {a.start_time: a.utc_offset_min for a in Activity.objects.of(athlete)}
    assert offsets == {NEW_YORK_EVENING: -300, BRISBANE_NIGHT: 600, T0: None, T0 + days(1): None,
                       T0 + days(2): None, T0 + days(3): None}


@pytest.mark.django_db
def test_the_database_refuses_an_implausible_offset(athlete: Athlete) -> None:
    store_and_process(athlete, run(T0))
    rows = Activity.objects.of(athlete)
    for good in (-720, 840, 345, 0, None):
        rows.update(utc_offset_min=good)
    for bad in (-735, 855, 61, 7):
        with pytest.raises(IntegrityError), transaction.atomic():
            rows.update(utc_offset_min=bad)


# ------------------------------------------------------------------ the day, across midnight


@pytest.mark.django_db
def test_a_workout_recorded_abroad_counts_on_the_local_day_of_the_watch(athlete: Athlete) -> None:
    store_and_process(athlete, run(NEW_YORK_EVENING, utc_offset_s=-5 * H),
                      ride(BRISBANE_NIGHT, utc_offset_s=10 * H))
    assert days_by_start(athlete) == {
        NEW_YORK_EVENING: date(2026, 1, 15),  # the UTC date (and Budapest's) is the 16th
        BRISBANE_NIGHT: date(2026, 1, 16),  # the UTC date (and Budapest's) is the 15th
    }
    # The same instants without an offset: Budapest decides, and both land on the other day.
    assert NEW_YORK_EVENING.astimezone(ZoneInfo(DEFAULT_HOME_ZONE)).date() == date(2026, 1, 16)
    assert BRISBANE_NIGHT.astimezone(ZoneInfo(DEFAULT_HOME_ZONE)).date() == date(2026, 1, 15)


@pytest.mark.django_db
@pytest.mark.parametrize("fmt", ["fit", "gpx", "tcx"])
def test_without_an_offset_the_home_zone_follows_summer_time(athlete: Athlete, fmt: str) -> None:
    store_and_process(athlete, run(BEFORE_SUMMER_TIME, fmt=fmt), run(AFTER_SUMMER_TIME, fmt=fmt))
    assert {a.utc_offset_min for a in Activity.objects.of(athlete)} == {None}
    assert days_by_start(athlete) == {BEFORE_SUMMER_TIME: date(2026, 3, 28),  # 23:30 at UTC+1
                                      AFTER_SUMMER_TIME: date(2026, 3, 30)}  # 00:30 at UTC+2


def everything(athlete: Athlete) -> tuple[object, ...]:
    """Every stored value of the athlete's activities and derived rows."""
    return (list(Activity.objects.of(athlete).order_by("id").values()),
            list(ActivityLoad.objects.of(athlete).order_by("id").values()),
            list(ActivityCurves.objects.of(athlete).order_by("id").values()))


@pytest.mark.django_db
def test_a_new_home_zone_moves_the_day_of_files_without_an_offset_and_rewrites_nothing(
        athlete: Athlete) -> None:
    late = datetime(2026, 1, 15, 23, 30, tzinfo=UTC)  # 00:30 on the 16th in Budapest, 18:30 in New York
    store_and_process(athlete, run(late, fmt="gpx"), run(late + days(1)),
                      run(NEW_YORK_EVENING + days(2), utc_offset_s=-5 * H))
    before = everything(athlete)
    assert days_by_start(athlete) == {late: date(2026, 1, 16), late + days(1): date(2026, 1, 17),
                                      NEW_YORK_EVENING + days(2): date(2026, 1, 17)}

    assert set_home_zone(athlete, "America/New_York").key == "America/New_York"
    assert days_by_start(athlete) == {late: date(2026, 1, 15), late + days(1): date(2026, 1, 16),
                                      NEW_YORK_EVENING + days(2): date(2026, 1, 17)}  # its own offset
    assert everything(athlete) == before
    # Nothing is queued to rewrite them, only the fitness rows from the first day that moved (step 5b) and the
    # records (step 5c).
    assert queued() == [(RECOMPUTE_FITNESS_TASK, {"athlete_id": athlete.pk}),
                        (RECOMPUTE_RECORDS_TASK, {"athlete_id": athlete.pk})]
    assert set_home_zone(athlete, DEFAULT_HOME_ZONE).key == DEFAULT_HOME_ZONE
    assert days_by_start(athlete)[late] == date(2026, 1, 16)
    assert AthleteProfile.objects.of(athlete).count() == 1


@pytest.mark.django_db
def test_days_of_takes_only_the_athletes_own_activities(athlete: Athlete, other_athlete: Athlete) -> None:
    store_and_process(athlete, run(T0))
    store_and_process(other_athlete, run(T0))
    set_home_zone(other_athlete, "Pacific/Auckland")
    mine = Activity.objects.of(athlete).get()
    theirs = Activity.objects.of(other_athlete).get()
    with pytest.raises(ValueError, match="another athlete"):
        days_of(athlete, [mine, theirs])
    assert home_zone_of(athlete).key == DEFAULT_HOME_ZONE  # another athlete's zone is not mine
    assert home_zone_of(other_athlete.pk).key == "Pacific/Auckland"
    assert day_of(mine, home_zone_of(athlete)) == days_of(athlete.pk, [mine])[mine.pk] == T0.date()


# ------------------------------------------------------------------ recomputes


@pytest.mark.django_db
def test_a_threshold_recompute_keeps_the_stored_offset_and_a_version_recompute_reads_it_again(
        athlete: Athlete) -> None:
    thresholds.type_in(athlete, T0 - days(30), {"run.critical_speed": 3.5})
    store_and_process(athlete, run(T0, utc_offset_s=-5 * H))
    rows = Activity.objects.of(athlete)
    rows.update(utc_offset_min=600)  # not what the file says: a threshold recompute must leave it

    thresholds.type_in(athlete, T0 - days(1), {"run.critical_speed": 3.7})
    assert run_jobs() == 2  # the load recompute, then the fitness rows
    load = ActivityLoad.objects.of(athlete).get()
    assert load.thresholds_valid_from == T0 - days(1)  # the recompute did run
    assert rows.get().utc_offset_min == 600

    rows.update(engine_version="0.0.0-old")  # as if an older engine had made it
    call_command("recompute", stdout=io.StringIO())
    assert rows.get().utc_offset_min == -300  # read again from the file

    rows.update(utc_offset_min=None)  # an activity stored before the offset existed
    call_command("recompute", "--all", stdout=io.StringIO())
    assert rows.get().utc_offset_min == -300


# ------------------------------------------------------------------ the home zone


@pytest.mark.django_db
def test_the_home_zone_is_budapest_until_one_is_set(athlete: Athlete) -> None:
    assert DEFAULT_HOME_ZONE == "Europe/Budapest"
    assert home_zone_of(athlete).key == "Europe/Budapest"
    assert not AthleteProfile.objects.of(athlete).exists()
    assert set_home_zone(athlete, "Asia/Kathmandu").key == "Asia/Kathmandu"  # +5:45
    assert home_zone_of(athlete).key == "Asia/Kathmandu"


PLANTED = "Europe/PLANTEDzoneq7"


@pytest.mark.django_db
@pytest.mark.parametrize("name", [
    "", "Europe", "Europe/", "Europe/Budapest/", "../Europe/Budapest", "/etc/localtime", "europe/budapest",
    "Europe/Budapest ", "localtime", "Factory", "posixrules", "posix/Europe/Budapest", "right/UTC", PLANTED,
    "Mars/Olympus_Mons", "x" * (MAX_ZONE_NAME + 1), 3600, None,
])
def test_a_name_that_is_not_a_zone_is_refused_and_nothing_is_stored(athlete: Athlete, name: object) -> None:
    set_home_zone(athlete, "Asia/Tokyo")
    with pytest.raises(ZoneRefused) as caught:
        set_home_zone(athlete, name)  # type: ignore[arg-type]
    assert "PLANTED" not in str(caught.value)  # the text never repeats the name
    assert AthleteProfile.objects.of(athlete).get().home_time_zone == "Asia/Tokyo"
    # Saving the row directly is checked too.
    profile = AthleteProfile.objects.of(athlete).get()
    profile.home_time_zone = name  # type: ignore[assignment]
    with pytest.raises(ZoneRefused):
        profile.save()


@pytest.mark.django_db
def test_the_database_checks_the_shape_of_the_zone_name(athlete: Athlete) -> None:
    set_home_zone(athlete, "Asia/Tokyo")
    rows = AthleteProfile.objects.of(athlete)
    for bad in ("localtime", "Factory", "../x", "Europe/", "a b", ""):
        with pytest.raises(IntegrityError), transaction.atomic():
            rows.update(home_time_zone=bad)


@pytest.mark.django_db
def test_a_stored_name_that_no_longer_loads_falls_back_to_the_default_without_naming_it(
        athlete: Athlete, caplog: pytest.LogCaptureFixture) -> None:
    with connection.cursor() as cursor:  # past the checks: as if a later database had dropped the name
        cursor.execute("INSERT INTO training_athleteprofile (athlete_id, home_time_zone, updated_at) "
                       "VALUES (%s, %s, now())", [athlete.pk, PLANTED])
    assert home_zone_of(athlete).key == DEFAULT_HOME_ZONE
    assert "no longer loads" in caplog.text
    assert "PLANTED" not in caplog.text


def test_every_real_zone_passes_the_checks() -> None:
    names = available_timezones() - set(NOT_A_PLACE)
    assert len(names) > 400
    shape = re.compile(ZONE_NAME_SHAPE)
    assert all(shape.fullmatch(name) and len(name) <= MAX_ZONE_NAME for name in names)
    for name in ("Europe/Budapest", "America/New_York", "UTC", "Asia/Kolkata", "Pacific/Chatham",
                 "America/Argentina/ComodRivadavia"):
        assert checked_zone(name).key == name


def test_a_named_zone_loads_with_the_systems_time_zone_database_switched_off(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """On the NAS the zones may come only from the ``tzdata`` package (procrastinate -> python-dateutil ->
    tzdata in uv.lock). If that dependency goes, this test fails here instead of the NAS."""
    saved = zoneinfo.TZPATH
    zoneinfo.reset_tzpath([])
    ZoneInfo.clear_cache()  # or a zone loaded earlier would come from the cache and prove nothing
    try:
        assert zoneinfo.TZPATH == ()
        zone = checked_zone(DEFAULT_HOME_ZONE)
        assert datetime(2026, 7, 1, 12, tzinfo=UTC).astimezone(zone).utcoffset() == timedelta(hours=2)
        assert datetime(2026, 1, 1, 12, tzinfo=UTC).astimezone(zone).utcoffset() == timedelta(hours=1)
        assert checked_zone("America/New_York").key == "America/New_York"

        # The negative control: without the package as well, nothing loads (so the lines above used it).
        ZoneInfo.clear_cache()
        for name in [key for key in sys.modules if key == "tzdata" or key.startswith("tzdata.")]:
            monkeypatch.setitem(sys.modules, name, None)
        monkeypatch.setitem(sys.modules, "tzdata", None)
        with pytest.raises(ZoneRefused):
            checked_zone(DEFAULT_HOME_ZONE)
    finally:
        monkeypatch.undo()
        zoneinfo.reset_tzpath(saved)
        ZoneInfo.clear_cache()
    assert checked_zone(DEFAULT_HOME_ZONE).key == DEFAULT_HOME_ZONE
