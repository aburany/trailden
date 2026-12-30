"""Stage B of the records: ranks at the time and now, all-time and per year, who may set a record, and keys.

Stage B reads stored stage-A results alone, so the histories here are plain records written by hand
(``records_helpers.made``). Every expected rank is worked out by hand in the test.
"""

from __future__ import annotations

import json
import random
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from records_helpers import GAS_5MIN, K1, K5, POWER_5MIN, item, made, on_day, refused, stored

import trailden_engine.records as records_package
from trailden_engine.records import (
    EFFORT_LONGEST_DISTANCE,
    EFFORT_LONGEST_TIME,
    EFFORT_MOST_CLIMB,
    PERIOD_ALL,
    HistoryItem,
    RecordEntry,
    RecordSettings,
    efforts_of,
    ranked_efforts,
    record_key,
    records_of,
    year_period,
)
from trailden_engine.testing.arrays import blocks, make_activity
from trailden_engine.version import ENGINE_VERSION

BUDAPEST = ZoneInfo("Europe/Budapest")
Y2026 = "year:2026"


def ranks(entries: tuple[RecordEntry, ...], effort: str, period: str = PERIOD_ALL,
          family: str = "run") -> dict[int, tuple[int, int]]:
    """By activity: (rank at the time, rank now) in one list."""
    return {e.ref: (e.rank_at_time, e.rank_now) for e in entries
            if (e.effort, e.period, e.family) == (effort, period, family)}


def kilometres(*times: float) -> list[HistoryItem]:
    """Runs on days 0, 1, 2 ... (refs 1, 2, 3 ...) with these best kilometres."""
    return [item(i + 1, made(on_day(i), "run", {K1: t})) for i, t in enumerate(times)]


# ================================================================ ranks


def test_the_rank_at_the_time_of_better_worse_and_equal_efforts() -> None:
    # In date order: 5:00, then faster (4:50), then slower (4:55), then 4:50 again, then 4:49.6 (4:50 to
    # the second), then 4:49.4 (4:49), then 5:10.
    history = kilometres(300.0, 290.0, 295.0, 290.0, 289.6, 289.4, 310.0)
    entries = records_of(history, UTC)
    assert ranks(entries, K1) == {
        1: (1, 6),  # the first is the best so far; today five are faster
        2: (1, 2),  # faster: a record
        3: (2, 5),  # slower than the 4:50: second best so far
        4: (2, 3),  # equal to the record: not a new record; the earlier one stays ahead
        5: (3, 4),  # 4:49.6 is 4:50 to the second: behind both
        6: (1, 1),  # 4:49: the record
    }  # the 5:10 was the 7th best when it was run: no entry
    assert ranks(entries, K1, Y2026) == ranks(entries, K1)  # all in one year: the same list
    by_ref = {e.ref: e for e in entries if (e.effort, e.period) == (K1, PERIOD_ALL)}
    assert [by_ref[r].score for r in (1, 2, 3, 4, 5, 6)] == [300, 290, 295, 290, 290, 289]  # whole seconds
    assert by_ref[5].value == 289.6  # as measured
    assert by_ref[5].day == date(2026, 1, 9)
    assert by_ref[5].start == on_day(4)
    # Only the best so far: three entries.
    only_first = records_of(history, UTC, RecordSettings(max_rank=1))
    assert ranks(only_first, K1) == {1: (1, 6), 2: (1, 2), 6: (1, 1)}
    assert RecordSettings(max_rank=1).version() != RecordSettings().version()
    assert {e.settings_version for e in entries} == {RecordSettings().version()}
    assert {e.engine_version for e in entries} == {ENGINE_VERSION}


