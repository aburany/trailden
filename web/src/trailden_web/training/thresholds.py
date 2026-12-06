"""The thresholds service: what Ákos types in, accepts or dismisses. No pages or endpoints yet (step 7).

A threshold changes only when he says so (named in the plan): a value typed in, or a suggestion accepted with
the engine's ``accept``. Every change is checked by the engine first (a refused one raises ``EngineError``
``invalid_input`` and writes nothing), stored, and the load of every activity that starts on or after the
earliest changed ``valid_from`` is worked out again by a job, saved in the same transaction.

Each change holds the athlete's lock while it reads the history, lets the engine check it and writes it: two
changes at the same moment can't each pass the "threshold heart rate under max" rule and together store a
history the engine would refuse.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime

from django.db import transaction

from trailden_engine.load import Dismissal as EngineDismissal
from trailden_engine.load import Suggestion, ThresholdHistory, suggest, suggest_history
from trailden_engine.load import ThresholdEntry as EngineEntry
from trailden_engine.load import accept as engine_accept
from trailden_engine.load.curves import ActivityCurves as EngineCurves
from trailden_web.core.models import Athlete
from trailden_web.training import history, jobs, locks, recompute
from trailden_web.training.models import ActivityCurves, Dismissal


def history_of(athlete: Athlete) -> ThresholdHistory:
    return history.history_for(athlete)


def type_in(athlete: Athlete, valid_from: datetime, values: Mapping[str, float]) -> ThresholdHistory:
    """Values typed in, in force from ``valid_from`` (an aware instant). Several at once when they belong
    together (a threshold heart rate and its max). A value for a key and instant that has one replaces it."""
    entries = [EngineEntry(key, value, valid_from) for key, value in sorted(values.items())]
    return _change(athlete, lambda current: current.with_entries(entries))


def accept(athlete: Athlete, *suggestions: Suggestion) -> ThresholdHistory:
    """Accept suggestions (the engine's ``accept``): each becomes an entry in force from its ``valid_from``.
    A threshold heart rate and the max it needs are accepted in one call."""
    return _change(athlete, lambda current: engine_accept(current, *suggestions))


def dismiss(athlete: Athlete, key: str, value: float, at: datetime) -> EngineDismissal:
    """Say no to a suggestion: nothing within 5 % (5 bpm) of ``value`` is suggested for ``key`` for 90 days
    from ``at``. Changes no load."""
    dismissal = EngineDismissal(key, value, at)  # checked by the engine
    Dismissal.objects.get_or_create(athlete=athlete, key=dismissal.key, value=dismissal.value,
                                    at=dismissal.at)
    return dismissal


def stored_curves(athlete: Athlete) -> list[EngineCurves]:
    """Every activity's curves: what the estimator reads."""
    rows = ActivityCurves.objects.of(athlete).order_by("activity__start_time", "activity_id")
    return [EngineCurves.from_dict(row.data) for row in rows]


def open_suggestions(athlete: Athlete, as_of: datetime) -> tuple[Suggestion, ...]:
    """What the activities suggest at ``as_of`` (the engine's ``suggest``), the dismissals left out."""
    return suggest(stored_curves(athlete), history.history_for(athlete), as_of,
                   history.dismissals_of(athlete))


def import_steps(athlete: Athlete) -> tuple[Suggestion, ...]:
    """For an import of the past: every step the weekly suggestions would have made (``suggest_history``)."""
    return suggest_history(stored_curves(athlete), history.history_for(athlete),
                           history.dismissals_of(athlete))


def _change(athlete: Athlete, make: Callable[[ThresholdHistory], ThresholdHistory]) -> ThresholdHistory:
    with transaction.atomic():
        locks.lock_athlete(athlete.pk)
        new = make(history.history_for(athlete))  # the engine checks it: EngineError, nothing written
        since = history.save(athlete, new)
        if since is not None and recompute.mark_from(athlete, since):
            jobs.recompute_load.defer(athlete_id=athlete.pk)
    return new

