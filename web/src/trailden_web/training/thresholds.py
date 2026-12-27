"""The thresholds service: what Ákos types in, accepts, dismisses or removes (the page "Thresholds": the API
is ``api/thresholds.py``, what it reads is ``thresholds_read.py``).

A threshold changes only when he says so (named in the plan): a value typed in, or a suggestion accepted with
the engine's ``accept``. Every change is checked by the engine first (a refused one raises ``EngineError``
``invalid_input`` and writes nothing), stored, and the load of every activity that starts on or after the
earliest changed ``valid_from`` is worked out again by a job, saved in the same transaction.

Each change holds the athlete's lock while it reads the history, lets the engine check it and writes it: two
changes at the same moment can't each pass the "threshold heart rate under max" rule and together store a
history the engine would refuse.

**What the page calls** (``set_values``, ``accept_offers``, ``dismiss_offer``, ``remove_entry``) checks again
what the browser sent, under the lock: a value within ``LIMITS``, a day up to today, a suggestion that is
still made. A refusal is a ``ThresholdRefused`` with a fixed code, and nothing is stored. They wait at most
``processing.EDIT_LOCK_WAIT_S`` for the lock (``locks.AthleteBusy``).

- **A value typed in counts from a day**: 00:00 on it in his home zone. It takes the place of every value of
  its key that starts on that day (one accepted from the day's first workout on would else hide it), and
  counts until the next one starts.
- **"All my past workouts"** is the instant ``FROM_THE_START``, before any workout there can be, so a file
  imported later is covered too. It takes the place of the values that counted from his first workout on, and
  of an accepted first value: that one counts from the first workout **with curves**, which can be later.

Suggestions are made for the athlete's own weeks: Monday 00:00 in his home time zone, each workout on its
local day (``days.home_zone_of``, and the offset stored on the activity). The offset is taken from the
``Activity`` row, never from the stored curves: rows written before step 5b don't hold it.

The resting heart rate is suggested from what his watch wrote into his files (``watch_values.readings``), not
from the curves. While files are still to be read for it (after the update that brought it) there is no
suggestion for that one value: half of the files could name another.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum

from django.db import transaction
from django.db.models import Min

from trailden_engine.errors import EngineError
from trailden_engine.load import Dismissal as EngineDismissal
from trailden_engine.load import (
    Suggestion,
    ThresholdHistory,
    WatchReading,
    build_history,
    suggest,
    suggest_history,
)
from trailden_engine.load import ThresholdEntry as EngineEntry
from trailden_engine.load import accept as engine_accept
from trailden_engine.load.codes import HR_GROUPS
from trailden_engine.load.curves import ActivityCurves as EngineCurves
from trailden_engine.load.estimates import start_of_day
from trailden_engine.load.thresholds import (
    HR_KINDS,
    KEY_CRITICAL_SPEED,
    KEY_CSS,
    KEY_FTP,
    KEY_RESTING_HR,
    hr_key,
)
from trailden_web.core.models import Athlete
from trailden_web.training import days, history, jobs, locks, processing, recompute, watch_values
from trailden_web.training.models import Activity, ActivityCurves, Dismissal, ThresholdEntry, is_training

# "All my past workouts": before any workout there can be (a file's time is after it in every format).
FROM_THE_START = datetime(1900, 1, 1, tzinfo=UTC)
FIRST_DAY = date(1970, 1, 1)  # the earliest day a value may be typed in from

# What a typed value may be (SI units, both ends allowed): far outside any athlete's, they only catch a slip
# (seconds for minutes, a digit too many). Our choice; the engine only asks for a number above 0.
LIMITS: dict[str, tuple[float, float]] = {
    KEY_FTP: (20.0, 700.0),  # W
    KEY_CRITICAL_SPEED: (1000 / 900, 1000 / 120),  # 15:00 to 2:00 per km
    KEY_CSS: (100 / 360, 100 / 45),  # 6:00 to 0:45 per 100 m
    KEY_RESTING_HR: (20.0, 120.0),
    **{hr_key(group, "threshold_hr"): (60.0, 230.0) for group in HR_GROUPS},
    **{hr_key(group, "max_hr"): (80.0, 240.0) for group in HR_GROUPS},
}


class Refusal(StrEnum):
    """Why the page's change was refused (nothing stored)."""

    OUT_OF_RANGE = "value_out_of_range"  # outside LIMITS
    NOT_WHOLE = "beats_not_whole"  # a heart rate with half a beat: the page shows whole ones
    REPEATED_KEY = "repeated_key"  # one key twice in one change
    DAY = "day_refused"  # a day after today, or before FIRST_DAY
    NOT_UNDER_MAX = "threshold_not_under_max"  # a threshold heart rate not under its max at some moment
    MAX_NEEDED = "max_needed"  # a threshold heart rate would lose the max it is used with
    ONE_AT_A_TIME = "one_at_a_time"  # two suggestions that are not a threshold heart rate and its max
    GONE = "suggestion_gone"  # the suggestion is no longer made (something changed meanwhile)
    ENTRY_CHANGED = "entry_changed"  # the value to remove holds another one now (another tab changed it)


