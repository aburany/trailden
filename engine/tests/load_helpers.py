"""Shared by the load tests: made-up activities from arrays, and threshold sets from typed-in values."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta, tzinfo

import numpy as np

from trailden_engine.load import (
    ActivityCurves,
    Dismissal,
    Suggestion,
    ThresholdEntry,
    ThresholdHistory,
    ThresholdSet,
    ThresholdSettings,
    accept,
    build_history,
    curves_of,
    prepare_activity,
    thresholds_at,
)
from trailden_engine.load import suggest as engine_suggest
from trailden_engine.load import suggest_history as engine_suggest_history
from trailden_engine.model import Activity, FloatArray
from trailden_engine.testing.arrays import START, active_of, blocks, make_activity

LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)

# The thresholds of the made-up athlete. Every known-answer test builds its activity from these numbers.
FTP = 250.0
CS = 3.0  # m/s, grade-adjusted
CSS = 1.0  # m/s
HR_THRESHOLD = 160.0
HR_MAX = 190.0
HR_REST = 50.0


def suggest(all_curves: Sequence[ActivityCurves], history: ThresholdHistory, as_of: datetime,
            dismissed: Sequence[Dismissal] = (), settings: ThresholdSettings | None = None, *,
            home: tzinfo = UTC) -> tuple[Suggestion, ...]:
    """The engine's ``suggest`` with **UTC as the home zone**, unless a test names another.

    The engine takes no default: a caller must say whose Mondays it means. The made-up seasons of these
    tests carry no offset and were worked out by hand for weeks that start on Monday at 00:00 UTC, which is
    exactly a home zone of UTC. ``test_load_local_weeks.py`` covers the other zones."""
    return engine_suggest(all_curves, history, as_of, dismissed, settings, home=home)


def suggest_history(all_curves: Sequence[ActivityCurves], history: ThresholdHistory,
                    dismissed: Sequence[Dismissal] = (), settings: ThresholdSettings | None = None, *,
                    home: tzinfo = UTC) -> tuple[Suggestion, ...]:
    """The engine's ``suggest_history`` with UTC as the home zone (see ``suggest`` above)."""
    return engine_suggest_history(all_curves, history, dismissed, settings, home=home)


def manual_set(values: Mapping[str, float] | None = None, *, with_hr: bool = True) -> ThresholdSet:
    """A threshold set from manual values only (the default athlete above, for every group)."""
    given: dict[str, float] = {"ride.ftp": FTP, "run.critical_speed": CS, "swim.css": CSS}
    if with_hr:
        given["athlete.resting_hr"] = HR_REST
        for group in ("run", "ride", "swim", "other"):
            given[f"{group}.threshold_hr"] = HR_THRESHOLD
            given[f"{group}.max_hr"] = HR_MAX
    given.update(values or {})
    return thresholds_at(build_history(typed(given)), START)


def typed(values: Mapping[str, float], when: datetime = LONG_AGO) -> tuple[ThresholdEntry, ...]:
    """Values typed in by hand, all in force from ``when``."""
    return tuple(ThresholdEntry(key, value, when) for key, value in values.items())


def curves(activities: Sequence[Activity]) -> list[ActivityCurves]:
    return [curves_of(prepare_activity(a)) for a in activities]


def import_all(
    all_curves: Sequence[ActivityCurves],
    entries: Sequence[ThresholdEntry] = (),
    settings: ThresholdSettings | None = None,
    *,
    only_clean: bool = False,
) -> tuple[ThresholdHistory, list[Suggestion]]:
    """What "accept them all at import" does: the typed-in values, then every step ``suggest_history`` lists
    is accepted, and that is repeated until nothing new is listed (a threshold heart rate can only be
    suggested once a max heart rate is set). ``only_clean``: only the steps without a warning are accepted.
    Returns the history and every step that was listed."""
    history = build_history(tuple(entries), settings)
    listed: list[Suggestion] = []
    seen: set[tuple[str, datetime, float]] = set()
    for _ in range(5):
        new = [s for s in suggest_history(all_curves, history, settings=settings)
               if (s.key, s.made_at, s.value) not in seen]
        listed += new
        seen |= {(s.key, s.made_at, s.value) for s in new}
        taken = [s for s in new if not (only_clean and s.warnings)]
        if not taken:
            break
        history = accept(history, *taken)
    return history, listed


def steady(
    sport: str,
    seconds: int,
    *,
    power: float | None = None,
    hr: float | None = None,
    speed: float | None = None,
    cadence: float | None = None,
    altitude: float | None = None,
    sub_sport: str = "generic",
    has_gps: bool = True,
    start: datetime = START,
) -> Activity:
    """One constant-effort activity of ``seconds``, no pauses."""
    n = seconds

    def column(value: float | None) -> FloatArray | None:
        return None if value is None else np.full(n, float(value))

    return make_activity(
        sport=sport,
        sub_sport=sub_sport,
        seconds=n,
        start=start,
        power=column(power),
        heart_rate=column(hr),
        speed=column(speed),
        cadence=column(cadence),
        altitude=column(altitude),
        has_gps=has_gps,
    )


def day(index: float) -> datetime:
    """The start of the ride on day ``index`` of a made-up season. Day 0 is Monday 5 January 2026, 08:00 UTC;
    the weekly estimates are made on Mondays at 00:00 UTC, so "the Monday after day d" is day 7k - 1/3."""
    return START + timedelta(days=index)


def ride_day(
    index: float,
    *,
    hard_w: float | None = None,
    hard_hr: float | None = None,
    easy_w: float = 150.0,
    easy_hr: float = 120.0,
    with_hr: bool = False,
) -> Activity:
    """A 1-hour ride: 40 minutes easy, then 20 minutes at ``hard_w`` (or easy all the way), 5 minutes easy.

    Total 3900 s: 600 s easy, 1200 s hard (or easy), 2100 s easy."""
    parts = [(600, easy_w), (1200, hard_w if hard_w is not None else easy_w), (2100, easy_w)]
    hr_parts = [(600, easy_hr), (1200, hard_hr if hard_hr is not None else easy_hr), (2100, easy_hr)]
    return make_activity(
        sport="cycling",
        power=blocks(parts),
        heart_rate=blocks(hr_parts) if with_hr else None,
        active=active_of(parts),
        start=day(index),
    )
