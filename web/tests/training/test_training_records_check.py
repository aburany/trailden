"""The check of the records (swim records fix, part 2): ``records_read.records_check``, the all-time swim
record holders that look wrong, with why, and the workouts he left out of the records. Worked out live from
the stored rows: the entries (``Achievement``), the holders' best efforts and their edits.

Made-up swims, stored and read through the real path (every value made up):

=====  ==========================  ======================  ============================================
swim   file                        distance from           holds (all-time), and why it is checked
=====  ==========================  ======================  ============================================
L1     40 lengths of 25 m, 20 s    its lengths (1000 m)    800 m and the 10-min pace: 25 % ahead of D2
D1     5 min at 1.6 m/s            the watch (720 m)       100, 200, 400 m and the short paces: 28 % ahead
D2     25 min at 1.0 m/s           the watch (1740 m)      1500 m (no second), the longest distance and time
=====  ==========================  ======================  ============================================

D1 and D2 are pool swims whose distance did not come from lengths (the 18 old files of 2016 to 2018): their
records that use the distance carry that reason (not D2's longest time); L1 is checked only for being far
ahead. L1 has no rest, so its race clock is its swim time. Two runs, one far ahead of the other: never checked
(swims only). The mixed pairs with rests, and a holder whose only record doesn't use the distance, have tests
of their own below.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from training_helpers import T0, days, run, run_jobs, store_all

from trailden_engine.testing.synth import Leg, Scenario, pool_lengths, to_fit
from trailden_web.core.models import Athlete
from trailden_web.training import locks, merge_store, processing, records_read
from trailden_web.training.codes import RECORDS_AS_THEY_ARE, RECORDS_FINE, RECORDS_LEFT_OUT
from trailden_web.training.models import Achievement, Activity, ActivitySource, BestEffort
from trailden_web.training.records_read import (
    REASON_FAR_AHEAD,
    REASON_WATCH_DISTANCE,
    compared_values,
    far_ahead,
    uses_distance,
)

WATCH, FAR = REASON_WATCH_DISTANCE, REASON_FAR_AHEAD


def old_swim(start: datetime, speed: float, seconds: int) -> bytes:
    """A pool swim of the old kind: no lengths, the watch's own distance; at one speed between two easy
    stretches of 2 minutes at 1 m/s."""
    parts = (Leg(120, 1.0), Leg(seconds, speed), Leg(120, 1.0))
    return to_fit(Scenario(parts, "swimming", "lap_swimming", start=start, origin=None,
                           start_altitude_m=None))


def lengths_swim(start: datetime, count: int = 40, *, rest_every: int = 0, rest_s: int = 0) -> bytes:
    """A pool swim worked out from its lengths: ``count`` lengths of 25 m in 20 s each (with a rest at the
    wall of ``rest_s`` after every ``rest_every``), as a real pool watch writes them (no distance in the
    records)."""
    parts = pool_lengths(count, 25.0, 20, rest_every=rest_every, rest_s=rest_s)
    return to_fit(Scenario(parts, "swimming", "lap_swimming", start=start, origin=None, start_altitude_m=None,
                           lengths=True, pool_length_m=25.0, device_distance=False, device_speed=False))


def stored(athlete: Athlete, *data: bytes) -> list[Activity]:
    _, outcomes = store_all(athlete, *data)
    run_jobs()
    links = ActivitySource.objects.of(athlete).select_related("activity")
    return [links.get(raw_file_id=outcome.raw_file_id).activity for outcome in outcomes]


def by_workout(check: records_read.RecordsCheck) -> dict[int, records_read.SuspectRecords]:
    return {suspect.activity_id: suspect for suspect in check.suspects}


def held(suspect: records_read.SuspectRecords,
         place: int = 1) -> dict[str, tuple[tuple[str, ...], float | None]]:
    """Each of its records of one all-time place (1: the record): its reasons, and the next best's value."""
    return {found.record.entry.effort: (found.reasons, found.next_value) for found in suspect.records
            if found.place == place}


def race_of_next(suspect: records_read.SuspectRecords, effort: str) -> float | None:
    """The next best's race clock of one record it holds."""
    (found,) = (one for one in suspect.records if one.record.entry.effort == effort)
    return found.next_race_s


