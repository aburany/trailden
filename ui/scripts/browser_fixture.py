"""The browser check's extras for the made-up athlete (steps 7a and 7b), on the check's own throwaway
database.

Run by ``browser-check.mjs`` through Django with the real systemctl out of reach (its ``djangoScript()`` sets
up Django and points ``trailden_web.status.SYSTEMCTL`` nowhere first), never on its own:

- ``setup EMAIL START DAYS``: six more workouts two days before today (seven on one day: the calendar's cell
  must hold them; a strength session among them), stored and processed through the real store path and jobs,
  and two entered by hand on that day (no file, importer part 2: a gym session with a rating, a walk without
  one), through the real path of a source's list (``entered.create``); one named with markup in it and one
  with a very long name (the first strings a user typed that reach a page), through the real edit path; the
  newest workout from a file has its best efforts taken away (a pending row, with no numbers).
  ``START`` and ``DAYS`` are what the made-up athlete was made with: the made-up plan says which of its
  workouts is the run with a car drive and which the virtual ride (``madeup.PlannedWorkout.variant``). Prints
  what it made and found, as JSON (ids only).
- ``lengths-swim EMAIL START DAYS``: one more pool swim, nine days before today at an hour the made-up plan
  never uses: **worked out from its lengths** (swim records fix, part 1), as most real pool files are (60
  lengths of 25 m and six rests at the wall in ``length`` messages, a pool length, records with no distance
  and no speed). Stored and processed through the real store path and jobs, like ``setup``'s files, so its
  streams file, efforts and records are real. The made-up athlete's own pool swims are left as they are (no
  lengths). Run once, after ``setup``. Prints its id, what the pages must show of it (made-up known answers)
  and the workout with the most records now (never this one), as JSON.
- ``suspect-swim EMAIL START DAYS``: swim records fix, part 2: one more pool swim **of the old kind** (no
  ``length`` messages: its distance is the watch's own, as in his 18 old files of 2016 to 2018), twelve days
  before today at the lengths swim's hour, fast enough to hold the all-time 100 m by far: the check of the
  records lists it ("Pool distance from the watch, not its lengths", "Far ahead of your next best"). Stored and
  processed through the real store path and jobs. Run once, after ``lengths-swim``. **Two mixed pairs** (a
  lengths swim against a watch swim, compared like with like: the lengths swim's race clock, rests in) come of
  the planted swims, and are checked here from the stored entries: this swim's 100 m against the lengths swim's
  (57 s against its race clock of 76 s: still far ahead), and the lengths swim's 800 m against the setup's pool
  swim (608 s of swim time is 12 % ahead of its 680 s, but its race clock of 698 s is behind: not far ahead);
  that setup swim, a watch swim second there, is listed for its 2nd place.
  Prints its id and day, the workout that holds the 100 m once it is left out (worked out by leaving it out in a
  transaction that is rolled back: the lengths swim, which the check must then not list), the two pairs, and
  the workout with the most records now (never this one nor the lengths swim), as JSON.
- ``pending EMAIL``: a records mark with its job waiting, and a worker that answers: the pages say "updating".
- ``stalled EMAIL``: a records mark and no job: the pages say "stuck".
- ``clear EMAIL``: no mark, no waiting job of the athlete, a worker that answers: nothing to say.
- ``noroute EMAIL ID``: the workout's route row taken away and nothing waiting (the engine refused the line, or a
  recompute failed): the route is missing, made at the next update; nothing says "updating" (review of 7b, M1).
- ``unroute EMAIL ID``: the workout's route row taken away, a recompute of the athlete waiting and a worker
  that answers: the route is pending, the pages say "updating" (step 7b).
- ``work EMAIL``: a worker runs the jobs that wait (an edit's records and fitness jobs), then ``clear``.
- ``fitness-pending EMAIL``: a fitness mark with its job waiting, and a worker that answers: the form chart
  says its numbers may still change (step 7c).
- ``outdated EMAIL``: the fitness rows said to be of another engine version (their ``model_version``): the
  form chart says they come from older maths, and shows no usual level (step 7c). ``current EMAIL`` puts the
  version back (the rows are otherwise as made), then ``clear``.
- ``records-outdated EMAIL``: the record entries said to be of other record settings: the records page says
  they come from older maths (step 7c, phase B). ``records-current EMAIL`` puts the settings' version back,
  then ``clear``.
- ``reroute EMAIL ID``: the waiting recompute's work for that workout: its file read again through the same
  call the recompute makes (``processing.process_raw_file``, which makes the line), the jobs that left run by
  a worker, then ``clear``. Only that workout: the recompute would also work out the pending workout again.
- ``heatmap-facts EMAIL START DAYS CAR VIRTUAL``: what the heatmap must draw (step 7c, phase C), from the
  stored rows, the made-up plan and the reader, as JSON with ids, sports, counts and yes/no only (never a
  position): whether the virtual ride has a stored line (so leaving it off the map is a real refusal) and the
  car drive a cut stretch, how many training segments the car drive's light line has, the workouts of the trip
  abroad, the year of the newest workout (the page's default), and each year's outdoor workouts with a line
  (the reader's, ``display_read.heatmap``) with their sports.
- ``heatmap-lastyear EMAIL``: the two oldest outdoor workouts with a line moved back 52 weeks (into the
  year before; nothing else of them changes), so the year filter has a second year. Prints their ids and
  that year. ``heatmap-restore EMAIL ID ID`` moves them forward again.
- ``explored-pending EMAIL``: the lines without their squares, as the release before the explored areas left them,
  and the job that fills them waiting (``work`` runs it).
- ``heatmap-years EMAIL`` (heatmap round 2): the outdoor workouts with a line spread over three years, every
  third moved back 52 weeks and every third 104 (nothing else of them changes): "All years" then holds several
  years of the made-up routes around home, curvy loops whose detail line has more points than the light one.
  Prints the ids moved back one and two years, and how many detail and light points the routes have in all
  (counts). ``heatmap-years-restore EMAIL IDS IDS`` (each a comma-separated list) moves them forward again.

- ``thresholds-bare EMAIL`` (the thresholds page): everything the athlete set taken away, and the load worked out
  without it: the page then has first values to suggest. Prints what was taken away, as JSON (made-up values).
  ``thresholds-restore EMAIL JSON`` puts exactly that back (and takes away what the check set).
- ``resting-files EMAIL unread|reading|read``: how far the files are read for the resting heart rate the watch
  wrote (``watch_values``).
- ``progress-files EMAIL unread|reading|read`` (the page "Progress"): the last five files with nothing kept for the
  page, as an older release left them; the same with the update's recompute on its way; or all read again and the
  answers worked out. ``progress-older EMAIL change|week|failing``: the answers said to be from before a change,
  of last week, or due for more than a day. ``progress-pools EMAIL``: his swims of the last months said to be in two
  other pools (``progress-files EMAIL again`` puts it right).
- ``threshold-facts EMAIL``: what the page must show, as JSON: the values stored (key, value, day), and how many
  suggestions each list has.
- ``garmin-sync EMAIL STATE``: the Garmin sync's row as the worker would leave it (nothing here ever asks Garmin):
  ``none`` (never turned on), ``running``, ``done`` (a run ten minutes ago that brought two workouts), ``justnow``
  (the same, a moment ago), ``refused`` (the key), ``late`` (the worker is down since hours), ``cutoff`` (killed twice in a
  row), ``missed`` (given-up workouts, one named with markup, one very long, and ones without a recording).

- ``weight-facts EMAIL`` (session 1.9): what the page "Weight" must show, as JSON: today, the last weight and its
  day, the days typed in, the days and the pieces of the line in all, and the two changes (made-up values).
  ``weight-gone EMAIL``: the weights typed in for today taken away (a step that failed may have left one).
- ``health-facts EMAIL``: what the page "Health" must show, as JSON: today, both totals, the points and how many values he
  typed in. ``health-gone EMAIL``: all of those taken away. ``health-old EMAIL``: one of each for a year ago, of two years ago
  and of thirteen months ago. ``health-spoil EMAIL``: none of them opens any more, and with a second call as it was.
- ``scale-spoil EMAIL COUNT``: the first weights of the scale (0: all of them, and all nights) can't be opened any more,
  as if their stored bytes or the server's key had changed; the same call again puts them right. ``night-spoil EMAIL``:
  the same with the oldest night.
- ``sleep-facts EMAIL``: what the page "Sleep" must show, as JSON: the last night, the bars of the chart, the months.
  ``night-facts EMAIL``: a day of each kind for a night's own view (both, the mat alone, the machine alone), as JSON.
  ``night-whole EMAIL DAY``: the machine's night of this day is not whole; the same call again: it is. ``mat-aside
  EMAIL``, ``machine-aside EMAIL``: all nights of the one given to another athlete; ``nights-back EMAIL``: back.
  ``night-away EMAIL``: the last night taken out (printed as it is stored), ``night-back EMAIL ROWS``: and put back.
  ``night-as EMAIL odd|ordinary``: the last night with other numbers, either 80 minutes shorter than usual with a heart
  rate 6 higher, after two days with the highest loads of all, or right in the middle (prints the rows and the loads as
  they were; ``night-as-before EMAIL PRINTED`` puts both back). ``nights-few EMAIL COUNT``: all but the last night and
  this many before it given to another athlete (``nights-back``).
- ``home-cards EMAIL KEYS``: exactly these cards on Home, in this order (comma-separated; "-": none), and no word of his
  about any of them.
- ``home-idle EMAIL SPORT``: the stored numbers of this sport's workouts of the last eight weeks say "other", as if he
  hadn't done any (nothing is worked out again). Prints their ids; ``home-idle-over EMAIL SPORT IDS`` takes it back.
- ``name EMAIL ID NAME``: his own name for a workout, as his edit form on another device would store it (an empty one
  takes it away): something the open pages show has changed, and nothing waits.
- ``withings EMAIL STATE``: the connection to Withings as the Settings page may find it: ``off`` (never connected),
  ``kept`` (disconnected, the scale's weights kept), ``running``, ``ok``, ``waiting`` (too many requests) or
  ``refused`` (the login is over, with Withings' own number), ``no-sleep`` (the weights only: the permission for the
  nights was left out) or ``no-nights`` (the weights come, the nights have failed for two days). No login is made: nothing could be fetched.

Every value is made up.
"""

