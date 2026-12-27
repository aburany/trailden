"""``GET progress``: the page "Progress" in one answer (``training/progress_read.py``): per sport one
sentence, the level over the years, the comparisons with their reasons, and what the numbers can't see.

The sentences are the server's (most of them the engine's), so there is one place for them. Every change is in
percent against ``told_for``, up is always better or faster. It changes nothing and takes no input.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from django.http import HttpRequest
from ninja import Router, Schema

from trailden_web import clock
from trailden_web.api.core import as_known, athlete, log_unknown
from trailden_web.api.schemas import Sport, responses
from trailden_web.training import progress_read

router = Router(tags=["progress"])


class ProgressFiles(StrEnum):
    """How far his files are read for this. Only ``read`` gives answers."""

    READ = "read"
    READING = "reading"  # a recompute of this athlete waits or runs (after the update that brought this)
    UNREAD = "unread"  # some are left, and nothing reads them now: the look of every hour goes on


class ProgressState(StrEnum):
    CURRENT = "current"
    UPDATING = "updating"  # the answers are from before a change: the worker makes new ones
    NEW_WEEK = "new_week"  # the same, and only the Monday is another one
    WAITING = "waiting"  # none to show yet


class ProgressAgainst(StrEnum):
    DAYS_90 = "90_days"
    A_YEAR = "a_year"
    THREE_YEARS = "three_years"
    FIVE_YEARS = "five_years"


class ProgressReason(Schema):
    text: str
    workout_id: int | None  # the workout it rests on: /workouts/<id>
    day: date | None  # its day


class ProgressComparison(Schema):
    against: ProgressAgainst
    words: str  # "Faster than a year ago.", "Can't tell if you are better than a year ago."
    has_word: bool
    why_not: str | None  # why there is no word
    change: float | None  # percent; None: too few workouts to work one out
    low: float | None  # the range that holds the truth 4 times in 5
    high: float | None
    reasons: list[ProgressReason]


class ProgressLine(Schema):
    """``days``, ``changes``, ``lows`` and ``highs`` go together, oldest first, two weeks apart; the last one
    is ``told_for``. None: too few workouts around that day (a gap)."""

    days: list[date]
    changes: list[float | None]
    lows: list[float | None]
    highs: list[float | None]


class ProgressSport(Schema):
    sport: Sport
    headline: str
    has_word: bool
    measured: str  # what the line is of
    pace: bool  # True: a pace (up is faster); False: output at the same effort (up is better)
    told_for: date  # the day that is 0 %: this Monday, or the last workouts when they are longer ago
    line: ProgressLine
    pace_s_per_100m: float | None  # swims: the middle pace of the 90 days before ``told_for``
    comparisons: list[ProgressComparison]  # empty: this sport is never compared, or ``no_words``
    no_words: str | None  # the ranges are not shown to fit his own past
    notes: list[str]  # what the numbers can't see, a break: always shown


class ProgressTooFew(Schema):
    sport: Sport
    text: str


class Progress(Schema):
    files: ProgressFiles
    files_left: int
    state: ProgressState
    failing: bool  # the answers have been due for more than a day, or the files to be read for them
    as_of: date | None  # the Monday the answers are of: only workouts before it count
    sports: list[ProgressSport]  # the most trained of the last year first
    too_few: list[ProgressTooFew]


@router.get("/progress", operation_id="progress", response=responses(Progress))
def progress(request: HttpRequest) -> Progress:
    found = progress_read.progress(athlete(request), now=clock.now())
    sports = [(s, known) for s in found.sports if (known := as_known(Sport, s.family)) is not None]
    too_few = [(text, known) for family, text in found.too_few
               if (known := as_known(Sport, family)) is not None]
    log_unknown("progress", "sport",
                len(found.sports) + len(found.too_few) - len(sports) - len(too_few))
    return Progress(
        files=ProgressFiles(found.files.value), files_left=found.files_left,
        state=ProgressState(found.state.value), failing=found.failing, as_of=found.as_of,
        sports=[_sport(s, known) for s, known in sports],
        too_few=[ProgressTooFew(sport=known, text=text) for text, known in too_few])


def _sport(found: progress_read.SportProgress, sport: Sport) -> ProgressSport:
    return ProgressSport(
        sport=sport, headline=found.headline, has_word=found.has_word, measured=found.measured,
        pace=found.pace, told_for=found.told_for,
        line=ProgressLine(days=[p.day for p in found.line], changes=[_short(p.change) for p in found.line],
                          lows=[_short(p.low) for p in found.line],
                          highs=[_short(p.high) for p in found.line]),
        pace_s_per_100m=found.pace_s_per_100m,
        comparisons=[ProgressComparison(
            against=ProgressAgainst(c.against), words=c.words, has_word=c.has_word, why_not=c.why_not,
            change=_short(c.change), low=_short(c.low), high=_short(c.high),
            reasons=[ProgressReason(text=r.text, workout_id=r.activity_id, day=r.day) for r in c.reasons])
            for c in found.comparisons],
        no_words=found.no_words, notes=list(found.notes))


def _short(percent: float | None) -> float | None:
    """Two decimals: the page shows whole per cents, and the line stays small."""
    return None if percent is None else round(percent, 2)