@pytest.fixture
def season(athlete: Athlete) -> dict[str, Activity]:
    lengths, quick, long_ = stored(athlete, lengths_swim(T0), old_swim(T0 + days(1), 1.6, 300),
                                   old_swim(T0 + days(2), 1.0, 1500))
    slow_run, fast_run = stored(athlete, run(T0 + days(3)),
                                to_fit(Scenario((Leg(1200, 4.0, 160),), "running", start=T0 + days(4),
                                                origin=(46.2, 14.1))))
    return {"L1": lengths, "D1": quick, "D2": long_, "run": slow_run, "fast_run": fast_run}


@pytest.mark.django_db
def test_the_holders_that_look_wrong_and_why(athlete: Athlete, season: dict[str, Activity]) -> None:
    check = records_read.records_check(athlete)
    assert check.freshness.up_to_date
    assert check.left_out == ()
    found = by_workout(check)
    assert set(found) == {season["L1"].pk, season["D1"].pk, season["D2"].pk}  # swims only: no run
    assert [suspect.activity_id for suspect in check.suspects] == [  # newest first
        season["D2"].pk, season["D1"].pk, season["L1"].pk]
    lengths, quick, long_ = (found[season[name].pk] for name in ("L1", "D1", "D2"))
    # L1 against D2: a mixed pair (lengths and the watch), on L1's race clock: no rest in it (its swim time).
    assert lengths.reasons == (FAR,)
    assert held(lengths) == {"distance:800m": ((FAR,), pytest.approx(800.0, abs=1.0)),
                             "duration:swim_speed:600": ((FAR,), pytest.approx(1.0, abs=0.01))}
    assert quick.reasons == (WATCH, FAR)
    assert held(quick)["distance:100m"] == ((WATCH, FAR), pytest.approx(80.0, abs=0.5))  # L1's 100 m
    assert race_of_next(quick, "distance:100m") == pytest.approx(80.0, abs=0.5)  # its race clock, the same
    assert held(quick)["distance:400m"] == ((WATCH, FAR), pytest.approx(320.0, abs=0.5))
    assert all(reasons == (WATCH, FAR) for reasons, _ in held(quick).values())  # times and paces, far ahead
    # Its 3rd place on the longest distance (behind D2 and L1) uses the distance: listed, with no next best.
    assert held(quick, 3)["longest:distance"] == ((WATCH,), None)
    assert long_.reasons == (WATCH,)
    assert held(long_)["distance:1500m"] == ((WATCH,), None)  # no second: not far ahead of anything
    distance, second = held(long_)["longest:distance"]
    assert (distance, second is not None) == ((WATCH,), True)  # one long swim is no error: never far ahead
    # Its longest time doesn't use the distance: no reason (the workout is listed for the others).
    moving, second = held(long_)["longest:moving_time"]
    assert (moving, second is not None) == ((), True)
    # D2 is 3rd on the 100 m (its watch's distance): listed for that place too; its 3rd on a pace too.
    assert held(long_, 3)["distance:100m"] == ((WATCH,), None)
    # Each one's records: its all-time entries of rank 1 (every one), and of rank 2 and 3 with a reason (the
    # watch's distance: the places the records page shows), in the page's order.
    for suspect in check.suspects:
        entries = [found.record.entry for found in suspect.records]
        assert all(found.place == found.record.entry.rank_now for found in suspect.records)
        assert all(found.reasons == (WATCH,) and found.next_value is None
                   for found in suspect.records if found.place > 1)
        assert all(entry.period == "all" and entry.family == "swim" for entry in entries)
        assert [entry.effort for entry in entries] == sorted(
            (entry.effort for entry in entries), key=lambda effort: records_read.effort_order("swim", effort))
        assert (suspect.family, suspect.start, suspect.day) == ("swim", entries[0].start, entries[0].day)