from __future__ import annotations

import gzip
import json
import sys
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from django.core.management import call_command
from django.db import connection, transaction
from django.db.models import Count
from django.utils import timezone

from trailden_connectors.withings import Night
from trailden_engine.heart_score import CholesterolUnit, Smoking, SugarUnit
from trailden_engine.testing.synth import Leg, Scenario, pool_lengths, to_fit, to_gpx, to_tcx
from trailden_web import clock
from trailden_web.core.models import WORKER_HEARTBEAT, Athlete, WorkerHeartbeat
from trailden_web.training import (
    activities_read,
    batches,
    days,
    display_read,
    entered,
    fitness,
    health,
    health_page,
    health_values,
    jobs,
    locks,
    madeup,
    processing,
    progress,
    records,
    records_read,
    sealing,
    sleep,
    sleep_page,
    store,
    thresholds,
    watch_values,
    weight,
)
from trailden_web.training.codes import RECORDS_LEFT_OUT, ConnectionKind
from trailden_web.training.entered import EnteredWorkout
from trailden_web.training.madeup import ORIGIN
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityEdit,
    ActivityLoad,
    ActivityProgress,
    ActivityRoute,
    ActivitySource,
    BestEffort,
    Dismissal,
    FitnessRecomputeMark,
    GarminSync,
    GarminSyncItem,
    HealthEntry,
    HomeCard,
    HomeSnooze,
    LoadRecomputeMark,
    MachineNight,
    MatNight,
    MetricSnapshot,
    ProgressAnswers,
    ProgressDue,
    RawFile,
    RecordsRecomputeMark,
    ScaleWeight,
    SourceConnection,
    ThresholdEntry,
    WithingsLink,
)

# The version the "outdated" mode writes on the fitness rows: another engine's, made up. The
# "records-outdated" mode writes it on the record entries' settings version.
OLDER_VERSION = "0.0.0+made-up-older"

# The first strings a user typed that reach a page: markup must show as text, a long name must not break a row
# or a grid cell. The handler would set a flag the check looks for.
MARKUP_NAME = '<img src=x onerror="document.body.dataset.xss=1"><b>bold</b> & "quoted" hill repeats'
MARK_SECOND = 37
LONG_NAME = ("A very long name for an easy swim in the pool to see that a row and a cell hold it: "
             + "Supercalifragilisticexpialidocious" * 6)


def _athlete(email: str) -> Athlete:
    return Athlete.objects.get(email=email)


def _heartbeat() -> None:
    WorkerHeartbeat.objects.update_or_create(name=WORKER_HEARTBEAT, defaults={"seen_at": timezone.now()})


def _drop_waiting_jobs(athlete: Athlete) -> None:
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM procrastinate_jobs WHERE status = 'todo' AND args->>'athlete_id' = %s",
                       [str(athlete.pk)])


def clear(athlete: Athlete) -> None:
    for mark in (RecordsRecomputeMark, FitnessRecomputeMark, LoadRecomputeMark):
        mark.objects.of(athlete).delete()
    _drop_waiting_jobs(athlete)
    _heartbeat()


def pending(athlete: Athlete) -> None:
    clear(athlete)
    with transaction.atomic():
        records.mark_stale(athlete.pk)  # the mark, and its job waiting


def stalled(athlete: Athlete) -> None:
    clear(athlete)
    RecordsRecomputeMark.objects.create(athlete=athlete)  # a mark no job will clear


def _files(day: date) -> list[bytes]:
    def at(hour: int) -> datetime:
        # 37 seconds past the hour: the made-up plan's starts are whole minutes, so these are found by it.
        return datetime.combine(day, time(hour, 0, MARK_SECOND), tzinfo=UTC)

    run = Scenario((Leg(1500, 3.2, 150, cadence=84),), "running", start=at(9), origin=ORIGIN,
                   serial_number=3_100_007_001)
    ride = Scenario((Leg(1800, 0.0, 135, power=205, cadence=88),), "cycling", "indoor_cycling", start=at(11),
                    origin=None, start_altitude_m=None, serial_number=3_100_007_002)
    swim = Scenario((Leg(240, 1.0), Leg(600, 1.2), Leg(240, 1.0)), "swimming", "lap_swimming", start=at(7),
                    origin=None, start_altitude_m=None, serial_number=3_100_007_003)
    hike = Scenario((Leg(1800, 1.2, 112, cadence=55, climb_m=150.0),), "hiking", start=at(13), origin=ORIGIN)
    road = Scenario((Leg(2400, 8.0, 130, cadence=85, climb_m=100.0),), "cycling", start=at(15), origin=ORIGIN)
    gym = Scenario((Leg(1800, 0.0, 112),), "training", "strength_training", start=at(17), origin=None,
                   start_altitude_m=None, serial_number=3_100_007_004)
    return [to_fit(run), to_fit(ride), to_fit(swim), gzip.compress(to_gpx(hike), mtime=0), to_tcx(road),
            to_fit(gym)]


