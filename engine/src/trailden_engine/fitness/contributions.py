"""What each workout adds to a day's fitness or fatigue.

The averages are linear: a day's value is a plain sum, one part per workout. A workout of ``p`` points, ``n``
days before the day asked about (0: that day), adds

    weight x p x gain x (1 - gain)^n

where ``weight`` is 1 for the sport itself (and for the classic number), and the cross weight for another
sport (a ride's part in run fitness carries the 0.25). The parts add up to the value, together with what is
left of the state the series started from (``carried``: 0 for a full history, which starts from nothing).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta

from trailden_engine.errors import Stage
from trailden_engine.fitness.daily import FAMILY_INDEX, DailyLoad, LoadRecord, is_day
from trailden_engine.fitness.model import (
    KEY_FATIGUE,
    KEY_FITNESS,
    FitnessSettings,
    ModelState,
    family_of,
    fatigue_weight,
    fitness_weight,
)
from trailden_engine.load.serial import expect, guard


@dataclass(frozen=True)
class Contribution:
    """One workout's part of a value."""

    record: LoadRecord
    day: date  # the local day the workout counts on
    days_ago: int  # 0: the day asked about
    weight: float  # 1 for the sport itself and for "all"; the cross weight for another sport
    share: float  # what it adds to the value, in points


@dataclass(frozen=True)
class Explained:
    """A day's fitness or fatigue as a sum: ``value = carried + the shares``."""

    day: date
    scope: str
    key: str
    value: float
    carried: float  # what is left of the state the series started from (0: the history starts from nothing)
    contributions: tuple[Contribution, ...]  # largest first; workouts that add nothing are left out


def _rank(found: Contribution) -> tuple[float, float, int, float, int]:
    record = found.record
    return (-found.share, record.start.timestamp(), FAMILY_INDEX[record.family], record.points,
            -1 if record.ref is None else record.ref)


@guard(Stage.FITNESS)
def contributions(daily: DailyLoad, day: date, scope: str, key: str,
                  settings: FitnessSettings | None = None, state: ModelState | None = None) -> Explained:
    """Every workout's exact part of the fitness or fatigue of ``scope`` on ``day``, largest first.

    ``daily`` is the series the value was made from. For a series that was continued from a stored state,
    pass that ``state``: its value, as far as it is still there on ``day``, is the ``carried`` part. The
    state must be of the day before ``daily`` starts, as for ``continue_model``: with a gap between the two
    the sum would silently miss the days in between."""
    expect(isinstance(daily, DailyLoad) and is_day(day) and daily.first_day <= day <= daily.last_day
           and key in (KEY_FITNESS, KEY_FATIGUE)
           and (settings is None or isinstance(settings, FitnessSettings))
           and (state is None or isinstance(state, ModelState)), Stage.FITNESS)
    s = settings or FitnessSettings()
    family_of(scope)  # "all" or a sport: anything else is refused
    fitness = key == KEY_FITNESS
    gain = s.gain_of(s.fitness_days if fitness else s.fatigue_days)
    keep = 1.0 - gain
    weigh = fitness_weight if fitness else fatigue_weight

    carried = 0.0
    if state is not None and not state.at_start:
        expect(state.model_version == s.model_version()
               and state.day == daily.first_day - timedelta(days=1) and scope in state.values, Stage.FITNESS)
        carried = state.values[scope][0 if fitness else 1] * keep ** (day - state.day).days

    found: list[Contribution] = []
    for on, record in daily.entries:
        if on > day:
            break  # the entries are in day order
        ago = (day - on).days
        weight = weigh(scope, record.family, s)
        share = weight * record.points * gain * keep ** ago
        if share > 0:
            found.append(Contribution(record, on, ago, weight, share))
    found.sort(key=_rank)
    value = math.fsum([carried, *(c.share for c in found)])
    return Explained(day, scope, key, value, carried, tuple(found))


__all__ = ["Contribution", "Explained", "contributions"]