@pytest.mark.django_db
def test_fine_takes_one_off_left_out_lists_it_and_the_next_holder_is_checked(
        athlete: Athlete, season: dict[str, Activity]) -> None:
    """"It's fine": off the list at once, a record still. "Leave out": off the list at once (the records wait
    for their job: pending) and in the left-out list; once worked out, the next holders are checked the same
    way (L1 holds D2's longest now, and its 800 m has no second any more: not far ahead). Taken back, both
    return."""
    lengths, quick, long_ = (season[name] for name in ("L1", "D1", "D2"))
    processing.set_records_choice(athlete.pk, quick.pk, RECORDS_FINE)
    check = records_read.records_check(athlete)
    assert set(by_workout(check)) == {lengths.pk, long_.pk}
    assert check.freshness.up_to_date  # "fine" changes no record
    processing.set_records_choice(athlete.pk, long_.pk, RECORDS_LEFT_OUT)
    processing.set_records_choice(athlete.pk, season["run"].pk, RECORDS_LEFT_OUT)  # any sport, from its page
    check = records_read.records_check(athlete)
    assert check.freshness.pending
    assert set(by_workout(check)) == {lengths.pk}
    assert [(out.activity_id, out.family) for out in check.left_out] == [
        (season["run"].pk, "run"), (long_.pk, "swim")]  # newest first
    run_jobs()
    check = records_read.records_check(athlete)
    assert check.freshness.up_to_date
    assert check.suspects == ()
    assert {e.entry.effort for e in records_read.activity_entries(athlete, lengths.pk).records
            if e.entry.period == "all" and e.entry.rank_now == 1} >= {"longest:distance", "distance:800m"}
    processing.set_records_choice(athlete.pk, quick.pk, RECORDS_AS_THEY_ARE)
    processing.set_records_choice(athlete.pk, long_.pk, RECORDS_AS_THEY_ARE)
    run_jobs()
    check = records_read.records_check(athlete)
    assert set(by_workout(check)) == {lengths.pk, quick.pk, long_.pk}
    assert [out.activity_id for out in check.left_out] == [season["run"].pk]


@pytest.mark.django_db
def test_a_holder_without_its_best_efforts_is_checked_for_being_far_ahead_only(
        athlete: Athlete, season: dict[str, Activity]) -> None:
    """While its best efforts wait to be worked out again (a version recompute), the entries still name it:
    no reason from its row, and its kind (lengths or the watch) is not known, so its distance times give no
    verdict; its paces (counted the same way for both kinds) still say how far ahead it is."""
    BestEffort.objects.of(athlete).filter(activity=season["D1"]).update(data={"broken": True})
    BestEffort.objects.of(athlete).filter(activity=season["D2"]).delete()  # marks the records: pending
    found = by_workout(records_read.records_check(athlete))
    assert found[season["D1"].pk].reasons == (FAR,)
    assert held(found[season["D1"].pk])["distance:100m"][0] == ()
    assert held(found[season["D1"].pk])["duration:swim_speed:60"][0] == (FAR,)
    assert season["D2"].pk not in found  # holds nothing that is far ahead


# --- a lengths swim and a watch swim: like with like -------------------------------------------------------


@pytest.mark.django_db
def test_a_lengths_swim_and_a_watch_swim_compare_on_the_race_clock(athlete: Athlete) -> None:
    """R (16 lengths of 25 m in 20 s, 40 s at the wall after every 4) holds the 100, 200 and 400 m by its swim
    time (80, 160 and 320 s: the rests out) against W (the watch's distance, 1.1 m/s: 90.9, 181.8 and 363.6 s,
    whatever rests its file has in). On swim time all three are 13.6 % ahead; on R's race clock (80, 200 and
    440 s: the rests in, as W's are) only the 100 m is, which has no rest in it. A pace over a duration counts
    the rests the same way for both (a second at the wall is 0 m/s on the wall clock): compared as stored."""
    rests, watch = stored(athlete, lengths_swim(T0, 16, rest_every=4, rest_s=40),
                          old_swim(T0 + days(1), 1.1, 600))
    assert far_ahead("distance:400m", 320.0, 363.6)  # what swim time against W's time would have said
    found = by_workout(records_read.records_check(athlete))
    record = found[rests.pk]
    assert record.reasons == (FAR,)
    assert held(record)["distance:100m"] == ((FAR,), pytest.approx(90.9, abs=0.1))
    assert held(record)["distance:200m"] == ((), pytest.approx(181.8, abs=0.1))
    assert held(record)["distance:400m"] == ((), pytest.approx(363.6, abs=0.1))
    assert race_of_next(record, "distance:400m") is None  # W has no race clock
    stored_race = {code: clocks for code, *clocks in (
        (e["code"], e["value"], e.get("race_s")) for e in BestEffort.objects.of(athlete).get(activity=rests)
        .data["efforts"])}
    assert stored_race["distance:400m"] == [pytest.approx(320.0), pytest.approx(440.0)]
    # The curves: R's 3 min pace has a rest at 0 in it (140 s of lengths at 1.25 m/s over 180 s), as the
    # watch's speed is 0 at the wall. W is 13 % ahead there, compared as stored: listed for it.
    assert stored_race["duration:swim_speed:180"][0] == pytest.approx(140 * 1.25 / 180, abs=0.01)
    assert held(found[watch.pk])["duration:swim_speed:180"] == ((WATCH, FAR), pytest.approx(0.97, abs=0.01))