def test_for_power_and_speed_more_is_better_and_values_are_compared_as_shown() -> None:
    rides = [item(i + 1, made(on_day(i), "ride", {POWER_5MIN: watts}))
             for i, watts in enumerate((250.0, 260.0, 255.4, 259.5, 259.4))]
    entries = records_of(rides, UTC)
    assert ranks(entries, POWER_5MIN, family="ride") == {
        1: (1, 5),
        2: (1, 1),  # 260 W
        3: (2, 4),  # 255 W
        4: (2, 2),  # 259.5 W is 260 W as shown: equal, and the earlier one stays ahead
        5: (3, 3),  # 259.4 W is 259 W
    }
    runs = [item(i + 1, made(on_day(i), "run", {GAS_5MIN: speed}))
            for i, speed in enumerate((4.00, 4.004, 4.006))]
    assert ranks(records_of(runs, UTC), GAS_5MIN) == {
        1: (1, 2),  # 4.00 m/s
        2: (2, 3),  # 4.004 is 4.00 in hundredths: equal, behind the first
        3: (1, 1),  # 4.006 is 4.01
    }


def test_longest_and_most_climbing_and_each_family_has_its_own_lists() -> None:
    history = [
        item(1, made(on_day(0), "run", distance_m=10_000.0, moving_s=3000, climb_m=100.0)),
        item(2, made(on_day(1), "ride", distance_m=80_000.0, moving_s=10_000, climb_m=900.0)),
        item(3, made(on_day(2), "run", distance_m=21_100.0, moving_s=6600, climb_m=80.0)),
        item(4, made(on_day(3), "run", distance_m=15_000.0, moving_s=7000, climb_m=None)),
        item(5, made(on_day(4), "strength", distance_m=None, moving_s=2400, climb_m=None)),
    ]
    entries = records_of(history, UTC)
    assert ranks(entries, EFFORT_LONGEST_DISTANCE) == {1: (1, 3), 3: (1, 1), 4: (2, 2)}
    assert ranks(entries, EFFORT_LONGEST_TIME) == {1: (1, 3), 3: (1, 2), 4: (1, 1)}
    assert ranks(entries, EFFORT_MOST_CLIMB) == {1: (1, 1), 3: (2, 2)}  # no altitude: not in the list
    # the ride is not compared with the runs
    assert ranks(entries, EFFORT_LONGEST_DISTANCE, family="ride") == {2: (1, 1)}
    assert ranks(entries, EFFORT_MOST_CLIMB, family="ride") == {2: (1, 1)}
    # a strength session has a time, and nothing else
    assert {e.effort for e in entries if e.family == "strength"} == {EFFORT_LONGEST_TIME}


# ================================================================ who may set a record


def test_a_marked_activity_sets_no_record_except_by_its_power() -> None:
    for mark in ("implausible_speed", "implausible_climb"):
        marked = made(on_day(0), "ride", {"distance:10k": 600.0, POWER_5MIN: 300.0}, cut=mark)
        assert [code for code, _, _ in ranked_efforts(marked)] == [POWER_5MIN]
    run = made(on_day(0), "run", {K1: 200.0, GAS_5MIN: 6.0}, cut="implausible_speed")
    assert list(ranked_efforts(run)) == []


def test_indoor_distance_is_no_record_but_time_power_and_a_pool_are() -> None:
    trainer = made(on_day(0), "ride", {"distance:10k": 700.0, POWER_5MIN: 320.0}, indoor=True, climb_m=400.0)
    assert [code for code, _, _ in ranked_efforts(trainer)] == [POWER_5MIN, EFFORT_LONGEST_TIME]
    treadmill = made(on_day(0), "run", {K1: 240.0}, indoor=True, climb_m=None)
    assert [code for code, _, _ in ranked_efforts(treadmill)] == [EFFORT_LONGEST_TIME]
    pool = made(on_day(0), "swim", {"distance:100m": 95.0, "duration:swim_speed:300": 1.1}, indoor=True,
                distance_m=2000.0, climb_m=None)
    assert [code for code, _, _ in ranked_efforts(pool)] == [
        "distance:100m", "duration:swim_speed:300", EFFORT_LONGEST_DISTANCE, EFFORT_LONGEST_TIME]
    # grade-adjusted speed from GPS height reads fast: not a record; the distances of that run are
    gpx = made(on_day(0), "run", {K1: 280.0, GAS_5MIN: 4.2}, gpx_altitude=True)
    assert [code for code, _, _ in ranked_efforts(gpx)][:1] == [K1]
    assert GAS_5MIN not in [code for code, _, _ in ranked_efforts(gpx)]


