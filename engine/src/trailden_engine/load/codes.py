"""The fixed words of the load code: methods, confidence, reason codes and the cascade per sport family.

Everything a result says about itself is one of these codes (or a number), never free text, so a result is
safe to store and to paste.
"""

from __future__ import annotations

from enum import StrEnum


class Method(StrEnum):
    """The ways to turn one activity into points. Not every method fits every sport."""

    POWER = "power"  # cycling: normalised power / FTP
    GRADE_ADJUSTED_PACE = "grade_adjusted_pace"  # running: grade-adjusted speed / critical speed
    SWIM_PACE = "swim_pace"  # swimming: speed / CSS
    HEART_RATE = "heart_rate"  # Banister TRIMP, scaled to the threshold heart rate
    RPE = "rpe"  # strength: session-RPE (Foster) x minutes
    FALLBACK = "fallback"  # minutes x a default per sport


class Confidence(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    @property
    def rank(self) -> int:
        return _RANK[self.value]


_RANK = {"low": 0, "medium": 1, "high": 2}


def lowest(*values: Confidence) -> Confidence:
    """The weakest of the given confidences (a chain is as strong as its weakest link)."""
    return min(values, key=lambda c: c.rank)


def lower_by_one(value: Confidence) -> Confidence:
    return {Confidence.HIGH: Confidence.MEDIUM, Confidence.MEDIUM: Confidence.LOW,
            Confidence.LOW: Confidence.LOW}[value]


class Reason(StrEnum):
    """Why a method was not possible, or why its answer is weaker than it could be."""

    MISSING_THRESHOLD = "missing_threshold"  # the threshold set has no value for it
    INVALID_THRESHOLD = "invalid_threshold"  # the values don't fit together (e.g. threshold HR above max HR)
    ASSUMED_RESTING_HR = "assumed_resting_hr"  # resting heart rate is a default, not a measured value
    CADENCE_LOCK = "cadence_lock"  # wrist heart rate followed the step rate in this activity
    GPX_ALTITUDE = "gpx_altitude"  # altitude from a GPX file (GPS height, not barometric)
    GRADE_ASSUMED_FLAT = "grade_assumed_flat"  # outdoors, but the file has no altitude: grade 0
    INDOOR_GRADE_FLAT = "indoor_grade_flat"  # indoor or treadmill: grade 0
    TOO_FEW_VALID_SECONDS = "too_few_valid_seconds"
    SOME_SECONDS_MISSING = "some_seconds_missing"  # used, but under 98 % of the active seconds had data
    NO_POWER_DATA = "no_power_data"
    NO_SPEED_DATA = "no_speed_data"
    NO_HEART_RATE_DATA = "no_heart_rate_data"
    NO_RPE = "no_rpe"  # no rating was given for this activity
    RPE_OUT_OF_RANGE = "rpe_out_of_range"
    THRESHOLD_LOW_CONFIDENCE = "threshold_low_confidence"  # an estimated threshold the history is unsure of
    THRESHOLDS_BACK_DATED = "thresholds_back_dated"  # the threshold was first estimated after this activity
    NOT_THE_SPORT_METHOD = "not_the_sport_method"  # `fixed` mode: the fixed method was impossible here
    FALLBACK_DEFAULT_RATE = "fallback_default_rate"  # points from a default rate, not from the data
    RPE_CALIBRATION_GUESS = "rpe_calibration_guess"  # "an hour at RPE 7 is threshold" is a guess


class CleaningRule(StrEnum):
    """Counts left by the cleaning rules (seconds each rule removed or flagged)."""

    HR_IMPOSSIBLE = "hr_impossible"
    HR_COLD_START_SPIKE = "hr_cold_start_spike"
    HR_CADENCE_LOCK = "hr_cadence_lock"
    POWER_IMPOSSIBLE = "power_impossible"
    GRADE_CLAMPED = "grade_clamped"  # seconds whose grade was cut to Minetti's range
    GRADE_UNKNOWN = "grade_unknown"  # seconds with too little distance around them: grade 0


# Order matters: `cascade` takes the first possible method in this order.
CASCADE: dict[str, tuple[Method, ...]] = {
    "ride": (Method.POWER, Method.HEART_RATE, Method.FALLBACK),
    "run": (Method.GRADE_ADJUSTED_PACE, Method.HEART_RATE, Method.FALLBACK),
    "swim": (Method.SWIM_PACE, Method.HEART_RATE, Method.FALLBACK),
    "walk_hike": (Method.HEART_RATE, Method.FALLBACK),
    "ski": (Method.HEART_RATE, Method.FALLBACK),
    "row": (Method.HEART_RATE, Method.FALLBACK),
    "other": (Method.HEART_RATE, Method.FALLBACK),
    "multisport": (Method.HEART_RATE, Method.FALLBACK),
    "strength": (Method.RPE, Method.FALLBACK),  # never heart rate
}

FAMILIES: tuple[str, ...] = tuple(CASCADE)

# Heart-rate thresholds are kept per group: running and cycling heart rates differ.
HR_GROUPS: tuple[str, ...] = ("run", "ride", "swim", "other")


def hr_group(family: str) -> str:
    return family if family in ("run", "ride", "swim") else "other"


def cascade_for(family: str) -> tuple[Method, ...]:
    return CASCADE.get(family, CASCADE["other"])