@pytest.mark.django_db
def test_a_watch_swim_ahead_of_a_lengths_swim_on_its_race_clock(athlete: Athlete) -> None:
    """F (the watch's distance, 1.29 m/s: 400 m in 310 s) against R's 400 m (320 s on swim time, 440 s on its
    race clock): only 3 % ahead of R's swim time, 42 % ahead of its race clock, like with like: far ahead. Its
    100 m (77.5 s against R's 80 s, no rest in it on either clock) is not."""
    rests, quick = stored(athlete, lengths_swim(T0, 16, rest_every=4, rest_s=40),
                          old_swim(T0 + days(1), 1.29, 330))
    record = by_workout(records_read.records_check(athlete))[quick.pk]
    assert held(record)["distance:400m"] == ((WATCH, FAR), pytest.approx(320.0, abs=0.1))
    assert race_of_next(record, "distance:400m") == pytest.approx(440.0, abs=0.1)
    assert held(record)["distance:100m"] == ((WATCH,), pytest.approx(80.0, abs=0.1))
    assert rests.pk not in by_workout(records_read.records_check(athlete))


@pytest.mark.django_db
def test_a_lengths_swim_without_a_race_clock_gives_no_verdict_against_a_watch_swim(athlete: Athlete) -> None:
    """A file whose lengths can't be laid on the clock has no race clock: against a watch swim its distance
    time gives no verdict (not far ahead); against another lengths swim it is compared on swim time."""
    rests, _ = stored(athlete, lengths_swim(T0, 16, rest_every=4, rest_s=40),
                      old_swim(T0 + days(1), 1.1, 600))
    Achievement.objects.of(athlete).filter(activity=rests, period="all").update(race_s=None)
    record = by_workout(records_read.records_check(athlete))[rests.pk]
    assert held(record)["distance:100m"] == ((), pytest.approx(90.9, abs=0.1))


@pytest.mark.django_db
def test_the_watchs_distance_counts_only_for_records_that_use_it(athlete: Athlete) -> None:
    """W2 (the watch's distance, slow and long: 29 min) holds only the longest time; L (80 lengths, 27 min)
    holds everything else, W2 second. A longest time doesn't use the distance: no reason there. W2 is listed
    for its second places, which do."""
    lengths, slow = stored(athlete, lengths_swim(T0, 80), old_swim(T0 + days(1), 0.4, 1500))
    holders = {e.entry.effort for e in records_read.activity_entries(athlete, slow.pk).records
               if e.entry.period == "all" and e.entry.rank_now == 1}
    assert holders == {"longest:moving_time"}
    found = by_workout(records_read.records_check(athlete))
    assert held(found[slow.pk]) == {"longest:moving_time": ((), pytest.approx(1600.0, abs=1.0))}
    assert held(found[slow.pk], 2)["distance:100m"] == ((WATCH,), None)
    assert "longest:moving_time" not in held(found[slow.pk], 2)
    assert lengths.pk in found  # far ahead of W2's paces


# --- places 2 and 3 (the records page's best three) --------------------------------------------------------


def lengths_at(start: datetime, count: int, seconds: int) -> bytes:
    """``count`` lengths of 25 m in ``seconds`` each, no rest, worked out from the lengths."""
    return to_fit(Scenario(pool_lengths(count, 25.0, seconds), "swimming", "lap_swimming", start=start,
                           origin=None, start_altitude_m=None, lengths=True, pool_length_m=25.0,
                           device_distance=False, device_speed=False))