def _by_hand(athlete: Athlete, day: date) -> dict[str, int]:
    """Two workouts entered by hand on ``day`` (whole seconds: never found by ``MARK_SECOND``): a gym session
    with a rating and no distance, and a walk without a rating, as a row of a source's list gives them."""
    gym = EnteredWorkout(start=datetime.combine(day, time(19, 0), tzinfo=UTC), family="strength",
                         sport="Weight Training", indoor=False, elapsed_s=2700.0, moving_s=2700.0,
                         distance_m=None, climb_m=None, rating=7.0)
    walk = EnteredWorkout(start=datetime.combine(day, time(20, 0), tzinfo=UTC), family="walk_hike",
                          sport="Walk", indoor=False, elapsed_s=3300.0, moving_s=3000.0, distance_m=4200.0,
                          climb_m=25.0, rating=None)
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        connection_, _ = SourceConnection.objects.of(athlete).get_or_create(
            athlete=athlete, kind=ConnectionKind.MADE_UP.value)
        gym_id = entered.create(connection_, "browser-check-hand-1", "Gym by hand", gym).pk
        walk_id = entered.create(connection_, "browser-check-hand-2", "", walk).pk
    return {"by_hand": gym_id, "by_hand_walk": walk_id}


def _made_up(athlete: Athlete, start: date, span: int) -> dict[str, int]:
    """The made-up plan's two single workouts (part 0 of step 7b) by their start: the run with a car drive and
    the virtual ride; and its two boat trips, one marked "Not training"."""
    found = {}
    for planned in [*madeup.plan(start=start, days=span), *madeup.plan_boats(start=start, days=span)]:
        if planned.variant:
            found[planned.variant] = Activity.objects.of(athlete).get(start_time=planned.scenario.start).pk
    return found


def setup(athlete: Athlete, start: date, span: int) -> dict[str, object]:
    home = days.home_zone_of(athlete)
    crowded = timezone.now().astimezone(home).date() - timedelta(days=2)
    batch = batches.open_batch(athlete, ConnectionKind.MADE_UP)
    for number, data in enumerate(_files(crowded), start=1):
        store.store_file(athlete, data, batch, source_id=f"browser-check-{number}")
    batches.close_batch(athlete, batch)
    by_hand = _by_hand(athlete, crowded)
    call_command("procrastinate", "worker", "--one-shot")
    on_day = activities_read.between(athlete, crowded, crowded).items
    by_sport = {w.sport: w for w in on_day if w.start.second == MARK_SECOND}
    named = {}
    for sport, name in (("run", MARKUP_NAME), ("swim", LONG_NAME)):
        activity = Activity.objects.of(athlete).get(pk=by_sport[sport].id)
        processing.save_edit(activity, name=name, sport_override="", rpe=None)
        named[sport] = activity.pk
    # The newest workout from a file (one entered by hand has no best efforts of its own to take away).
    newest = next(w for w in activities_read.page(athlete, 0, 50).items if w.has_file)
    BestEffort.objects.of(athlete).filter(activity_id=newest.id).delete()  # marks the records: a job waits
    call_command("procrastinate", "worker", "--one-shot")  # the jobs the edits and the deletion left
    clear(athlete)
    single = _made_up(athlete, start, span)
    # The ride on a trainer (page fixes, C3): a distance that stays at 0 m.
    trainer = Activity.objects.of(athlete).get(pk__in=[w.id for w in on_day if w.start.second == MARK_SECOND],
                                               indoor=True, sport="cycling")
    # A made-up run with a line of its own (a loop or an out-and-back: no car), the newest one before the
    # crowded day.
    lined = ActivityRoute.objects.of(athlete).filter(family="run", detail__isnull=False, indoor=False)
    plain = (lined.exclude(activity_id=single[madeup.CAR_DRIVE])
             .filter(activity__start_time__lt=datetime.combine(crowded, time.min, tzinfo=UTC))
             .order_by("-activity__start_time").values_list("activity_id", flat=True).first())
    return {"crowded": crowded.isoformat(), "crowded_count": len(on_day), "markup": named["run"],
            "long": named["swim"], "pending": newest.id, "pending_day": newest.day.isoformat(),
            "markup_name": MARKUP_NAME, "long_name": LONG_NAME, "run": plain, "car": single[madeup.CAR_DRIVE],
            "virtual": single[madeup.VIRTUAL_RIDE], "boat": single[madeup.BOAT_NOT_MARKED],
            "boat_marked": single[madeup.BOAT_MARKED],
            "boat_marked_day": (start + timedelta(days=next(
                w.day for w in madeup.plan_boats(start=start, days=span)
                if w.variant == madeup.BOAT_MARKED))).isoformat(), "swim": by_sport["swim"].id,
            "strength": by_sport["strength"].id, "trainer": trainer.pk,
            "records": _most_records(athlete), **by_hand}


def _most_records(athlete: Athlete, *but: int) -> int:
    """The workout with the most record entries (its badges at the time); never one of ``but``."""
    found = (Achievement.objects.of(athlete).filter(retired_at__isnull=True, activity__isnull=False)
             .exclude(activity_id__in=but)
             .values("activity_id").annotate(entries=Count("id")).order_by("-entries", "activity_id").first())
    if found is None:
        raise SystemExit("the made-up athlete has no records")
    return int(found["activity_id"])


# The pool swim with lengths (swim records fix, part 1). Every value is made up; the known answers below
# follow from the legs: a warm-up of 8 lengths in 24 s each and 45 s at the wall, five sets of 8 lengths in
# 19 s each with 30 s at the wall after each, 12 lengths in 23 s each to end with.
LENGTHS_DAYS_BACK = 9  # older than the "new in the last 7 days" list
LENGTHS_HOUR = 4  # the made-up plan's earliest start is 05:40 (UTC), its latest 23:15
LENGTHS_CLEAR_S = 3600.0  # nothing of the plan may start this near it
LENGTHS_POOL_M = 25.0
LENGTHS_RESTS_S = ((192, 237), (389, 419), (571, 601), (753, 783), (935, 965), (1117, 1147))
LENGTHS_ELAPSED_S = 1423
LENGTHS_ANSWERS = {  # effort -> (swim time, race clock), in seconds
    "distance:100m": (76, 76), "distance:400m": (304, 334), "distance:1500m": (1228, 1423),
}


def _lengths_scenario(when: datetime) -> Scenario:
    rest_45, rest_30 = Leg(45, 0.0, heart_rate=128), Leg(30, 0.0, heart_rate=134)
    parts: tuple[Leg, ...] = (*pool_lengths(8, LENGTHS_POOL_M, 24, heart_rate=122), rest_45)
    for _ in range(5):
        parts += (*pool_lengths(8, LENGTHS_POOL_M, 19, heart_rate=152), rest_30)
    parts += pool_lengths(12, LENGTHS_POOL_M, 23, heart_rate=126)
    # As a real pool watch writes it: no distance and no speed in the records, each length's own timestamp
    # written a little after its end.
    return Scenario(parts, "swimming", "lap_swimming", start=when, origin=None, start_altitude_m=None,
                    lengths=True, pool_length_m=LENGTHS_POOL_M, device_distance=False, device_speed=False,
                    length_stamp_late_s=2, serial_number=3_100_007_005)


