"""Do the ranges of the page "Progress" fit this athlete's own past, and what can be compared at all? In
counts, shares and fixed words: safe to paste (``trailden-web progress_check``, on the NAS
``ops/manage.sh progress_check``).

It asks the engine's back-test (``trailden_engine.progress.backtest``) about the very rows the page's answers
are made from, and prints its report as it is, then one plain line per sport: whether the page may use words
for it. That is the engine's ``ranges_fit`` and nothing else: nobody sets it by hand. It reads only: no row is
written, no job queued, no lock taken, no file opened.

Never printed: a value, a date, a place, a name, an id, a serial number, a word of a sensor.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from trailden_engine.progress import WORDS, SportAnswer, SportCheck, backtest
from trailden_engine.progress.backtest import TOO_LITTLE
from trailden_web.core.models import Athlete
from trailden_web.training import days, old_files, progress, progress_read
from trailden_web.training.models import Activity, RawFile, SourceRecord

SPORTS = {"run": "Runs", "ride": "Rides", "swim": "Swims", "walk_hike": "Hikes and walks"}


def check(athlete: Athlete, now: datetime, write: Callable[[str], None]) -> None:
    """Print the report, line by line."""
    mine = Activity.objects.of(athlete)
    left = progress.unread(athlete).count()
    write(f"Workouts: {mine.count()}, without a file {mine.filter(has_file=False).count()}, "
          f"marked Not training {mine.filter(edit__not_training=True).count()}, "
          f"called an e-bike ride by a list {SourceRecord.objects.of(athlete).filter(e_bike=True).count()}")
    lost = RawFile.objects.of(athlete).filter(old_files.given_up()).count()
    if lost:
        write(f"Files that could not be read once more, several times: {lost}. What they would have told is "
              "missing.")
    if left:
        write(f"Files still to be read for this: {left}. The app does it in the background, and goes on "
              "every hour. Run this again when the page Progress shows its answers.")
        return
    as_of = progress.monday(now, days.home_zone_of(athlete))
    markers = progress.markers_before(athlete, as_of)
    if not markers:
        write("No runs, rides, swims, hikes or walks yet.")
        return
    report = backtest(markers, progress.ANSWER_SETTINGS, as_of=as_of)
    for line in report.lines():
        write(line)
    answers = {sport["answer"]["family"]: SportAnswer.from_dict(sport["answer"])
               for sport in progress.work_out(markers, as_of, report)["sports"]}
    write("")
    for sport in report.sports:
        write(f"{SPORTS[sport.family]}: {_verdict(sport, answers[sport.family])}")
    page = progress_read.progress(athlete, now=now)
    write("The page: " + ("its answers have been due for more than a day." if page.failing else {
        progress_read.State.CURRENT: "its answers are of these workouts.",
        progress_read.State.UPDATING: "its answers are being worked out again.",
        progress_read.State.NEW_WEEK: "the answers of this week are being worked out.",
        progress_read.State.WAITING: "its answers are still to be worked out, within the hour.",
    }[page.state]))


def _verdict(sport: SportCheck, answer: SportAnswer) -> str:
    if answer.level is None:
        return "too few to follow. The page says so."
    if not sport.ranges_fit:
        why = "too few workouts to tell" if TOO_LITTLE in sport.doubts else "they were too narrow too often"
        return f"the ranges are not shown to fit your data ({why}). The page shows the line, without words."
    if WORDS[answer.level.kind] is None:
        return "the ranges fit your data. The page shows the line only: this sport never gets a word."
    return "the ranges fit your data. The page may use words."


__all__ = ["check"]