@pytest.mark.django_db
def test_a_watch_swim_in_second_place_is_listed_so_the_holder_is_then_checked(
        athlete: Athlete) -> None:
    """The review's hidden holder: G, a lengths swim too fast to be real (25 m in 15 s), holds the times; W,
    an old watch swim just behind it (6.7 %), is second and holds nothing; R is the real field (25 m in 18 s).
    G against W is not far ahead, so G is not listed; W is, for its second places (the watch's distance). Once
    W is left out, G is compared with R: 20 % ahead, listed."""
    g, w, r = stored(athlete, lengths_at(T0, 20, 15), old_swim(T0 + days(1), 1.5625, 320),
                     lengths_at(T0 + days(2), 80, 18))
    found = by_workout(records_read.records_check(athlete))
    assert g.pk not in found
    assert r.pk not in found
    assert found[w.pk].reasons == (WATCH,)
    assert {effort for effort, (reasons, _) in held(found[w.pk], 2).items()} >= {
        "distance:100m", "distance:200m", "distance:400m"}
    assert held(found[w.pk]) == {}  # it holds no record
    processing.set_records_choice(athlete.pk, w.pk, RECORDS_LEFT_OUT)
    run_jobs()
    found = by_workout(records_read.records_check(athlete))
    assert found[g.pk].reasons == (FAR,)
    assert held(found[g.pk])["distance:100m"] == ((FAR,), pytest.approx(72.0, abs=0.1))  # R's
    assert held(found[g.pk])["distance:400m"] == ((FAR,), pytest.approx(288.0, abs=0.1))


# --- a holder deleted by the merge, while the records wait for their job ------------------------------------


@pytest.mark.django_db
def test_the_check_answers_while_a_deleted_holder_waits_for_the_records_job(athlete: Athlete) -> None:
    """The merge's ``absorb`` deletes the emptied row; its entries keep their key with no workout until the
    records job retires them, so a list has its second and no holder. The check answers (pending): the slow
    swim, second there, is listed for its second places; once worked out, it holds them."""
    fast, slow = stored(athlete, old_swim(T0, 1.6, 300), old_swim(T0 + days(1), 1.2, 300))
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        merge_store.absorb(athlete.pk, slow.pk, fast.pk)
    assert Achievement.objects.of(athlete).filter(period="all", rank_now=1, activity__isnull=True).exists()
    check = records_read.records_check(athlete)
    assert check.freshness.pending
    assert held(by_workout(check)[slow.pk], 2)["distance:100m"] == ((WATCH,), None)
    run_jobs()
    check = records_read.records_check(athlete)
    assert check.freshness.up_to_date
    assert held(by_workout(check)[slow.pk])["distance:100m"] == ((WATCH,), None)  # no second left


@pytest.mark.django_db
def test_the_check_answers_while_a_deleted_second_waits_for_the_records_job(athlete: Athlete) -> None:
    """The mirror case: the deleted row was the second. The holder has no next best until the job has run."""
    fast, slow = stored(athlete, old_swim(T0, 1.6, 300), old_swim(T0 + days(1), 1.2, 300))
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        merge_store.absorb(athlete.pk, fast.pk, slow.pk)
    check = records_read.records_check(athlete)
    assert check.freshness.pending
    assert [s.activity_id for s in check.suspects] == [fast.pk]
    assert held(check.suspects[0])["distance:100m"] == ((WATCH,), None)


@pytest.mark.parametrize(("effort", "uses"), [
    ("distance:100m", True), ("duration:swim_speed:60", True), ("duration:grade_adjusted_speed:600", True),
    ("longest:distance", True), ("longest:moving_time", False), ("most:climb", False),
    ("duration:power:1200", False),
])
def test_which_records_use_the_distance(effort: str, uses: bool) -> None:
    assert uses_distance(effort) is uses