class ThresholdRefused(Exception):
    """A change refused: a fixed code, and the key it is about (None: none). Never a value or a day."""

    def __init__(self, code: Refusal, key: str | None = None) -> None:
        super().__init__(code.value)
        self.code = code
        self.key = key


class Offers(StrEnum):
    """The two lists of suggestions."""

    OPEN = "open"  # what is suggested now (``open_suggestions``)
    STEPS = "steps"  # what his past would have suggested, week by week (``import_steps``)


@dataclass(frozen=True)
class OfferRef:
    """Which suggestion of a list the page means: at most one is made per key and Monday, and the value says
    it is still the one he saw."""

    key: str
    made_at: datetime
    value: float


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
    """The curves of every activity that counts (``is_training``): what the estimator reads. Each carries
    the offset its activity has now (the one the watch recorded, or none), which with the home zone says which
    week the workout is in."""
    rows = (ActivityCurves.objects.of(athlete).filter(is_training("activity__")).select_related("activity")
            .order_by("activity__start_time", "activity_id"))
    return [replace(EngineCurves.from_dict(row.data), utc_offset_min=row.activity.utc_offset_min)
            for row in rows]


def watch_readings(athlete: Athlete) -> list[WatchReading]:
    """The resting heart rates his watch wrote, or none while files are still to be read for them."""
    return [] if watch_values.unread(athlete).exists() else watch_values.readings(athlete)


def open_suggestions(athlete: Athlete, as_of: datetime) -> tuple[Suggestion, ...]:
    """What the activities suggest at ``as_of`` (the engine's ``suggest``), the dismissals left out. Weeks
    are the athlete's own: they start on Monday at 00:00 in his home zone."""
    return suggest(stored_curves(athlete), history.history_for(athlete), as_of,
                   history.dismissals_of(athlete), home=days.home_zone_of(athlete),
                   resting=watch_readings(athlete))


def import_steps(athlete: Athlete) -> tuple[Suggestion, ...]:
    """For an import of the past: every step the weekly suggestions would have made (``suggest_history``),
    on the athlete's own Mondays."""
    return suggest_history(stored_curves(athlete), history.history_for(athlete),
                           history.dismissals_of(athlete), home=days.home_zone_of(athlete),
                           resting=watch_readings(athlete))