def test_a_car_drive_cannot_set_a_record_from_streams_to_ranks() -> None:
    pace = 1000 / 300
    honest = make_activity(sport="running", speed=np.full(1800, pace), start=on_day(0))
    # a later run of the same pace, with a drive after it whose slow part (8 m/s) survives the cut
    drive = make_activity(sport="running", start=on_day(1),
                          speed=blocks([(1800, pace), (300, 20.0), (120, 8.0), (300, 20.0)]))
    clean_drive = make_activity(sport="running", start=on_day(2), speed=blocks([(1800, pace), (600, 20.0)]))
    treadmill = make_activity(sport="running", sub_sport="treadmill", has_gps=False, start=on_day(3),
                              speed=np.full(1800, 1000 / 200))  # a belt that reads 3:20 /km
    history = [item(i + 1, stored(efforts_of(a)))
               for i, a in enumerate((honest, drive, clean_drive, treadmill))]
    drive_efforts = history[1].efforts.effort("distance:400m")
    assert drive_efforts is not None
    assert drive_efforts.value == pytest.approx(50.0, abs=1e-6)  # measured in the car, and marked
    entries = records_of(history, UTC)
    for effort in ("distance:400m", K1, "distance:1mile", K5, EFFORT_LONGEST_DISTANCE):
        assert ranks(entries, effort) == {1: (1, 1)}, effort  # the honest run alone
    assert {e.ref for e in entries} == {1, 4}
    assert {e.effort for e in entries if e.ref == 4} == {EFFORT_LONGEST_TIME}


# ================================================================ years


def test_a_year_is_the_year_of_the_local_day() -> None:
    new_year = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)
    history = [
        item(1, made(datetime(2026, 5, 1, 8, tzinfo=UTC), "run", {K1: 300.0})),
        # 23:30 UTC on 31 December, on a watch at UTC+1: 00:30 on 1 January. It counts in 2027.
        item(2, made(new_year, "run", {K1: 310.0}, offset_min=60)),
        item(3, made(datetime(2027, 3, 1, 8, tzinfo=UTC), "run", {K1: 305.0})),
    ]
    entries = records_of(history, UTC)
    assert ranks(entries, K1) == {1: (1, 1), 2: (2, 3), 3: (2, 2)}
    assert ranks(entries, K1, "year:2026") == {1: (1, 1)}
    assert ranks(entries, K1, "year:2027") == {2: (1, 2), 3: (1, 1)}  # the first of its year: a year's best
    by = {(e.ref, e.period): e for e in entries if e.effort == K1}
    assert by[(2, "year:2027")].day == date(2027, 1, 1)
    assert by[(2, "year:2027")].start == new_year
    # With no offset in the file the home zone decides: UTC keeps it in 2026, Budapest (UTC+1) does not.
    bare = [history[0], item(2, made(new_year, "run", {K1: 310.0})), history[2]]
    assert ranks(records_of(bare, UTC), K1, "year:2026") == {1: (1, 1), 2: (2, 2)}
    assert ranks(records_of(bare, BUDAPEST), K1, "year:2027") == {2: (1, 2), 3: (1, 1)}
    assert year_period(2027) == "year:2027"


# ================================================================ keys