@pytest.mark.parametrize(("holder", "second", "values"), [
    # (lengths?, value, race clock) of the holder and of the second -> the two compared, None: no verdict
    ((True, 320.0, 440.0), (True, 400.0, 500.0), (320.0, 400.0)),  # both lengths: swim time
    ((False, 300.0, None), (False, 360.0, None), (300.0, 360.0)),  # both the watch's
    ((True, 320.0, 440.0), (False, 363.6, None), (440.0, 363.6)),  # the holder's race clock
    ((False, 310.0, None), (True, 320.0, 440.0), (310.0, 440.0)),  # the second's race clock
    ((True, 320.0, None), (False, 363.6, None), None),  # no race clock: no verdict
    ((False, 310.0, None), (True, 320.0, None), None),
    ((None, 310.0, None), (True, 320.0, 440.0), None),  # a kind not known: no verdict
    ((False, 310.0, None), (None, 320.0, None), None),
])
def test_a_distance_time_is_compared_like_with_like(
        holder: tuple[bool | None, float, float | None], second: tuple[bool | None, float, float | None],
        values: tuple[float, float] | None) -> None:
    assert compared_values(holder, second) == values


@pytest.mark.django_db
def test_the_check_reads_the_same_few_rows_however_many_holders(athlete: Athlete,
                                                                season: dict[str, Activity]) -> None:
    with CaptureQueriesContext(connection) as few:
        records_read.records_check(athlete)
    stored(athlete, *(old_swim(T0 + days(10 + i), 1.6 + 0.1 * i, 300 + 60 * i) for i in range(3)))
    with CaptureQueriesContext(connection) as more:
        records_read.records_check(athlete)
    assert len(more.captured_queries) == len(few.captured_queries) <= 6


@pytest.mark.django_db
def test_the_check_is_one_athletes(athlete: Athlete, other_athlete: Athlete,
                                   season: dict[str, Activity]) -> None:
    processing.set_records_choice(athlete.pk, season["D2"].pk, RECORDS_LEFT_OUT)
    check = records_read.records_check(other_athlete)
    assert (check.suspects, check.left_out) == ((), ())


@pytest.mark.parametrize(("effort", "value", "second", "ahead"), [
    ("distance:100m", 60.0, 66.0, True),  # a time: 10 % faster
    ("distance:100m", 60.0, 65.9, False),
    ("distance:100m", 60.0, None, False),  # no second
    ("duration:swim_speed:60", 1.1, 1.0, True),  # a speed: 10 % faster
    ("duration:swim_speed:60", 1.099, 1.0, False),
    ("duration:grade_adjusted_speed:600", 4.4, 4.0, True),  # a run's pace (other sports: later)
    ("duration:power:1200", 300.0, 200.0, False),  # power is not a speed
    ("longest:distance", 5000.0, 1000.0, False),  # one long swim is no error
    ("longest:moving_time", 7200.0, 600.0, False),
    ("most:climb", 900.0, 100.0, False),
])
def test_far_ahead_is_ten_percent_faster_than_the_second_on_a_speed(
        effort: str, value: float, second: float | None, ahead: bool) -> None:
    assert far_ahead(effort, value, second) is ahead


def test_a_swim_with_a_cut_stretch_holds_no_record() -> None:
    """Why there is no third reason, "a stretch was cut as impossible" (NOTES of part 2): a swim whose stretch
    was cut sets no record, so it is never a holder to check. If the engine ever lets it hold one, this fails:
    the reason is worth adding then."""
    from datetime import UTC
    from zoneinfo import ZoneInfo

    from trailden_engine.load.curves import PACE_EXCLUDED_CLIMB, PACE_EXCLUDED_IMPLAUSIBLE
    from trailden_engine.records import ActivityEfforts, Effort, EffortSettings, HistoryItem, records_of
    from trailden_engine.records.efforts import DEFAULT_DURATION_CHANNELS
    from trailden_engine.version import ENGINE_VERSION

    assert DEFAULT_DURATION_CHANNELS["swim"] == "swim_speed"  # a swim has no power effort
    for indoor in (True, False):
        for cut in (PACE_EXCLUDED_IMPLAUSIBLE, PACE_EXCLUDED_CLIMB):
            swim = ActivityEfforts(
                start=datetime(2017, 5, 1, 7, tzinfo=UTC), utc_offset_min=None, family="swim", indoor=indoor,
                cut=cut, gpx_altitude=False, distance_source="device", distance_m=2000.0, moving_s=2400,
                climb_m=5.0,
                efforts=(Effort("distance:100m", 60.0, 10.0), Effort("duration:swim_speed:60", 1.7, 10.0)),
                engine_version=ENGINE_VERSION, settings_version=EffortSettings().version())
            assert records_of([HistoryItem(1, swim)], ZoneInfo("Europe/Budapest")) == ()