def lengths_swim(athlete: Athlete, start: date, span: int) -> dict[str, object]:
    home = days.home_zone_of(athlete)
    day = timezone.now().astimezone(home).date() - timedelta(days=LENGTHS_DAYS_BACK)
    when = datetime.combine(day, time(LENGTHS_HOUR, 0, MARK_SECOND), tzinfo=UTC)
    planned = [*(p.scenario.start for p in madeup.plan(start=start, days=span)),
               *(p.start for p in madeup.plan_entered(start=start, days=span))]
    if any(abs((other - when).total_seconds()) < LENGTHS_CLEAR_S for other in planned):
        raise SystemExit("a made-up workout starts near the pool swim with lengths")
    efforts_before = BestEffort.objects.of(athlete).count()
    workouts_before = Activity.objects.of(athlete).count()
    batch = batches.open_batch(athlete, ConnectionKind.MADE_UP)
    store.store_file(athlete, to_fit(_lengths_scenario(when)), batch, source_id="browser-check-lengths")
    batches.close_batch(athlete, batch)
    call_command("procrastinate", "worker", "--one-shot")
    clear(athlete)
    activity = Activity.objects.of(athlete).get(start_time=when)
    # One new workout of its own (joined to none), worked out from its lengths; nothing else was worked out
    # again (the pending workout stays pending).
    alone = ActivitySource.objects.of(athlete).filter(activity=activity).count() == 1
    if not alone or Activity.objects.of(athlete).count() != workouts_before + 1:
        raise SystemExit("the pool swim with lengths is not a workout of its own")
    if BestEffort.objects.of(athlete).count() != efforts_before + 1:
        raise SystemExit("storing the pool swim with lengths worked another workout out again")
    if (activity.distance_source, activity.distance_m) != ("lengths", 60 * LENGTHS_POOL_M):
        raise SystemExit("the pool swim was not worked out from its lengths")
    return {"lengths": activity.pk, "lengths_day": day.isoformat(), "lengths_elapsed_s": LENGTHS_ELAPSED_S,
            "lengths_rests_s": LENGTHS_RESTS_S, "lengths_answers": LENGTHS_ANSWERS,
            "records": _most_records(athlete, activity.pk)}


# The old-style pool swim of part 2 (made up): 2 minutes easy, 70 s at 1.75 m/s (its 100 m in 57 s, against the
# lengths swim's 76 s: far ahead), 3 minutes easy; no lengths, the watch's own distance in every record.
SUSPECT_DAYS_BACK = 12
HUNDRED = "distance:100m"
EIGHT_HUNDRED = "distance:800m"


class _RolledBack(Exception):
    """Ends the transaction that left the suspect swim out only to see what follows."""


def _holder_of_100m(athlete: Athlete) -> int | None:
    return (Achievement.objects.of(athlete).filter(retired_at__isnull=True, family="swim", period="all",
                                                  effort=HUNDRED, rank_now=1)
            .values_list("activity_id", flat=True).first())


def _first_two(athlete: Athlete, effort: str) -> list[tuple[int, float, float | None]]:
    """The all-time swim entries of rank 1 and 2 of an effort: (workout, value, race clock)."""
    return [(pk, value, race) for pk, value, race in Achievement.objects.of(athlete).filter(
        retired_at__isnull=True, family="swim", period="all", effort=effort, rank_now__lte=2)
        .order_by("rank_now").values_list("activity_id", "value", "race_s")]


def _mixed_pairs(athlete: Athlete, suspect: int, lengths: int) -> dict[str, object]:
    """The two mixed pairs of the module text, checked from the stored entries and the check's own answer."""
    (holder, value, _), (second, _, second_race) = _first_two(athlete, HUNDRED)
    if ((holder, second) != (suspect, lengths) or second_race is None
            or not records_read.far_ahead(HUNDRED, value, second_race)):
        raise SystemExit("the old-style swim's 100 m is not far ahead of the lengths swim's race clock")
    (holder, value, race), (second, second_value, _) = _first_two(athlete, EIGHT_HUNDRED)
    watch = Activity.objects.of(athlete).filter(pk=second, distance_source="device").exists()
    if (holder != lengths or race is None or not watch
            or not records_read.far_ahead(EIGHT_HUNDRED, value, second_value)
            or records_read.far_ahead(EIGHT_HUNDRED, race, second_value)):
        raise SystemExit("the lengths swim's 800 m is not ahead on swim time and behind on its race clock")
    check = {s.activity_id: s for s in records_read.records_check(athlete).suspects}
    hundred = {one.record.entry.effort: one.reasons for one in check[suspect].records}[HUNDRED]
    if records_read.REASON_FAR_AHEAD not in hundred or lengths in check:
        raise SystemExit("the check does not compare the mixed pairs like with like")
    # The setup's swim, a watch swim second on the 800 m: listed for that place (the watch's distance).
    places = {(one.record.entry.effort, one.place): one.reasons for one in check[second].records}
    if places.get((EIGHT_HUNDRED, 2)) != (records_read.REASON_WATCH_DISTANCE,):
        raise SystemExit("the watch swim second on the 800 m is not listed for that place")
    return {"pair_far": {"holder": suspect, "effort": HUNDRED},
            "pair_not_far": {"holder": lengths, "second": second, "effort": EIGHT_HUNDRED}}


def suspect_swim(athlete: Athlete, start: date, span: int) -> dict[str, object]:
    home = days.home_zone_of(athlete)
    day = timezone.now().astimezone(home).date() - timedelta(days=SUSPECT_DAYS_BACK)
    when = datetime.combine(day, time(LENGTHS_HOUR, 0, MARK_SECOND), tzinfo=UTC)
    planned = [*(p.scenario.start for p in madeup.plan(start=start, days=span)),
               *(p.start for p in madeup.plan_entered(start=start, days=span))]
    if any(abs((other - when).total_seconds()) < LENGTHS_CLEAR_S for other in planned):
        raise SystemExit("a made-up workout starts near the old-style pool swim")
    parts = (Leg(120, 1.0, heart_rate=125), Leg(70, 1.75, heart_rate=165), Leg(180, 1.0, heart_rate=130))
    batch = batches.open_batch(athlete, ConnectionKind.MADE_UP)
    store.store_file(athlete, to_fit(Scenario(parts, "swimming", "lap_swimming", start=when, origin=None,
                                              start_altitude_m=None, serial_number=3_100_007_006)),
                     batch, source_id="browser-check-suspect")
    batches.close_batch(athlete, batch)
    call_command("procrastinate", "worker", "--one-shot")
    clear(athlete)
    activity = Activity.objects.of(athlete).get(start_time=when)
    if activity.distance_source != "device" or _holder_of_100m(athlete) != activity.pk:
        raise SystemExit("the old-style pool swim does not hold the 100 m with the watch's distance")
    listed = {s.activity_id: s.reasons for s in records_read.records_check(athlete).suspects}
    if listed.get(activity.pk) != (records_read.REASON_WATCH_DISTANCE, records_read.REASON_FAR_AHEAD):
        raise SystemExit("the check of the records does not list the old-style pool swim with both reasons")
    # What follows once he leaves it out, seen in a transaction that is rolled back.
    after: dict[str, object] = {}
    try:
        with transaction.atomic():
            processing.set_records_choice(athlete.pk, activity.pk, RECORDS_LEFT_OUT)
            records.recompute_marked(athlete.pk)
            after["next"] = _holder_of_100m(athlete)
            after["listed"] = after["next"] in {s.activity_id for s in records_read.records_check(athlete).suspects}
            raise _RolledBack
    except _RolledBack:
        pass
    lengths = list(Activity.objects.of(athlete).filter(distance_source="lengths").values_list("pk", flat=True))
    if after.get("next") not in lengths or _holder_of_100m(athlete) != activity.pk:
        raise SystemExit("leaving the old-style pool swim out does not hand the 100 m to the lengths swim")
    if after["listed"]:
        raise SystemExit("the next holder, a lengths swim, is listed: by the rests difference?")
    return {"suspect": activity.pk, "suspect_day": day.isoformat(), "suspect_next": after["next"],
            **_mixed_pairs(athlete, activity.pk, int(str(after["next"]))),
            "records": _most_records(athlete, activity.pk, *lengths)}


