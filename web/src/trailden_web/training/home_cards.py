"""The cards he chose for Home, and the one suggestion about them.

Home itself never changes: the cards stand below it, in the order he added them. **The app only suggests**;
a card comes or goes when he says so.

**The numbers are the pages' own** (tests hold them together): a week is ``calendar_read.week_totals`` of the
Calendar's workouts, a year is the page Records' total of the sport (the same rows, the same days), the last
workout is the list's, the weight is ``weight.read``'s and the night ``sleep_page.for_home``'s. A workout
marked "Not training" is in none.

- **A sport's card**: the last ``CARD_WEEKS`` weeks, this one included; this year so far, and last year up to
  the same day; the newest workout. It counts distance, or moving time for a sport whose workouts mostly have
  no distance (``measure``).
- **The weight's card**: the last weight, and the smoothed change since 4 and 12 weeks before it.
- **The sleep's card**: last night, or the last one there is, what was usual before it, and the page's line
  about what was unusual.

**What is suggested** (``suggest``: no database, no clock). A week is Monday to Sunday.

- *Show a sport*: workouts of it in at least ``SHOW_WEEKS`` of the last ``ROUTINE_WEEKS`` weeks (this one and
  the ones before), and it has no card.
- *Hide a sport*: nothing of it this week, nor in the ``ROUTINE_WEEKS`` full weeks before, **and** something
  else in every one of those: a holiday or an illness never suggests to hide anything, nor do the first weeks
  after it. A workout marked "Not training" doesn't count for a card, but it is on the page: a sport that has
  one in those weeks is not said to have none.
- *The weight*: the same, with weights on at least ``SHOW_DAYS`` days; and to hide it, he trained in those
  weeks (away from his scale he weighs nothing either).
- *The sleep*: as the weight, with nights on the mat.
- One at a time: to show before to hide, a sport before the weight, the weight before the sleep, the most
  weeks and then the most workouts first.
- **Quiet**: once he said something about a card (shown, hidden, "Not now"), nothing is suggested about it for
  ``QUIET_DAYS``. One rule, one row (``HomeSnooze``).
- **Nothing that may be untrue**: no word about sports while files or numbers wait for the worker, or while
  the Garmin sync fails; none about the weight or the sleep while Withings fails, or some of its weights or
  nights can't be opened, nor about the sleep while Withings doesn't allow it.

A fixed number of queries, whatever the history. Only ``set_card`` and ``not_now`` write. Nothing is logged.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from django.db import transaction

from trailden_engine import weight as engine_weight
from trailden_engine.days import local_day, week_start
from trailden_web.core.models import Athlete
from trailden_web.training import activities_read, calendar_read, sleep_page, weight
from trailden_web.training.activities_read import MARGIN, Workout
from trailden_web.training.calendar_read import WeekTotals
from trailden_web.training.codes import HOME_CARD_KEYS, HOME_CARD_SLEEP, HOME_CARD_SPORTS, HOME_CARD_WEIGHT
from trailden_web.training.models import BestEffort, HomeCard, HomeSnooze, is_training

WEEK = timedelta(days=7)
CARD_WEEKS = 12  # a sport card's bars, this week included
ROUTINE_WEEKS = 6
SHOW_WEEKS = 3  # of the last ROUTINE_WEEKS, with a workout of the sport
BUSY_WEEKS = ROUTINE_WEEKS  # of the ROUTINE_WEEKS full weeks without the sport, with another workout: all
SHOW_DAYS = 3  # with a weight, or with a night, in the last ROUTINE_WEEKS weeks
QUIET_DAYS = 90

DISTANCE, MOVING_TIME = "distance", "moving_time"


@dataclass(frozen=True)
class YearSoFar:
    year: int
    through: date  # the last day counted
    workouts: int
    distance_m: float
    moving_s: int


@dataclass(frozen=True)
class SportCard:
    sport: str
    measure: str  # DISTANCE or MOVING_TIME
    weeks: tuple[tuple[date, WeekTotals], ...]  # ``CARD_WEEKS``: each Monday and its totals, oldest first
    this_year: YearSoFar
    last_year: YearSoFar
    latest: Workout


@dataclass(frozen=True)
class WeightCard:
    day: date
    kilograms: float
    four_weeks: tuple[date, float] | None  # as ``weight.Weights``: since which day, and how much
    twelve_weeks: tuple[date, float] | None


@dataclass(frozen=True)
class SleepCard:
    of: sleep_page.Card


@dataclass(frozen=True)
class Suggestion:
    key: str
    show: bool  # False: to hide its card
    count: int  # to show: the weeks with a workout, or the days with a weight or a night; to hide: 0


@dataclass(frozen=True)
class Cards:
    cards: tuple[SportCard | WeightCard | SleepCard, ...]  # in the order he added them
    choices: tuple[tuple[str, bool], ...]  # every card he can have, or has: its key, and whether it is shown
    suggestion: Suggestion | None
    unreadable_weights: int = 0  # so many of the scale's weights can't be opened (``weight.Weights``)


# ------------------------------------------------------------------ what is suggested


def suggest(*, today: date, trained: Iterable[tuple[str, date]], weighed: Collection[date],
            shown: Collection[str], quiet: Collection[str], seen: Collection[str] = (),
            slept: Collection[date] = (), sure_of_sports: bool = True, sure_of_weight: bool = True,
            sure_of_sleep: bool = True) -> Suggestion | None:
    """The one suggestion for ``today``, or None (the module's text says the rules).

    ``trained``: the family and the local day of every workout that counts, at least since the Monday
    ``ROUTINE_WEEKS`` weeks before this week's. ``weighed``, ``slept``: the days with a weight, and with a
    night, as far back. ``shown``:
    the keys of his cards. ``quiet``: the keys nothing may be said about now. ``seen``: the sports he can see
    a workout of in those weeks, whether it counts or not: none of them is said to have none. ``sure_of_...``:
    False while what is known of them may be wrong or not all there."""
    this = week_start(today)
    since = this - ROUTINE_WEEKS * WEEK  # the full weeks from here, and this one, are looked at for "to hide"
    weeks: dict[str, set[date]] = {}
    workouts: dict[str, int] = {}
    last: dict[str, date] = {}
    busy: set[date] = set()
    for family, day in trained:
        last[family] = max(day, last.get(family, day))
        start = week_start(day)
        if since <= start < this:
            busy.add(start)
        if since < start <= this:
            weeks.setdefault(family, set()).add(start)
            workouts[family] = workouts.get(family, 0) + 1
    sports = [key for key in HOME_CARD_SPORTS if key not in quiet and sure_of_sports]
    measured = [(key, of_days) for key, of_days, sure in (
        (HOME_CARD_WEIGHT, weighed, sure_of_weight), (HOME_CARD_SLEEP, slept, sure_of_sleep))
        if key not in quiet and sure]
    often = [key for key in sports if key not in shown and len(weeks.get(key, ())) >= SHOW_WEEKS]
    if often:
        best = max(often, key=lambda key: (len(weeks[key]), workouts[key]))  # the first of equal ones
        return Suggestion(best, True, len(weeks[best]))
    for key, of_days in measured:
        found = sum(since < week_start(day) <= this for day in of_days)
        if key not in shown and found >= SHOW_DAYS:
            return Suggestion(key, True, found)
    if len(busy) < BUSY_WEEKS:  # away, or ill: nothing is hidden for that
        return None
    # A sport with nothing in those weeks: whatever he did in the busy ones was something else.
    for key in sports:
        if key in shown and key not in seen and (key not in last or last[key] < since):
            return Suggestion(key, False, 0)
    for key, of_days in measured:
        if key in shown and all(day < since for day in of_days):
            return Suggestion(key, False, 0)
    return None


def quiet_keys(said: Mapping[str, datetime], now: datetime) -> frozenset[str]:
    """The keys he said something about less than ``QUIET_DAYS`` ago. (A moment of the future was written by
    a wrong clock: as quiet as one just as far in the past.)"""
    return frozenset(key for key, at in said.items() if abs(now - at) < timedelta(days=QUIET_DAYS))


# ------------------------------------------------------------------ the cards


def same_day_last_year(day: date) -> date:
    """29 February has none: 28 February."""
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return date(day.year - 1, 2, 28)


def read(athlete_id: int, *, now: datetime, home: tzinfo, recent: Sequence[Workout], sure_of_sports: bool,
         sure_of_weight: bool, sure_of_sleep: bool, slept: sleep_page.ForHome) -> Cards:
    """``recent``: the workouts from the Monday ``CARD_WEEKS - 1`` weeks before this week's on, up to its
    Sunday (``activities_read.between``), "Not training" ones included. Six queries: his cards, what he said,
    the newest workout of each sport, the workouts of the two years, his weights (two)."""
    today = now.astimezone(home).date()
    chosen = tuple(HomeCard.objects.of(athlete_id).order_by("id").values_list("key", flat=True))
    said = dict(HomeSnooze.objects.of(athlete_id).values_list("key", "at"))
    latest = {w.sport: w for w in activities_read.latest_of_each_sport(athlete_id, home=home)
              if w.sport in HOME_CARD_SPORTS}
    years = _years(athlete_id, today, home)
    weights = weight.read(athlete_id, home=home)
    counted = [w for w in recent if not w.not_training]
    has_data = {*latest, *((HOME_CARD_WEIGHT,) if weights.days else ()),
                *((HOME_CARD_SLEEP,) if slept.card is not None else ())}
    cards: list[SportCard | WeightCard | SleepCard] = []
    for key in (key for key in chosen if key in has_data):
        if key == HOME_CARD_WEIGHT:
            cards.append(WeightCard(
                weights.days[-1], weights.kilograms[-1], weights.four_weeks,
                engine_weight.change(weights.days, weights.smoothed, engine_weight.TWELVE_WEEKS)))
        elif key == HOME_CARD_SLEEP:
            assert slept.card is not None
            cards.append(SleepCard(slept.card))
        else:
            cards.append(_sport_card(key, today, [w for w in counted if w.sport == key], years.get(key, []),
                                     latest[key]))
    # Marked "Not training", or dated tomorrow (a trip east) and so after the weeks of ``recent``.
    since = week_start(today) - ROUTINE_WEEKS * WEEK
    seen = {w.sport for w in (*recent, *latest.values()) if w.day >= since}
    return Cards(
        cards=tuple(cards),
        # One he has stays in the list when its data is gone, so he can still take it away.
        choices=tuple((key, key in chosen) for key in HOME_CARD_KEYS if key in has_data or key in chosen),
        suggestion=suggest(today=today, trained=[(w.sport, w.day) for w in counted], weighed=weights.days,
                           shown=[key for key in chosen if key in has_data],
                           quiet=quiet_keys(said, now), seen=seen, sure_of_sports=sure_of_sports,
                           slept=slept.slept, sure_of_weight=sure_of_weight and not weights.unreadable,
                           sure_of_sleep=sure_of_sleep and not slept.unreadable
                           and slept.now.situation is not sleep_page.Situation.REFUSED),
        unreadable_weights=weights.unreadable)


@dataclass(frozen=True)
class _Counted:
    """A workout of the last two years, as the totals of the page Records count it."""

    day: date
    distance_m: float | None
    moving_s: int


def _years(athlete_id: int, today: date, home: tzinfo) -> dict[str, list[_Counted]]:
    """The workouts of last year and this one, by sport: the rows and the days ``records_read.totals`` adds
    up."""
    since = datetime.combine(date(today.year - 1, 1, 1), time.min, tzinfo=UTC) - MARGIN
    until = datetime.combine(date(today.year + 1, 1, 1), time.min, tzinfo=UTC) + MARGIN
    rows = (BestEffort.objects.of(athlete_id).filter(is_training("activity__"), start__gte=since,
                                                     start__lt=until)
            .values_list("family", "start", "utc_offset_min", "distance_m", "moving_s"))
    found: dict[str, list[_Counted]] = {}
    for family, start, offset, distance, moving in rows:
        day = local_day(start, offset, home)
        if today.year - 1 <= day.year <= today.year:
            found.setdefault(family, []).append(_Counted(day, distance, moving))
    return found


def _sport_card(sport: str, today: date, recent: Sequence[Workout], two_years: Sequence[_Counted],
                latest: Workout) -> SportCard:
    this = week_start(today)
    weeks = []
    for n in range(CARD_WEEKS - 1, -1, -1):
        start = this - n * WEEK
        weeks.append((start, calendar_read.week_totals(
            tuple(w for w in recent if week_start(w.day) == start))))
    # The whole of this year's workouts, as Records' total of it: one dated tomorrow (a trip east) is in it.
    this_year = [w for w in two_years if w.day.year == today.year]
    until = same_day_last_year(today)
    last_year = [w for w in two_years if w.day.year == today.year - 1 and w.day <= until]
    distances = [w.distance_m for w in two_years] or [latest.distance_m]
    with_distance = sum(distance is not None and distance > 0 for distance in distances)
    return SportCard(
        sport=sport, measure=DISTANCE if 2 * with_distance >= len(distances) else MOVING_TIME,
        weeks=tuple(weeks), this_year=_so_far(today.year, today, this_year),
        last_year=_so_far(today.year - 1, until, last_year), latest=latest)


def _so_far(year: int, through: date, workouts: Sequence[_Counted]) -> YearSoFar:
    return YearSoFar(year, through, len(workouts),
                     math.fsum(w.distance_m for w in workouts if w.distance_m is not None),
                     sum(w.moving_s for w in workouts))


# ------------------------------------------------------------------ what he says


def set_card(athlete: Athlete, key: str, shown: bool, *, now: datetime) -> None:
    """Shows or hides a card. Asked again it changes nothing: the card keeps its place, and the quiet time
    does not begin again. A change is his word on the card, so its suggestion is quiet (``QUIET_DAYS``)."""
    _known(key)
    with transaction.atomic():
        if shown:
            _, changed = HomeCard.objects.of(athlete).get_or_create(athlete=athlete, key=key)
        else:
            gone, _ = HomeCard.objects.of(athlete).filter(key=key).delete()
            changed = gone > 0
        if changed:
            not_now(athlete, key, now=now)


def not_now(athlete: Athlete, key: str, *, now: datetime) -> None:
    """Nothing is suggested about this card for ``QUIET_DAYS`` from ``now``."""
    _known(key)
    HomeSnooze.objects.of(athlete).update_or_create(athlete=athlete, key=key, defaults={"at": now})


def is_shown(athlete: Athlete, key: str) -> bool:
    return HomeCard.objects.of(athlete).filter(key=key).exists()


def _known(key: str) -> None:
    if key not in HOME_CARD_KEYS:
        raise ValueError("a card is one of HOME_CARD_KEYS")
