"""What we take for granted about a ResMed card, held against a real one (``readers/resmed.py``).

ResMed publishes nothing about its card. Which number means what comes from other people's programs, so the
import counts on how many nights each of these holds. **Nights, never values:** no count here says how long he
slept, how many events he had or of which kind. Where a count of nights could say something of that sort,
there is a word.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from itertools import pairwise

from trailden_engine.readers.resmed import (
    COUNTED_KINDS,
    DAY_MIN,
    KIND_LABELS,
    CardNight,
    EventKind,
    NightEvent,
)

HOURS_STEPS = (1.0, 5.0)  # minutes
PER_HOUR_STEPS = (0.1, 0.5)
START_STEPS = (90.0, 300.0)  # seconds: a minute the machine rounded either way, five minutes
_HAIR = 1e-6
CANT_SAY = "can't be told"


@dataclass
class Fit:
    """How near two numbers for the same thing are: within the first step, the second, or further apart."""

    near: int = 0
    nearly: int = 0
    further: int = 0
    not_compared: int = 0  # one of the two is not there

    def add(self, ours: float | None, theirs: float | None, steps: tuple[float, float]) -> None:
        if ours is None or theirs is None:
            self.not_compared += 1
        elif abs(ours - theirs) <= steps[0] + _HAIR:
            self.near += 1
        elif abs(ours - theirs) <= steps[1] + _HAIR:
            self.nearly += 1
        else:
            self.further += 1


@dataclass
class CardChecks:
    hours: Fit = field(default_factory=Fit)  # our hours of use, the machine's Duration
    per_hour: Fit = field(default_factory=Fit)  # our events per hour of our use, its AHI
    per_machine_hour: Fit = field(default_factory=Fit)  # the same events per its own hours, its AHI
    by_kind: dict[EventKind, Fit] = field(default_factory=lambda: {kind: Fit() for kind in KIND_LABELS})
    mask_on: Fit = field(default_factory=Fit)  # each MaskOn, the nearest recording's start
    event_files: Fit = field(default_factory=Fit)  # each recording, the nearest event file's start
    without_a_summary_day: int = 0
    not_whole: int = 0
    several_uses: int = 0
    outside_noon_to_noon: int = 0  # nights with a recording that starts outside its folder's own day
    overlapping_uses: int = 0
    events_outside_the_uses: int = 0  # nights with an event more than two minutes from any use
    event_time_is: str = CANT_SAY  # "its start", "its end"


def per_hour(events: int, seconds: float) -> float | None:
    return events * 3600 / seconds if seconds > 0 else None


def check(nights: Sequence[CardNight]) -> CardChecks:
    out = CardChecks()
    as_start = as_end = 0
    for night in nights:
        _against_the_summary(night, out)
        out.not_whole += not night.whole
        out.several_uses += len(night.uses) > 1
        out.outside_noon_to_noon += any(
            not timedelta(0) <= start - night.clock.noon < timedelta(minutes=DAY_MIN)
            for start in night.clock.recordings)
        out.overlapping_uses += any(one.start_s + one.length_s > two.start_s + 60
                                    for one, two in pairwise(night.uses))
        out.events_outside_the_uses += any(
            not any(use.start_s - 120 <= event.at_s <= use.start_s + use.length_s + 120 for use in night.uses)
            for event in night.events)
        for start in night.clock.uses:
            nearest = min((abs((start - other).total_seconds()) for other in night.clock.event_files),
                          default=None)
            out.event_files.add(0.0, nearest, START_STEPS)
        starts, ends = _overlaps(night.events)
        as_start += starts
        as_end += ends
    # Two events can't be going on at once. Read the wrong way round, some of them are.
    if as_start * 5 < as_end:
        out.event_time_is = "its start"
    elif as_end * 5 < as_start:
        out.event_time_is = "its end"
    return out


def _against_the_summary(night: CardNight, out: CardChecks) -> None:
    machine = night.machine
    if machine is None:
        out.without_a_summary_day += 1
        return
    ours = night.count(COUNTED_KINDS) if night.whole else None
    out.hours.add(night.use_s / 60, machine.use_min, HOURS_STEPS)
    out.per_hour.add(None if ours is None else per_hour(ours, night.use_s), machine.events_per_hour,
                     PER_HOUR_STEPS)
    out.per_machine_hour.add(None if ours is None else per_hour(ours, 60 * (machine.use_min or 0)),
                             machine.events_per_hour, PER_HOUR_STEPS)
    for kind, fit in out.by_kind.items():
        own = per_hour(night.count((kind,)), night.use_s) if night.whole else None
        fit.add(own, machine.by_kind.get(kind), PER_HOUR_STEPS)
    for minute in machine.mask_on_min:
        on = night.clock.noon + timedelta(minutes=minute)
        nearest = min(abs((on - start).total_seconds()) for start in night.clock.recordings)
        out.mask_on.add(0.0, nearest, START_STEPS)


def _overlaps(events: Sequence[NightEvent]) -> tuple[int, int]:
    """How many neighbours overlap when the times are starts, and when they are ends. (An arousal may lie
    inside another event, so they are left out.)"""
    apart = [event for event in events if event.kind is not EventKind.AROUSAL]
    pairs = list(pairwise(apart))
    return (sum(one.at_s + one.length_s > two.at_s + 1 for one, two in pairs),
            sum(two.at_s - two.length_s < one.at_s - 1 for one, two in pairs))