def noroute(athlete: Athlete, activity_id: int) -> None:
    """The route not worked out, and nothing waiting to make it."""
    clear(athlete)
    ActivityRoute.objects.of(athlete).filter(activity_id=activity_id).delete()


def unroute(athlete: Athlete, activity_id: int) -> None:
    """The route not worked out yet, and the recompute that will make it waiting for a worker that answers."""
    clear(athlete)
    ActivityRoute.objects.of(athlete).filter(activity_id=activity_id).delete()
    jobs.recompute_stale.defer(athlete_id=athlete.pk, everything=False)


def explored_pending(athlete: Athlete) -> None:
    clear(athlete)
    ActivityRoute.objects.of(athlete).update(squares=None, squares_grid="", squares_line=None)
    jobs.fill_squares.defer(athlete_id=athlete.pk)


def work(athlete: Athlete) -> None:
    """A worker runs what waits, then nothing waits."""
    call_command("procrastinate", "worker", "--one-shot")
    clear(athlete)


def fitness_pending(athlete: Athlete) -> None:
    """A fitness mark with its job waiting (a change came in), and a worker that answers."""
    clear(athlete)
    with transaction.atomic():
        fitness.mark_from(athlete.pk, None)


def outdated(athlete: Athlete) -> None:
    """The fitness rows of another engine version: what a release with new maths leaves until its update."""
    clear(athlete)
    MetricSnapshot.objects.of(athlete).update(model_version=OLDER_VERSION)


def current(athlete: Athlete) -> None:
    MetricSnapshot.objects.of(athlete).filter(model_version=OLDER_VERSION).update(
        model_version=fitness.FITNESS_SETTINGS.model_version())
    clear(athlete)


def records_outdated(athlete: Athlete) -> None:
    """The record entries of other record settings: what a release with new record rules leaves until its
    update."""
    clear(athlete)
    Achievement.objects.of(athlete).update(settings_version=OLDER_VERSION)


def records_current(athlete: Athlete) -> None:
    Achievement.objects.of(athlete).filter(settings_version=OLDER_VERSION).update(
        settings_version=records.RECORD_SETTINGS.version())
    clear(athlete)


def reroute(athlete: Athlete, activity_id: int) -> None:
    """The waiting recompute's work for one workout (its file read again: the line is made), then nothing
    waits."""
    _drop_waiting_jobs(athlete)
    raw_file_id = (ActivitySource.objects.of(athlete).filter(activity_id=activity_id)
                   .values_list("raw_file_id", flat=True).get())
    processing.process_raw_file(athlete.pk, raw_file_id, force=True)
    call_command("procrastinate", "worker", "--one-shot")  # the jobs the file left (records, fitness)
    clear(athlete)


# The heatmap's facts (step 7c, phase C).
WORLD = (-90.0, -180.0, 90.0, 180.0)
MOVED_BACK = timedelta(weeks=52)


def _heatmap_years(athlete: Athlete) -> dict[str, dict[str, str]]:
    """Each year's outdoor workouts with a line, as the reader gives them: id -> sport."""
    span = Activity.objects.of(athlete).order_by("start_time").values_list("start_time", flat=True)
    first, last = span.first(), span.last()
    if first is None or last is None:
        return {}
    found = {}
    for year in range(first.year - 1, last.year + 2):  # a local day can be in the year next to UTC's
        lines = display_read.heatmap(athlete, WORLD, first=date(year, 1, 1), last=date(year, 12, 31)).lines
        if lines:
            found[str(year)] = {str(line.activity_id): line.family for line in lines}
    return found


def heatmap_facts(athlete: Athlete, start: date, span: int, car: int, virtual: int) -> dict[str, object]:
    car_line = ActivityRoute.objects.of(athlete).get(activity_id=car).overview or {"segments": []}
    kinds = [segment["kind"] for segment in car_line["segments"]]
    virtual_row = ActivityRoute.objects.of(athlete).get(activity_id=virtual)
    away = madeup.trip_days(span)
    on_trip = [planned.scenario.start for planned in madeup.plan(start=start, days=span)
               if planned.day in away]
    trip = list(Activity.objects.of(athlete).filter(start_time__in=on_trip).values_list("pk", flat=True))
    # The newest workout from a file (one entered by hand has no best efforts of its own to take away).
    newest = display_read.last_line_day(athlete)
    assert newest is not None
    return {"virtual_line": virtual_row.indoor and virtual_row.overview is not None,
            "car_cut": "cut" in kinds, "car_route_segments": kinds.count("route"), "trip": trip,
            "last_year": newest.year, "years": _heatmap_years(athlete)}


def heatmap_lastyear(athlete: Athlete) -> dict[str, object]:
    oldest = list(ActivityRoute.objects.of(athlete).filter(indoor=False, overview__isnull=False)
                  .order_by("activity__start_time").values_list("activity_id", flat=True)[:2])
    for activity in Activity.objects.of(athlete).filter(pk__in=oldest):
        activity.start_time -= MOVED_BACK
        activity.save(update_fields=["start_time"])
    years = [year for year, lines in _heatmap_years(athlete).items() if set(map(str, oldest)) <= set(lines)]
    if len(years) != 1:
        raise SystemExit("the moved workouts are not in one year")
    return {"moved": oldest, "year": int(years[0])}


def heatmap_restore(athlete: Athlete, moved: list[int]) -> None:
    for activity in Activity.objects.of(athlete).filter(pk__in=moved):
        activity.start_time += MOVED_BACK
        activity.save(update_fields=["start_time"])


def heatmap_years(athlete: Athlete) -> dict[str, object]:
    lined = list(ActivityRoute.objects.of(athlete).filter(indoor=False, overview__isnull=False)
                 .order_by("activity__start_time").values_list("activity_id", "detail", "overview"))
    back = {1: [activity_id for n, (activity_id, _, _) in enumerate(lined) if n % 3 == 1],
            2: [activity_id for n, (activity_id, _, _) in enumerate(lined) if n % 3 == 2]}
    for weeks, ids in ((52, back[1]), (104, back[2])):
        for activity in Activity.objects.of(athlete).filter(pk__in=ids):
            activity.start_time -= timedelta(weeks=weeks)
            activity.save(update_fields=["start_time"])

    def points(line: dict[str, list[dict[str, object]]] | None) -> int:
        segments = [] if line is None else line["segments"]
        return sum(len(segment["lat"]) for segment in segments if segment["kind"] == "route")  # type: ignore[arg-type]

    return {"back1": back[1], "back2": back[2], "detail_points": sum(points(d) for _, d, _ in lined),
            "light_points": sum(points(o) for _, _, o in lined)}


def heatmap_years_restore(athlete: Athlete, back1: list[int], back2: list[int]) -> None:
    for weeks, ids in ((52, back1), (104, back2)):
        for activity in Activity.objects.of(athlete).filter(pk__in=ids):
            activity.start_time += timedelta(weeks=weeks)
            activity.save(update_fields=["start_time"])


