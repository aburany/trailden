"""Two exports side by side: the time, family and distance of a workout, and the fuzzy rule the merge will
need (importer part 3: the Garmin dry run's compare with Strava's export).

The plan's tiers for "the same workout from two sources" (Appendix F, "Duplicates"): the same sha256 (after
gunzip), then a strong key (the FIT file_id: serial number and time created), then a fuzzy match. The fuzzy
match, as the dry run estimates it here (**our choices**, the merge, part 4, may tighten them):

- the starts at most ``START_WINDOW_S`` (2 min) apart;
- the time both cover at least ``MIN_OVERLAP`` (80 %) of the **longer** of the two (so neither is a short
  piece of the other);
- the same family (the engine's word, from each file);
- the distances within ``DISTANCE_SHARE`` (5 %) of the larger one; two workouts without a distance (or with 0)
  pass; one with a distance and one without does not.
"""

from __future__ import annotations

from dataclasses import dataclass

from trailden_engine.model import Activity

START_WINDOW_S = 120.0
MIN_OVERLAP = 0.8
DISTANCE_SHARE = 0.05


@dataclass(frozen=True)
class WorkoutSpan:
    """A workout's time, family and distance as the engine reads its file (or a list gives them): what the
    compare of two exports needs, and nothing else."""

    start: float  # epoch seconds (UTC)
    elapsed_s: float
    family: str
    distance_m: float | None  # None: none recorded

    @property
    def end(self) -> float:
        return self.start + self.elapsed_s


def span_of(activity: Activity) -> WorkoutSpan:
    """The span of a workout the engine read."""
    summary = activity.summary
    return WorkoutSpan(summary.start_time.timestamp(), summary.elapsed_s, activity.sport_family,
                       summary.distance_m)


def overlap_s(first: WorkoutSpan, second: WorkoutSpan) -> float:
    """The seconds both cover (0 when they don't meet)."""
    return max(0.0, min(first.end, second.end) - max(first.start, second.start))


def _distance_agrees(first: float | None, second: float | None) -> bool:
    one, two = first or 0.0, second or 0.0
    if one <= 0 and two <= 0:
        return True
    if one <= 0 or two <= 0:
        return False
    return abs(one - two) <= DISTANCE_SHARE * max(one, two)


def fuzzy_match(first: WorkoutSpan, second: WorkoutSpan) -> bool:
    """The fuzzy tier (the module's text)."""
    if abs(first.start - second.start) > START_WINDOW_S or first.family != second.family:
        return False
    longer = max(first.elapsed_s, second.elapsed_s)
    if longer <= 0 or overlap_s(first, second) < MIN_OVERLAP * longer:
        return False
    return _distance_agrees(first.distance_m, second.distance_m)