def test_the_same_history_gives_the_same_keys_in_any_order_and_with_any_refs() -> None:
    rng = random.Random(3)  # noqa: S311 (made-up test data, not a secret)
    history = [item(i + 1, made(on_day(i * 3, hour=rng.randrange(24)), rng.choice(["run", "ride"]),
                                {K1: rng.uniform(200.0, 400.0), K5: rng.uniform(1100.0, 2000.0)},
                                distance_m=rng.uniform(5e3, 5e4), moving_s=rng.randrange(1200, 9000),
                                climb_m=rng.uniform(0.0, 900.0)))
               for i in range(300)]
    entries = records_of(history, BUDAPEST)
    assert len({e.key for e in entries}) == len(entries) > 100  # one key per entry
    assert all(len(e.key) == 32 and set(e.key) <= set("0123456789abcdef") for e in entries)
    assert records_of(history, BUDAPEST) == entries  # a recompute
    shuffled = history[:]
    rng.shuffle(shuffled)
    assert records_of(shuffled, BUDAPEST) == entries  # the order given in does not matter
    # Other row ids (another athlete, a database loaded again): the same keys and ranks.
    renumbered = [item(i.ref + 5000, i.efforts) for i in history]
    again = records_of(renumbered, BUDAPEST)
    assert [(e.key, e.rank_at_time, e.rank_now) for e in again] == [
        (e.key, e.rank_at_time, e.rank_now) for e in entries]
    # A key is made of the family, the effort, the period and the start second: nothing else.
    first = entries[0]
    assert first.key == record_key(first.family, first.effort, first.period, int(first.start.timestamp()))
    assert first.key != record_key(first.family, first.effort, first.period, int(first.start.timestamp()), 1)


def test_the_recipe_of_a_key_is_pinned() -> None:
    """Stored keys must outlive every recompute and every release. These two were worked out outside the
    engine: the first 32 hex digits of the SHA-256 of the text in the comment."""
    monday = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
    assert int(monday.timestamp()) == 1_767_600_000
    # trailden-record|1|run|distance:1k|all|1767600000|0
    assert record_key("run", K1, PERIOD_ALL, 1_767_600_000) == "1959f76de0c66a3317d9af1542236fd3"
    # trailden-record|1|ride|duration:power:300|year:2026|1767600000|1
    assert record_key("ride", POWER_5MIN, Y2026, 1_767_600_000, 1) == "b307a6cc81bc8a4add79842caf575a18"
    entry = next(e for e in records_of([item(1, made(monday, "run", {K1: 300.0}))], UTC)
                 if (e.effort, e.period) == (K1, PERIOD_ALL))
    assert entry.key == "1959f76de0c66a3317d9af1542236fd3"
    # Neither the settings nor the rank are in a key: fewer ranks asked for, the same keys for those left.
    history = kilometres(300.0, 290.0, 295.0, 290.0, 289.6, 289.4, 310.0)
    three = {(e.ref, e.effort, e.period): e.key for e in records_of(history, UTC)}
    one = {(e.ref, e.effort, e.period): e.key for e in records_of(history, UTC, RecordSettings(max_rank=1))}
    assert 0 < len(one) < len(three)
    assert all(three[place] == key for place, key in one.items())