def _loads_again(athlete: Athlete) -> None:
    """The load of every workout from the thresholds as they are now, and what follows from it."""
    clear(athlete)
    LoadRecomputeMark.objects.create(athlete=athlete, since=thresholds.FROM_THE_START)
    with transaction.atomic():
        jobs.recompute_load.defer(athlete_id=athlete.pk)
    work(athlete)


ENTRY_FIELDS = ("key", "value", "valid_from", "basis", "confidence", "suggestion_made_at", "back_dated")


def thresholds_bare(athlete: Athlete) -> list[dict[str, object]]:
    taken = [{name: value.isoformat() if isinstance(value, datetime) else value for name, value in row.items()}
             for row in ThresholdEntry.objects.of(athlete).order_by("id").values(*ENTRY_FIELDS)]
    ThresholdEntry.objects.of(athlete).delete()
    Dismissal.objects.of(athlete).delete()
    _loads_again(athlete)
    return taken


def thresholds_restore(athlete: Athlete, rows: list[dict[str, object]]) -> None:
    ThresholdEntry.objects.of(athlete).delete()
    Dismissal.objects.of(athlete).delete()
    for row in rows:
        ThresholdEntry.objects.create(athlete=athlete, **row)
    _loads_again(athlete)


def threshold_facts(athlete: Athlete) -> dict[str, object]:
    now = timezone.now()
    home = days.home_zone_of(athlete)
    return {
        "stored": [[row.key, row.value, row.valid_from.astimezone(home).date().isoformat()]
                   for row in ThresholdEntry.objects.of(athlete).order_by("valid_from", "key")],
        "open": [s.key for s in thresholds.open_suggestions(athlete, now)],
        "steps": len(thresholds.import_steps(athlete)),
        "swims": sorted(set(ActivityLoad.objects.of(athlete).filter(family="swim", activity__has_file=True)
                            .values_list("picked_method", flat=True))),
        "heart": _heart(athlete),
    }


def _heart(athlete: Athlete) -> dict[str, object]:
    """The loads that come from heart rate (how many, their points together), and the others' points."""
    rows = list(ActivityLoad.objects.of(athlete).values_list("picked_method", "picked_points"))
    points = [p or 0.0 for method, p in rows if method == "heart_rate"]
    return {"workouts": len(points), "points": round(sum(points), 3),
            "others": round(sum(p or 0.0 for method, p in rows if method != "heart_rate"), 3)}


def resting_files(athlete: Athlete, state: str) -> None:
    """The files as an older release left them (``unread``), the same with the update's recompute on its way
    (``reading``), or all read for what the watch wrote (``read``)."""
    clear(athlete)
    if state == "read":
        watch_values.read_missing(athlete.pk)
        return
    RawFile.objects.of(athlete).update(watch_values_read=False, fit_resting_hr=None)
    if state == "reading":
        jobs.recompute_stale.defer(athlete_id=athlete.pk)


def progress_files(athlete: Athlete, state: str) -> None:
    clear(athlete)
    if state == "again":  # after ``progress-pools``
        ActivityProgress.objects.of(athlete).filter(family="swim").delete()
        state = "read"
    if state == "read":
        progress.read_missing(athlete.pk)
        progress.refresh(athlete.pk)
        return
    last = ActivityProgress.objects.of(athlete).order_by("-activity__start_time")[:5]
    ActivityProgress.objects.filter(pk__in=list(last.values_list("pk", flat=True))).delete()
    if state == "reading":
        jobs.recompute_stale.defer(athlete_id=athlete.pk)


def progress_older(athlete: Athlete, why: str) -> None:
    """The stored answers said to be from before a ``change``, of last ``week``, or due for more than a day
    (``failing``)."""
    row = ProgressAnswers.objects.of(athlete).get()
    if why == "week":
        row.as_of -= timedelta(days=7)
        row.made_from = progress.made_from(athlete, row.as_of)
    else:
        row.made_from = "made-up"
    row.save()
    if why == "failing":
        ProgressDue.objects.update_or_create(athlete=athlete,
                                             defaults={"since": timezone.now() - timedelta(hours=26)})


def progress_pools(athlete: Athlete) -> None:
    """His swims of the last eight months said to be in another pool, and those of the last eight weeks in a
    third one. ``progress-files read`` reads their files again and puts it right."""
    today = timezone.now()
    for row in ActivityProgress.objects.of(athlete).filter(
            family="swim", activity__start_time__gte=today - timedelta(days=240)).select_related("activity"):
        pool = "50.00" if row.activity.start_time >= today - timedelta(days=56) else "33.33"
        for marker in row.data["markers"]:
            marker["group"] = f"{pool}|{marker['group'].split('|')[1]}"
        row.computed_at = today
        row.save()
    progress.refresh(athlete.pk)


def garmin_sync_as(athlete: Athlete, state: str) -> None:
    now = timezone.now()
    GarminSyncItem.objects.of(athlete).delete()
    if state == "none":
        GarminSync.objects.of(athlete).delete()
    else:
        ran = now if state == "justnow" else now - timedelta(minutes=10)
        row: dict[str, object] = {
            "enabled": True, "asked_at": None, "started_at": None, "last_run_at": ran, "last_ok_at": ran,
            "result": "ok", "next_at": now + timedelta(minutes=50), "hold_until": None, "failing_since": None,
            "counts": {"listed": 9, "came": 2, "had": 0, "unread": 0, "simple": 0, "failed": 0,
                       "outside": 0},
            "came_total": 14}
        if state == "running":
            row["started_at"] = now
        if state == "late":  # the worker is down: nothing began when it should have
            row |= {"last_run_at": now - timedelta(hours=4), "next_at": now - timedelta(hours=3)}
        if state == "cutoff":  # its worker was killed twice in a row
            row |= {"result": "internal_error", "failing_since": now - timedelta(hours=1), "counts": {},
                    "next_at": now + timedelta(hours=1)}
        if state == "refused":
            row |= {"result": "key_rejected", "failing_since": now - timedelta(days=2), "counts": {},
                    "hold_until": now + timedelta(hours=8), "next_at": now + timedelta(hours=8)}
        GarminSync.objects.of(athlete).update_or_create(athlete=athlete, defaults=row)
    if state == "missed":
        for number, (name, status, code) in enumerate((
                (MARKUP_NAME, "given_up", "not_found"), (LONG_NAME, "given_up", "network_error"),
                ("", "given_up", "not_the_workout"), ("", "retry", "service_unavailable"),
                ("", "no_file", "by_hand"), ("", "no_file", "no_samples"))):
            GarminSyncItem.objects.create(athlete=athlete, source_id=str(900 + number), name=name, status=status,
                                          code=code, tries=5, start_time=now - timedelta(days=number + 1))


def weight_facts(athlete: Athlete) -> dict[str, object]:
    found = weight.read(athlete)
    return {"today": found.today.isoformat(), "last_day": found.days[-1].isoformat(),
            "last": found.kilograms[-1], "typed": len(found.typed), "days": len(found.days),
            "lines": len(found.line_starts),
            "changes": [None if one is None else [one[0].isoformat(), round(one[1], 1)]
                        for one in (found.four_weeks, found.a_year)]}


def health_facts(athlete: Athlete) -> dict[str, object]:
    found = health_page.read(athlete, now=clock.now())
    return {"today": found.today.isoformat(), "total": found.now.total, "parts": found.now.parts_there,
            "points": {part.value: points for part, points in found.now.points.items()},
            "year_ago": [found.year_ago.total, found.year_ago.parts_there], "entries": len(found.entries),
            "nights": found.now.sleep.nights, "weeks": found.now.activity.weeks}


