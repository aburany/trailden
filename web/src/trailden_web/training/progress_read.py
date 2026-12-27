"""What the page "Progress" and its lines on Home read (batch 6). Plain functions, no views; nothing here
writes, and nothing is logged.

``progress(athlete, now=...)``: how far his files are read for it, whether the answers are of now, and per
sport what the worker stored (``progress.refresh``), as sentences. **The words are the engine's**
(``verdict_en``, ``why_not_en``, ``reason_en``, ``too_few_en``); the few of this module say what the engine
doesn't know: that the ranges are not shown to fit his past. A sport where they aren't shows its line, no
comparison and no word.

- **No answer while files are to be read**, and none made with other settings: a half of the files could say
  something else.
- **An answer from before a change** (a new Monday, a workout edited or added) is shown, and said to be
  worked out again (``State.UPDATING``).
- A reason that rests on a workout carries its id and day, so the page can link to it. A workout that is
  gone, or no training any more, keeps its sentence and loses the link.

``home_lines(athlete, now=...)``: one line per sport that has a word now. Nothing for answers older than two
weeks (the worker is down: the page says why).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from enum import StrEnum

from trailden_engine.days import local_day
from trailden_engine.progress import (
    Comparison,
    LevelPoint,
    Reason,
    SportAnswer,
    reason_en,
    too_few_en,
    verdict_en,
    why_not_en,
)
from trailden_engine.progress.answer import CANT_SAY, LINE_ONLY, R_WORKOUT
from trailden_engine.progress.backtest import TOO_LITTLE
from trailden_engine.progress.settings import (
    HIKE_CLIMB_HR,
    RIDE_CLIMB_HR,
    RIDE_POWER_HR,
    RUN_HR,
    SWIM_PACE,
    UNTOLD,
)
from trailden_web.core.models import Athlete
from trailden_web.training import days
from trailden_web.training import progress as made
from trailden_web.training.freshness_read import recompute_alive
from trailden_web.training.models import Activity, ProgressAnswers, is_training
from trailden_web.training.watch_values import FilesRead

HOME_AS_OF = timedelta(days=14)

_MEASURED = {
    RUN_HR: "Your speed at the same heart rate, with the hills taken out.",
    RIDE_POWER_HR: "Your power at the same heart rate.",
    RIDE_CLIMB_HR: "How strongly you ride uphill at the same heart rate.",
    HIKE_CLIMB_HR: "How strongly you walk uphill at the same heart rate.",
}
_STROKES = {"freestyle": "front crawl", "breaststroke": "breaststroke", "backstroke": "backstroke",
            "butterfly": "butterfly"}
LINE_WITHOUT_WORDS = "Your level over the years."
NO_WORDS_TOO_LITTLE = ("There are too few workouts to check the ranges on your own past, so there is no word "
                       "for this sport.")
NO_WORDS_MISSED = ("Checked on your own past, these ranges were too narrow too often. So there is no word "
                   "for this sport, and the true range is wider than the one drawn.")


class State(StrEnum):
    CURRENT = "current"  # with no sport in it: no workout to compare
    UPDATING = "updating"  # there are answers, from before a change: the worker works them out again
    WAITING = "waiting"  # there are none to show yet


@dataclass(frozen=True)
class Why:
    text: str
    activity_id: int | None = None  # the workout it rests on
    day: date | None = None


@dataclass(frozen=True)
class Compared:
    against: str
    words: str
    has_word: bool
    why_not: str | None
    change: float | None  # percent; up is better (faster)
    low: float | None
    high: float | None
    reasons: tuple[Why, ...]


@dataclass(frozen=True)
class Point:
    day: date
    change: float | None  # None: too few workouts around that day
    low: float | None
    high: float | None


@dataclass(frozen=True)
class SportProgress:
    family: str
    headline: str
    has_word: bool
    measured: str
    pace: bool  # a pace (faster, slower), not an output at the same effort (better, worse)
    told_for: date  # the day that is 0 %
    line: tuple[Point, ...]
    pace_s_per_100m: float | None
    comparisons: tuple[Compared, ...]
    no_words: str | None  # the ranges are not shown to fit his past: why there is no word
    notes: tuple[str, ...]


@dataclass(frozen=True)
class ProgressPage:
    files: FilesRead
    files_left: int
    state: State
    as_of: date | None  # the Monday the answers are of
    sports: tuple[SportProgress, ...]  # the most trained of the last year first
    too_few: tuple[tuple[str, str], ...]  # (family, the sentence)


def progress(athlete: Athlete, *, now: datetime) -> ProgressPage:
    """Everything the page shows, for the moment ``now`` (aware)."""
    home = days.home_zone_of(athlete)
    left = made.unread(athlete).count()
    if left:
        files = FilesRead.READING if recompute_alive(athlete.pk).exists() else FilesRead.UNREAD
        return ProgressPage(files, left, State.WAITING, None, (), ())
    stored = ProgressAnswers.objects.of(athlete).first()
    if stored is None or stored.made_with != made.MADE_WITH:
        waits = Activity.objects.of(athlete).filter(is_training()).exists()  # nobody looks without a workout
        return ProgressPage(FilesRead.READ, 0, State.WAITING if waits else State.CURRENT, None, (), ())
    as_of = made.monday(now, home)
    current = stored.as_of == as_of and stored.made_from == made.made_from(athlete, as_of)
    answers = [(SportAnswer.from_dict(sport["answer"]), sport) for sport in stored.data["sports"]]
    links = _workouts(athlete, [answer for answer, _ in answers], home)
    sports = tuple(_sport(answer, sport["line"], sport["pace_s_per_100m"], sport["doubts"], links, home)
                   for answer, sport in answers if answer.level is not None)
    return ProgressPage(
        files=FilesRead.READ, files_left=0, state=State.CURRENT if current else State.UPDATING,
        as_of=stored.as_of.astimezone(home).date(), sports=sports,
        too_few=tuple((answer.family, too_few_en(answer.family)) for answer, _ in answers
                      if answer.level is None))


def _workouts(athlete: Athlete, answers: Iterable[SportAnswer], home: tzinfo
              ) -> dict[tuple[str, datetime], tuple[int, date]]:
    """The workouts the reasons rest on, by sport and start. One query."""
    starts = {datetime.fromisoformat(str(reason.values["start"]))
              for answer in answers for comparison in answer.comparisons for reason in comparison.reasons
              if reason.code == R_WORKOUT}
    rows = (Activity.objects.of(athlete).filter(is_training(), start_time__in=starts)
            .values_list("id", "start_time", "utc_offset_min", "progress__family"))
    return {(family, start): (pk, local_day(start, offset, home)) for pk, start, offset, family in rows}


def _sport(answer: SportAnswer, line: Sequence[dict[str, object]], pace: float | None,
           doubts: Sequence[str], links: dict[tuple[str, datetime], tuple[int, date]], home: tzinfo
           ) -> SportProgress:
    level = answer.level
    assert level is not None
    no_words = None if not doubts else NO_WORDS_TOO_LITTLE if TOO_LITTLE in doubts else NO_WORDS_MISSED
    told = made.headline(answer.comparisons)
    if no_words is not None:
        told, words = None, LINE_WITHOUT_WORDS
    else:
        words = verdict_en(told) if told is not None else why_not_en(LINE_ONLY)
    comparisons = () if no_words is not None else tuple(
        _compared(c, answer.family, links) for c in answer.comparisons)
    return SportProgress(
        family=answer.family, headline=words, has_word=told is not None and told.verdict != CANT_SAY,
        measured=_measured(level.kind, level.group), pace=level.kind == SWIM_PACE,
        told_for=level.now.astimezone(home).date(),
        line=tuple(_point(LevelPoint.from_dict(p), home) for p in line), pace_s_per_100m=pace,
        comparisons=comparisons, no_words=no_words, notes=tuple(reason_en(n) for n in answer.notes))


def _measured(kind: str, group: str) -> str:
    if kind != SWIM_PACE:
        return _MEASURED[kind]
    pool, stroke = group.split("|")
    told = "" if stroke == UNTOLD else f", {_STROKES[stroke]}"
    return f"Your pace in a {float(pool):.4g} m pool{told}."


def _point(point: LevelPoint, home: tzinfo) -> Point:
    return Point(point.day.astimezone(home).date(), point.change, point.low, point.high)


def _compared(found: Comparison, family: str, links: dict[tuple[str, datetime], tuple[int, date]]
              ) -> Compared:
    return Compared(
        against=found.against, words=verdict_en(found), has_word=found.verdict != CANT_SAY,
        why_not=None if found.why_not is None else why_not_en(found.why_not),
        change=found.change, low=found.low, high=found.high,
        reasons=tuple(_why(reason, family, links) for reason in found.reasons))


def _why(reason: Reason, family: str, links: dict[tuple[str, datetime], tuple[int, date]]) -> Why:
    if reason.code != R_WORKOUT:
        return Why(reason_en(reason))
    found = links.get((family, datetime.fromisoformat(str(reason.values["start"]))))
    return Why(reason_en(reason), *(found or (None, None)))


def home_lines(athlete: Athlete | int, *, now: datetime) -> tuple[tuple[str, str], ...]:
    """(family, the sentence) of every sport that has a word now, the most trained first."""
    if made.unread(athlete).exists():
        return ()
    found = (ProgressAnswers.objects.of(athlete).filter(made_with=made.MADE_WITH, as_of__gt=now - HOME_AS_OF)
             .values_list("data__home", flat=True).first())
    return tuple((line["family"], line["words"]) for line in found or ())


__all__ = ["Compared", "Point", "ProgressPage", "SportProgress", "State", "Why", "home_lines",
           "progress"]