def set_values(athlete: Athlete, values: Mapping[str, float], day: date | None, *,
               now: datetime) -> ThresholdHistory:
    """Values typed on the page, in force from ``day`` in his home zone (None: all his past workouts). Several
    at once when they belong together. What they replace: the module text."""
    for key, value in values.items():
        low, high = LIMITS[key]
        if not low <= value <= high:
            raise ThresholdRefused(Refusal.OUT_OF_RANGE, key)
        if key.endswith("_hr") and value != round(value):
            raise ThresholdRefused(Refusal.NOT_WHOLE, key)

    def make(current: ThresholdHistory) -> tuple[ThresholdHistory, set[tuple[str, datetime]]]:
        first, last = _span(athlete, day, now)
        new = [EngineEntry(key, value, first) for key, value in sorted(values.items())]
        replaced = {(e.key, e.valid_from) for e in current.entries
                    if e.key in values and (first < e.valid_from <= last or (day is None and e.back_dated))}
        kept = [e for e in current.entries
                if (e.key, e.valid_from) not in replaced and (e.key, e.valid_from) not in
                {(n.key, first) for n in new}]
        return _checked([*kept, *new], values), replaced

    return _change_or_remove(athlete, make, wait_s=processing.EDIT_LOCK_WAIT_S)


def _span(athlete: Athlete, day: date | None, now: datetime) -> tuple[datetime, datetime]:
    """From when a value typed in from ``day`` counts, and up to which start a value of its key gives way to
    it (the module text)."""
    if day is None:
        first = Activity.objects.of(athlete).filter(is_training()).aggregate(first=Min("start_time"))["first"]
        return FROM_THE_START, FROM_THE_START if first is None else first
    home = days.home_zone_of(athlete)
    if not FIRST_DAY <= day <= now.astimezone(home).date():
        raise ThresholdRefused(Refusal.DAY)
    return start_of_day(day, home), start_of_day(day + timedelta(days=1), home) - timedelta(microseconds=1)


def _checked(entries: Sequence[EngineEntry], typed: Collection[str]) -> ThresholdHistory:
    """The engine's history of these entries. Refused when a threshold heart rate is not under its max: the
    refusal names the typed key it is about, the threshold's before the max's."""
    try:
        return build_history(entries)
    except EngineError:
        keys = [hr_key(group, kind) for group in HR_GROUPS for kind in HR_KINDS
                if not _in_order(group, entries)]
        raise ThresholdRefused(Refusal.NOT_UNDER_MAX,
                               next((key for key in keys if key in typed), None)) from None


def _in_order(group: str, entries: Iterable[EngineEntry]) -> bool:
    keys = {hr_key(group, kind) for kind in HR_KINDS}
    try:
        build_history([e for e in entries if e.key in keys])
    except EngineError:
        return False
    return True


def offers(athlete: Athlete, which: Offers, now: datetime) -> tuple[Suggestion, ...]:
    """One of the two lists, as it is now."""
    return open_suggestions(athlete, now) if which is Offers.OPEN else import_steps(athlete)


def accept_offers(athlete: Athlete, which: Offers, refs: Sequence[OfferRef], *,
                  now: datetime) -> ThresholdHistory:
    """Accept the suggestions the page names, in one change. The list is made again under the lock, and only
    what is still in it, the same, is accepted. One at a time, or a threshold heart rate with its max:
    nothing here takes a whole list (Ákos' rule: a wrong value slips through in one)."""
    if len(refs) != 1 and not _pair({ref.key for ref in refs}, len(refs)):
        raise ThresholdRefused(Refusal.ONE_AT_A_TIME)

    def make(current: ThresholdHistory) -> tuple[ThresholdHistory, set[tuple[str, datetime]]]:
        chosen = _still_made(athlete, which, refs, now)
        if not current.fits([entry_of(s) for s in chosen]):
            raise ThresholdRefused(Refusal.NOT_UNDER_MAX, chosen[0].key)
        return engine_accept(current, *chosen), set()

    return _change_or_remove(athlete, make, wait_s=processing.EDIT_LOCK_WAIT_S)


def _pair(keys: set[str], count: int) -> bool:
    return count == 2 and any(keys == {hr_key(group, kind) for kind in HR_KINDS} for group in HR_GROUPS)


def entry_of(suggestion: Suggestion) -> EngineEntry:
    """The entry an accepted suggestion becomes (the engine's ``accept``, for one)."""
    return engine_accept(build_history(), suggestion).entries[0]