def health_old(athlete: Athlete) -> None:
    today = health_page.read(athlete, now=clock.now()).today
    for days_ago, value in (
            (760, health_values.blood_pressure(131, 84, True)),
            (400, health_values.cholesterol(CholesterolUnit.MG_DL, None, None, 151, False)),
            (380, health_values.blood_sugar(SugarUnit.MMOL_MOL, 37, False)),
            (370, health_values.smoking(Smoking.NEVER, None, None, True, today)),
            (366, health_values.food([n % 3 != 0 for n in range(16)]))):
        health.type_in(athlete, today - timedelta(days=days_ago), value)


def own_name(athlete: Athlete, activity_id: int, name: str) -> None:
    if not processing.edit_workout(athlete.pk, activity_id, name=name, sport_override="", rpe=None):
        raise SystemExit("no such workout")


def withings(athlete: Athlete, state: str) -> None:
    now = timezone.now()
    WithingsLink.objects.of(athlete).delete()
    if state in ("off", "kept"):
        return
    row = WithingsLink(athlete=athlete, mark="made-up", connected_at=now - timedelta(days=3),
                       last_run_at=now - timedelta(hours=2), last_ok_at=now - timedelta(hours=2),
                       next_at=now + timedelta(hours=4), result="ok",
                       counts={"new": 2, "changed": 1, "doubtful": 1, "nights_new": 1},
                       nights_until=now - timedelta(hours=2), nights_whole_at=now - timedelta(days=2))
    if state == "running":
        row.started_at = now
    elif state == "no-sleep":  # he left the second permission out when he signed in
        row.nights_refused_at, row.nights_until, row.nights_whole_at = now - timedelta(hours=2), None, None
    elif state == "no-nights":
        row.nights_result, row.nights_failing_since = "http_error", now - timedelta(days=2)
        row.counts = {"new": 1, "withings_status": 9999}
    elif state == "overdue":  # its job fails before the fetch begins: "ok" is all the row knows
        row.last_run_at = row.last_ok_at = now - timedelta(days=2)
        row.next_at = now - timedelta(days=2) + timedelta(hours=12)
    elif state in ("waiting", "refused"):
        row.result = {"waiting": "rate_limited", "refused": "token_rejected"}[state]
        row.hold_until = row.next_at
        row.counts = {"withings_status": {"waiting": 601, "refused": 401}[state]}
        row.last_ok_at = row.failing_since = now - timedelta(days=2)
    row.save()


def sleep_facts(athlete: Athlete) -> dict[str, object]:
    """What the page "Sleep" must show, from its own reader."""
    found = sleep_page.read(athlete, now=timezone.now())
    assert found.latest is not None
    assert found.latest.night is not None
    newest = sleep_page.month(athlete, found.months[0][0])
    return {"today": found.today.isoformat(), "last_day": found.latest.day.isoformat(),
            "asleep_s": found.latest.night.measured.asleep_s, "parts": found.latest.night.parts,
            "bars": {str(days): sum(one is not None for one in found.asleep_s[-days:]) for days in (30, 90)},
            "loads": sum(one is not None for one in found.load[-30:]),
            "months": [f"{month:%Y-%m}" for month, _ in found.months], "listed": len(newest),
            "naps": sum(len(one.sleep.naps) for one in newest), "nights": MatNight.objects.of(athlete).count(),
            "remark": _remark_facts(found.remark)}


def _remark_facts(found: sleep_page.Remark | None) -> dict[str, object] | None:
    return None if found is None else {
        "nights": found.unusual.nights, "hard_days": found.hard_days,
        "far": None if found.unusual.far is None else [one.sign.value for one in found.unusual.far]}


def night_facts(athlete: Athlete) -> dict[str, object]:
    """Days for a night's own view, the newest of each kind, and what must stand on the first."""
    slept = {one.day for one in sleep.read(athlete).days if one.night is not None}
    rows = {row.day: row for row in MachineNight.objects.of(athlete).filter(whole=True)}
    both = max(day for day, row in rows.items() if day in slept and 2 <= len(row.uses) <= 4
               and len({kind for kind, spans in row.events.items() if spans}) >= 2)
    row = rows[both]
    several = max((len(one.uses), day) for day, one in rows.items() if day in slept)[1]
    return {"both": both.isoformat(), "uses": len(row.uses), "use_s": row.use_s, "several": several.isoformat(),
            "events": sum(len(spans) for spans in row.events.values()),
            "kinds": sum(bool(spans) for spans in row.events.values()),
            "mat": max(slept - set(rows)).isoformat(), "machine": max(set(rows) - slept).isoformat(),
            "latest": max(rows).isoformat(), "both_listed": len(sleep_page.month(athlete, both.replace(day=1))),
            "machine_listed": sum(one.machine is not None
                                  for one in sleep_page.month(athlete, both.replace(day=1))),
            "machine_30": sum(one is not None for one in _machine_page(athlete).mask_s[-30:])}


def _machine_page(athlete: Athlete) -> sleep_page.Machine:
    found = sleep_page.read(athlete, now=timezone.now()).machine
    assert found is not None
    return found


def night_whole(athlete: Athlete, day: str) -> None:
    row = MachineNight.objects.of(athlete).get(day=day)
    row.whole = not row.whole
    row.save(update_fields=["whole"])


def aside(model: type[MatNight | MachineNight], athlete: Athlete, *, back: bool = False) -> None:
    """The nights given to another athlete (who has none), or taken back."""
    other, _ = Athlete.objects.get_or_create(email="aside@example.invalid")
    whose, to = (other, athlete) if back else (athlete, other)
    model.objects.of(whose).update(athlete=to)


def night_away(athlete: Athlete) -> list[list[object]]:
    """The rows of the newest night taken out, as they are stored: ``night-back`` puts them in again."""
    last = sleep_page.read(athlete, now=timezone.now()).latest
    assert last is not None
    rows = MatNight.objects.of(athlete).filter(ended_on__gte=last.day)
    taken: list[list[object]] = [[row.source_id, row.ended_on.isoformat(), bytes(row.sealed).hex()]
                                 for row in rows]
    rows.delete()
    return taken


def night_back(athlete: Athlete, rows: list[list[str]]) -> None:
    for number, ended_on, sealed in rows:
        MatNight.objects.create(athlete=athlete, source_id=number, ended_on=ended_on, sealed=bytes.fromhex(sealed))