def test_an_import_of_older_history_moves_ranks_under_the_same_keys() -> None:
    later = [item(10, made(on_day(100), "run", {K1: 290.0})), item(11, made(on_day(101), "run", {K1: 295.0}))]
    before = {e.ref: e for e in records_of(later, UTC) if (e.effort, e.period) == (K1, PERIOD_ALL)}
    assert {r: (e.rank_at_time, e.rank_now) for r, e in before.items()} == {10: (1, 1), 11: (2, 2)}
    # A faster kilometre from the year before is imported.
    older = item(12, made(on_day(-200), "run", {K1: 280.0}))
    after = {e.ref: e for e in records_of([*later, older], UTC) if (e.effort, e.period) == (K1, PERIOD_ALL)}
    assert {r: (e.rank_at_time, e.rank_now) for r, e in after.items()} == {12: (1, 1), 10: (2, 2), 11: (3, 3)}
    assert after[10].key == before[10].key  # the rank is not in the key: nothing is announced again
    assert after[11].key == before[11].key
    assert after[12].key not in {e.key for e in before.values()}
    # In its own year the later run is still the year's best: that entry is untouched.
    in_year = {e.ref: e for e in records_of([*later, older], UTC) if (e.effort, e.period) == (K1, Y2026)}
    assert in_year[10].rank_at_time == 1
    assert in_year[10].key == record_key("run", K1, Y2026, int(on_day(100).timestamp()))
    # Two more old ones: the 4:55 was only the 5th best when it was run, and has no entry any more.
    more = [item(13, made(on_day(-199), "run", {K1: 281.0})),
            item(14, made(on_day(-198), "run", {K1: 282.0}))]
    final = ranks(records_of([*later, older, *more], UTC), K1)
    assert final == {12: (1, 1), 13: (2, 2), 14: (3, 3)}


def test_activities_that_start_in_the_same_second_get_keys_of_their_own() -> None:
    twice = [item(7, made(on_day(0), "run", {K1: 300.0})), item(3, made(on_day(0), "run", {K1: 300.0}))]
    entries = [e for e in records_of(twice, UTC) if (e.effort, e.period) == (K1, PERIOD_ALL)]
    # ordered by ref; and equal, so the first stays ahead
    assert [(e.ref, e.rank_at_time) for e in entries] == [(3, 1), (7, 2)]
    assert len({e.key for e in entries}) == 2
    second = int(on_day(0).timestamp())
    assert [e.key for e in entries] == [record_key("run", K1, PERIOD_ALL, second, 0),
                                        record_key("run", K1, PERIOD_ALL, second, 1)]
    # a ride that starts in that second too is not one of them
    mixed = [*twice, item(1, made(on_day(0), "ride", {POWER_5MIN: 200.0}))]
    ride = next(e for e in records_of(mixed, UTC) if e.family == "ride" and e.effort == POWER_5MIN
                and e.period == PERIOD_ALL)
    assert ride.key == record_key("ride", POWER_5MIN, PERIOD_ALL, second, 0)


def test_an_edited_sport_and_a_new_home_zone_change_only_the_keys_they_must() -> None:
    walk = item(1, made(on_day(0), "walk_hike", {K1: 500.0}))
    as_run = item(1, replace(walk.efforts, family="run"))  # the sport was corrected: stage A ran again
    keys_walk = {e.key for e in records_of([walk], UTC)}
    keys_run = {e.key for e in records_of([as_run], UTC)}
    assert keys_walk.isdisjoint(keys_run)  # it left one family's lists and entered another's
    assert {e.family for e in records_of([as_run], UTC)} == {"run"}
    # A workout at 23:30 UTC on 31 December with no offset: its year depends on the home zone.
    late = item(2, made(datetime(2026, 12, 31, 23, 30, tzinfo=UTC), "run", {K1: 300.0}))
    in_utc = {e.period: e.key for e in records_of([late], UTC) if e.effort == K1}
    in_budapest = {e.period: e.key for e in records_of([late], BUDAPEST) if e.effort == K1}
    assert set(in_utc) == {PERIOD_ALL, "year:2026"}
    assert set(in_budapest) == {PERIOD_ALL, "year:2027"}
    assert in_utc[PERIOD_ALL] == in_budapest[PERIOD_ALL]  # the all-time key does not move


# ================================================================ stored results, refusals


