"""Errors the engine raises, and their pasteable report.

Every failure inside the engine, including any from a third-party library, leaves the engine as an
``EngineError``. Its text and its report hold only a fixed code, the stage, whole-number counts and the
class name of the original exception. No message text from a library ever reaches them, because such
messages can quote values from the file (positions, names, serial numbers).

The original exception stays attached as ``__cause__`` for the full local log, which is never pasted.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from trailden_engine.version import ENGINE_VERSION


class ErrorCode(StrEnum):
    FILE_UNREADABLE = "file_unreadable"
    EMPTY_FILE = "empty_file"
    FILE_TOO_LARGE = "file_too_large"
    DECOMPRESSED_TOO_LARGE = "decompressed_too_large"
    GZIP_CORRUPT = "gzip_corrupt"
    UNKNOWN_FORMAT = "unknown_format"
    FIT_HEADER_INVALID = "fit_header_invalid"
    FIT_INTEGRITY_FAILED = "fit_integrity_failed"
    FIT_DECODE_FAILED = "fit_decode_failed"
    FIT_UNSUPPORTED_FEATURE = "fit_unsupported_feature"
    FIT_TOO_MANY_MESSAGES = "fit_too_many_messages"
    NOT_AN_ACTIVITY = "not_an_activity"
    XML_UNSAFE = "xml_unsafe"
    XML_MALFORMED = "xml_malformed"
    XML_UNEXPECTED_ROOT = "xml_unexpected_root"
    NO_SAMPLES = "no_samples"
    ACTIVITY_TOO_LONG = "activity_too_long"
    INVALID_INPUT = "invalid_input"  # a caller of the load code passed something it must not
    INTERNAL = "internal_error"


class Stage(StrEnum):
    LOAD = "load"
    FIT = "fit"
    GPX = "gpx"
    TCX = "tcx"
    TRACK = "track"
    RESAMPLE = "resample"
    SUMMARY = "summary"
    PREPARE = "prepare"  # load code: cleaning heart rate, speed and grade
    CURVES = "curves"  # load code: mean-maximal curves
    THRESHOLDS = "thresholds"  # load code: thresholds and their history
    POINTS = "points"  # load code: points per activity
    FITNESS = "fitness"  # fitness, fatigue and form from the daily load
    RECORDS = "records"  # best efforts, records, streaks and totals
    ROUTE = "route"  # the route line of a workout, for a map
    CHART = "chart"  # the streams of a workout thinned for a chart
    PROGRESS = "progress"  # "am I getting better?": markers, the level over time, the answer


class EngineError(Exception):
    """A failure with a fixed code. Safe to show and to paste: it never carries values from the file."""

    def __init__(
        self,
        code: ErrorCode,
        stage: Stage,
        counts: Mapping[str, int] | None = None,
        cause: BaseException | None = None,
    ) -> None:
        clean: dict[str, int] = {}
        for key, value in (counts or {}).items():
            # Counts are whole numbers under fixed names chosen in our own code. Anything else could be a
            # value from the file, so it is refused here rather than trusted.
            if not key.isidentifier() or type(value) is not int:
                raise TypeError("EngineError counts must be identifier names with int values")
            clean[key] = value
        self.code = code
        self.stage = stage
        self.counts = clean
        self.cause_type = type(cause).__name__ if cause is not None else None
        super().__init__(self._text())

    def _text(self) -> str:
        parts = [f"{self.code.value} (stage {self.stage.value})"]
        if self.counts:
            parts.append(", ".join(f"{k}={v}" for k, v in sorted(self.counts.items())))
        if self.cause_type:
            parts.append(f"cause {self.cause_type}")
        return "; ".join(parts)

    def report(self) -> dict[str, object]:
        """The pasteable report: codes, counts and class names only."""
        return {
            "error": self.code.value,
            "stage": self.stage.value,
            "counts": dict(sorted(self.counts.items())),
            "cause_type": self.cause_type,
            "engine_version": ENGINE_VERSION,
        }