def night_as(athlete: Athlete, how: str) -> dict[str, object]:
    """See the module's text. The last night becomes one time in bed, as long as it was."""
    found = sleep_page.read(athlete, now=timezone.now())
    assert found.latest is not None
    assert found.latest.night is not None
    night, usual, day = found.latest.night, found.usual, found.latest.day
    rows = night_away(athlete)
    odd = how == "odd"
    asleep = round(usual["asleep_s"].middle) - (4800 if odd else 0)
    measured = replace(
        night.measured, asleep_s=asleep, in_bed_s=asleep + 1500, awake_s=1500, deep_s=asleep // 5, rem_s=asleep // 5,
        light_s=asleep - 2 * (asleep // 5), heart_rate=round(usual["heart_rate"].middle + (6 if odd else 0), 1),
        breathing=round(usual["breathing"].middle, 1))
    with_ = sealing.sealer()
    assert with_ is not None
    number = int(str(rows[0][0]))
    MatNight.objects.create(
        athlete=athlete, source_id=number, ended_on=night.end.astimezone(UTC).date(),
        sealed=sealing.seal_night(with_, athlete.pk, Night(
            number, (night.end - timedelta(seconds=asleep + 1500)).astimezone(UTC), night.end.astimezone(UTC),
            "Europe/Budapest", 0, measured)))
    loads = MetricSnapshot.objects.of(athlete).filter(scope="all", key="load")
    before = list(loads.filter(date__in=[day - timedelta(days=n) for n in (1, 2)]).values_list("pk", "value"))
    if odd:
        most = max(loads.values_list("value", flat=True))
        for n, (pk, _) in enumerate(before, 1):
            loads.filter(pk=pk).update(value=most + n)
    return {"rows": rows, "loads": before, "number": number}


def night_as_before(athlete: Athlete, printed: dict[str, Any]) -> None:
    MatNight.objects.of(athlete).filter(source_id=printed["number"]).delete()
    night_back(athlete, printed["rows"])
    for pk, value in printed["loads"]:
        MetricSnapshot.objects.of(athlete).filter(pk=pk).update(value=value)


def nights_few(athlete: Athlete, count: int) -> None:
    other, _ = Athlete.objects.get_or_create(email="aside@example.invalid")
    nights = sleep.read(athlete).with_a_night
    MatNight.objects.of(athlete).filter(ended_on__lt=nights[-1 - count].day - timedelta(days=1)).update(athlete=other)


def night_spoil(athlete: Athlete) -> None:
    """The first night of the mat, as ``scale_spoil`` does it."""
    _spoil([MatNight.objects.of(athlete).earliest("ended_on", "source_id")])


def scale_spoil(athlete: Athlete, count: int) -> None:
    """The last byte of the first weights of the scale (0: all, and the mat's nights too): changed, and with a
    second call as it was."""
    rows = list(ScaleWeight.objects.of(athlete).order_by("source_id"))
    _spoil(rows[:count] if count else [*rows, *MatNight.objects.of(athlete)])


def _spoil(rows: Iterable[ScaleWeight | MatNight | HealthEntry]) -> None:
    for row in rows:
        sealed = bytes(row.sealed)
        row.sealed = sealed[:-1] + bytes([sealed[-1] ^ 1])
        row.save(update_fields=["sealed"])


def home_cards_as(athlete: Athlete, keys: list[str]) -> None:
    HomeCard.objects.of(athlete).delete()
    for key in keys:
        HomeCard.objects.create(athlete=athlete, key=key)
    HomeSnooze.objects.of(athlete).delete()


def home_idle(athlete: Athlete, sport: str) -> list[int]:
    ids = list(BestEffort.objects.of(athlete)
               .filter(family=sport, activity__start_time__gte=timezone.now() - timedelta(weeks=8))
               .values_list("activity_id", flat=True))
    BestEffort.objects.of(athlete).filter(activity_id__in=ids).update(family="other")
    return ids


def home_idle_over(athlete: Athlete, sport: str, ids: list[int]) -> None:
    BestEffort.objects.of(athlete).filter(activity_id__in=ids).update(family=sport)


def main(mode: str, email: str, *rest: str) -> None:
    athlete = _athlete(email)
    if mode == "setup":
        print(json.dumps(setup(athlete, date.fromisoformat(rest[0]), int(rest[1]))))
    elif mode == "lengths-swim":
        print(json.dumps(lengths_swim(athlete, date.fromisoformat(rest[0]), int(rest[1]))))
    elif mode == "suspect-swim":
        print(json.dumps(suspect_swim(athlete, date.fromisoformat(rest[0]), int(rest[1]))))
    elif mode == "noroute":
        noroute(athlete, int(rest[0]))
    elif mode == "unroute":
        unroute(athlete, int(rest[0]))
    elif mode == "work":
        work(athlete)
    elif mode == "reroute":
        reroute(athlete, int(rest[0]))
    elif mode == "pending":
        pending(athlete)
    elif mode == "stalled":
        stalled(athlete)
    elif mode == "clear":
        clear(athlete)
    elif mode == "fitness-pending":
        fitness_pending(athlete)
    elif mode == "outdated":
        outdated(athlete)
    elif mode == "current":
        current(athlete)
    elif mode == "records-outdated":
        records_outdated(athlete)
    elif mode == "records-current":
        records_current(athlete)
    elif mode == "heatmap-facts":
        print(json.dumps(heatmap_facts(athlete, date.fromisoformat(rest[0]), int(rest[1]), int(rest[2]),
                                       int(rest[3]))))
    elif mode == "heatmap-lastyear":
        print(json.dumps(heatmap_lastyear(athlete)))
    elif mode == "heatmap-restore":
        heatmap_restore(athlete, [int(value) for value in rest])
    elif mode == "explored-pending":
        explored_pending(athlete)
    elif mode == "heatmap-years":
        print(json.dumps(heatmap_years(athlete)))
    elif mode == "heatmap-years-restore":
        heatmap_years_restore(athlete, *([int(value) for value in part.split(",") if value] for part in rest))
    elif mode == "thresholds-bare":
        print(json.dumps(thresholds_bare(athlete)))
    elif mode == "thresholds-restore":
        thresholds_restore(athlete, json.loads(rest[0]))
    elif mode == "garmin-sync":
        garmin_sync_as(athlete, rest[0])
    elif mode == "resting-files":
        resting_files(athlete, rest[0])
    elif mode == "progress-files":
        progress_files(athlete, rest[0])
    elif mode == "progress-older":
        progress_older(athlete, rest[0])
    elif mode == "progress-pools":
        progress_pools(athlete)
    elif mode == "threshold-facts":
        print(json.dumps(threshold_facts(athlete)))
    elif mode == "weight-facts":
        print(json.dumps(weight_facts(athlete)))
    elif mode == "weight-gone":
        weight.remove_typed(athlete, weight.read(athlete).today)
    elif mode == "health-facts":
        print(json.dumps(health_facts(athlete)))
    elif mode == "health-gone":
        HealthEntry.objects.of(athlete).delete()
    elif mode == "health-old":
        health_old(athlete)
    elif mode == "health-spoil":
        _spoil(HealthEntry.objects.of(athlete))
    elif mode == "scale-spoil":
        scale_spoil(athlete, int(rest[0]))
    elif mode == "sleep-facts":
        print(json.dumps(sleep_facts(athlete)))
    elif mode == "night-facts":
        print(json.dumps(night_facts(athlete)))
    elif mode == "night-whole":
        night_whole(athlete, rest[0])
    elif mode == "mat-aside":
        aside(MatNight, athlete)
    elif mode == "machine-aside":
        aside(MachineNight, athlete)
    elif mode == "nights-back":
        aside(MatNight, athlete, back=True)
        aside(MachineNight, athlete, back=True)
    elif mode == "night-away":
        print(json.dumps(night_away(athlete)))
    elif mode == "night-back":
        night_back(athlete, json.loads(rest[0]))
    elif mode == "night-as":
        print(json.dumps(night_as(athlete, rest[0])))
    elif mode == "night-as-before":
        night_as_before(athlete, json.loads(rest[0]))
    elif mode == "nights-few":
        nights_few(athlete, int(rest[0]))
    elif mode == "night-spoil":
        night_spoil(athlete)
    elif mode == "home-cards":
        home_cards_as(athlete, [key for key in rest[0].split(",") if key != "-"])
    elif mode == "home-idle":
        print(json.dumps(home_idle(athlete, rest[0])))
    elif mode == "home-idle-over":
        home_idle_over(athlete, rest[0], [int(value) for value in rest[1].split(",")])
    elif mode == "name":
        own_name(athlete, int(rest[0]), rest[1])
    elif mode == "withings":
        withings(athlete, rest[0])
    else:
        raise SystemExit(f"unknown mode {mode}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], *sys.argv[3:])