def dismiss_offer(athlete: Athlete, which: Offers, ref: OfferRef, *, now: datetime) -> None:
    """Say no to the suggestion the page names. An open one: from now on, for 90 days. A step of the past: at
    its own Monday (``suggest_history``): the walk leaves it out, and a step it hid may appear."""
    with transaction.atomic():
        locks.lock_athlete(athlete.pk, wait_s=processing.EDIT_LOCK_WAIT_S)
        found = _still_made(athlete, which, [ref], now)[0]
        dismiss(athlete, found.key, found.value, now if which is Offers.OPEN else found.made_at)


def _still_made(athlete: Athlete, which: Offers, refs: Sequence[OfferRef],
                now: datetime) -> list[Suggestion]:
    made = {(s.key, s.made_at, s.value): s for s in offers(athlete, which, now)}
    found = [made.get((ref.key, ref.made_at, ref.value)) for ref in refs]
    if None in found or not found:
        raise ThresholdRefused(Refusal.GONE)
    return [s for s in found if s is not None]


def remove_entry(athlete: Athlete, entry_id: int, value: float) -> bool:
    """Take back one value (a slip): the one before it counts again from its start on. False: he has no such
    entry. ``value`` is the one he saw: a value typed again for the same day keeps its row, so another one
    there now (typed in another tab) is refused. Refused too when a threshold heart rate would then not be
    under its max, or would lose the max it is used with."""
    missing = False

    def make(current: ThresholdHistory) -> tuple[ThresholdHistory, set[tuple[str, datetime]]]:
        nonlocal missing
        row = ThresholdEntry.objects.of(athlete).filter(pk=entry_id).first()
        if row is None:
            missing = True
            return current, set()
        if row.value != value:
            raise ThresholdRefused(Refusal.ENTRY_CHANGED, row.key)
        kept = [e for e in current.entries if (e.key, e.valid_from) != (row.key, row.valid_from)]
        if _leaves_without_max(row.key, row.valid_from, kept):
            raise ThresholdRefused(Refusal.MAX_NEEDED, row.key)
        return _checked(kept, ()), {(row.key, row.valid_from)}

    _change_or_remove(athlete, make, wait_s=processing.EDIT_LOCK_WAIT_S)
    return not missing


def _leaves_without_max(key: str, valid_from: datetime, kept: Iterable[EngineEntry]) -> bool:
    """Whether a max heart rate that started at ``valid_from`` is the only one a threshold heart rate of its
    group had for a while: no max before it, and a threshold in force before the next max starts."""
    group = next((g for g in HR_GROUPS if key == hr_key(g, "max_hr")), None)
    if group is None:
        return False
    entries = list(kept)
    maxima = [e.valid_from for e in entries if e.key == key]
    if any(start < valid_from for start in maxima):
        return False
    until = min(maxima, default=None)
    return any(e.key == hr_key(group, "threshold_hr") and (until is None or e.valid_from < until)
               for e in entries)


def _change(athlete: Athlete, make: Callable[[ThresholdHistory], ThresholdHistory]) -> ThresholdHistory:
    return _change_or_remove(athlete, lambda current: (make(current), set()), wait_s=None)


def _change_or_remove(
        athlete: Athlete,
        make: Callable[[ThresholdHistory], tuple[ThresholdHistory, set[tuple[str, datetime]]]], *,
        wait_s: float | None) -> ThresholdHistory:
    """One change under the athlete's lock: ``make`` gives the new history (checked by the engine) and the
    entries that are gone from it. Raises what ``make`` raises: nothing is written then."""
    with transaction.atomic():
        locks.lock_athlete(athlete.pk, wait_s=wait_s)
        new, removed = make(history.history_for(athlete))
        since = history.save(athlete, new, removed=removed)
        if since is not None and recompute.mark_from(athlete, since):
            jobs.recompute_load.defer(athlete_id=athlete.pk)
    return new