def test_stage_b_reads_stored_results_and_its_entries_are_strict_json() -> None:
    rng = np.random.default_rng(9)
    activities = []
    for i in range(12):
        n = int(rng.integers(900, 2400))
        speed = np.clip(3.2 + rng.normal(0.0, 0.5, n), 0.5, 8.0)
        altitude = 200.0 + np.cumsum(rng.normal(0.0, 0.2, n))
        activities.append(make_activity(sport="running", speed=speed, altitude=altitude,
                                        start=on_day(i) + timedelta(minutes=int(rng.integers(0, 600)))))
    direct = [item(i, efforts_of(a), points=float(i)) for i, a in enumerate(activities)]
    kept = [item(i.ref, stored(i.efforts), i.points) for i in direct]
    entries = records_of(direct, BUDAPEST)
    assert records_of(kept, BUDAPEST) == entries  # from what was stored: not one number differs
    assert len(entries) > 50
    for entry in entries:
        text = json.dumps(entry.to_dict(), allow_nan=False)
        assert RecordEntry.from_dict(json.loads(text)) == entry
    assert RecordSettings.from_dict(json.loads(json.dumps(RecordSettings(5).to_dict()))) == RecordSettings(5)


def test_the_records_code_writes_no_log_line_and_prints_nothing() -> None:
    """A key or a value can't reach a log when nothing logs: the package has no logger and no print."""
    folder = Path(records_package.__file__).parent
    sources = sorted(folder.glob("*.py"))
    assert [s.name for s in sources] == ["__init__.py", "efforts.py", "history.py", "items.py",
                                         "milestones.py", "streaks.py", "totals.py"]
    for source in sources:
        text = source.read_text(encoding="utf-8")
        assert "logging" not in text, source.name
        assert "print(" not in text, source.name
        assert "warnings" not in text, source.name


def test_what_is_not_a_history_is_refused_without_a_value_in_the_message() -> None:
    good = kilometres(300.0, 290.0)
    refused(lambda: records_of(good, "Europe/Budapest"))  # type: ignore[arg-type]
    refused(lambda: records_of(good, None))  # type: ignore[arg-type]
    refused(lambda: records_of(good, UTC, {"max_rank": 3}))  # type: ignore[arg-type]
    refused(lambda: records_of([good[0].efforts], UTC))  # type: ignore[list-item]
    refused(lambda: records_of([good[0], good[0]], UTC))  # the same ref twice
    refused(lambda: list(ranked_efforts(good[0])))  # type: ignore[arg-type]
    refused(lambda: list(ranked_efforts("efforts")))  # type: ignore[arg-type]
    refused(lambda: HistoryItem("7", good[0].efforts))  # type: ignore[arg-type]
    refused(lambda: HistoryItem(7, good[0].efforts, points=-1.0))
    refused(lambda: HistoryItem(7, good[0].efforts, points=float("nan")))
    refused(lambda: HistoryItem(7, good[0].efforts.to_dict()))  # type: ignore[arg-type]
    refused(lambda: RecordSettings(max_rank=0))
    refused(lambda: RecordSettings(max_rank=2.5))  # type: ignore[arg-type]
    refused(lambda: RecordSettings.from_dict({}))
    refused(lambda: record_key("jogging", K1, PERIOD_ALL, 0))
    refused(lambda: record_key("run", "fastest", PERIOD_ALL, 0))
    refused(lambda: record_key("run", K1, "2026", 0))
    refused(lambda: record_key("run", K1, PERIOD_ALL, 0.5))  # type: ignore[arg-type]
    refused(lambda: year_period(26000))
    entry = records_of(good, UTC)[0]
    refused(lambda: replace(entry, rank_now=0))
    refused(lambda: replace(entry, rank_at_time=entry.rank_now + 1))  # today's rank is never the smaller
    refused(lambda: replace(entry, key="short"))
    refused(lambda: replace(entry, day=entry.start))  # an instant is not a day
    for bad in ({}, {**entry.to_dict(), "value": None}, {**entry.to_dict(), "day": "5 January"},
                {**entry.to_dict(), "ref": "31337"}):
        error = refused(lambda bad=bad: RecordEntry.from_dict(bad))
        assert "31337" not in str(error)
        assert "31337" not in json.dumps(error.report())
