"""The fixed words of the training app: kinds, statuses and error codes. Stored as they are; never free text.

An error is stored as one of these codes, never as an exception's text: a library's message can quote a value
from a file (a position, a name, a serial number) or a path.
"""

from __future__ import annotations

from enum import StrEnum

from trailden_engine.errors import ErrorCode
from trailden_engine.load.codes import FAMILIES, Confidence
from trailden_engine.load.thresholds import ALL_KEYS, ENTRY_BASES
from trailden_engine.model import SourceFormat


class ConnectionKind(StrEnum):
    """Where files come from (named in the plan)."""

    MADE_UP = "made_up"
    FILE_UPLOAD = "file_upload"
    STRAVA_ARCHIVE = "strava_archive"
    GARMIN_EXPORT = "garmin_export"
    GARMIN_API = "garmin_api"


class BatchStatus(StrEnum):
    STORING = "storing"  # files are still being added
    PROCESSING = "processing"  # closed: some files wait for their job
    DONE = "done"  # closed: every file was processed or failed


class RawFileStatus(StrEnum):
    WAITING = "waiting"  # stored, its job has not run yet
    PROCESSED = "processed"  # read: it gave an activity
    FAILED = "failed"  # refused: error_code says why; no activity


class StoreError(StrEnum):
    """Our own codes, next to the engine's (``ErrorCode``)."""

    RAW_FILE_MISSING = "raw_file_missing"  # the stored file is not where its row says
    RAW_FILE_CHANGED = "raw_file_changed"  # the stored file no longer has the sha256 of its row


# Every code a RawFile may carry: the engine's and ours.
ERROR_CODES: tuple[str, ...] = (*(code.value for code in ErrorCode), *(code.value for code in StoreError))

FORMATS: tuple[str, ...] = tuple(f.value for f in SourceFormat)
# An empty format: the loader refused the bytes before it could tell what they are.
FORMAT_UNKNOWN = ""

# Which parts of an activity a source gave (ActivitySource.fields). A file gives all of them; a later source
# (a Strava title, a Garmin summary) may give only some.
SOURCE_FIELDS: tuple[str, ...] = ("start_time", "sport", "indoor", "summary", "streams")

# Why a record is in its workout: the merge's tier codes (``training.merge``), stored on the link
# (``ActivitySource.tier`` for a file, ``SourceRecord.tier`` for an entry without a file).
TIER_ALONE = "alone"  # the workout's only record (or only content)
TIER_SAME_BYTES = "same_bytes"  # the same sha256 in two exports: one stored file (never stored on a link)
TIER_SAME_FILE_ID = "same_file_id"  # the same FIT file_id (serial number and time created), other bytes
TIER_ENTERED_PAIR = "entered_pair"  # two entries without a file, of two sources, that match
# The same workout twice in one export (importer part 4b): two files, or two entries without a file, of one
# source, the same family, whose times meet and whose starts are at most 2 minutes apart.
TIER_SAME_SOURCE_TWICE = "same_source_twice"
TIERS: tuple[str, ...] = (TIER_ALONE, TIER_SAME_BYTES, TIER_SAME_FILE_ID, TIER_SAME_SOURCE_TWICE,
                          TIER_ENTERED_PAIR)
FILE_TIERS: tuple[str, ...] = (TIER_ALONE, TIER_SAME_FILE_ID, TIER_SAME_SOURCE_TWICE)
RECORD_TIERS: tuple[str, ...] = (TIER_ALONE, TIER_ENTERED_PAIR, TIER_SAME_SOURCE_TWICE)

# The report of an import batch: counts under these keys, and the error codes of its failed files.
REPORT_COUNTS: tuple[str, ...] = ("received", "new", "duplicate", "processed", "failed", "waiting")

# What the athlete said about a workout's records (``ActivityEdit.records_choice``, swim records fix part 2).
RECORDS_AS_THEY_ARE = ""  # nothing said: the workout's records count, and the check may list it
RECORDS_FINE = "fine"  # "It's fine": he checked it, its records are real (they count; no longer checked)
RECORDS_LEFT_OUT = "left_out"  # "Leave out": in no record (totals, streaks, load and its own page keep it)
RECORDS_CHOICES: tuple[str, ...] = (RECORDS_AS_THEY_ARE, RECORDS_FINE, RECORDS_LEFT_OUT)

THRESHOLD_KEYS: tuple[str, ...] = ALL_KEYS
THRESHOLD_BASES: tuple[str, ...] = ENTRY_BASES
CONFIDENCES: tuple[str, ...] = tuple(c.value for c in Confidence)
SPORT_FAMILIES: tuple[str, ...] = FAMILIES


def choices(values: tuple[str, ...]) -> list[tuple[str, str]]:
    """Django choices from fixed words: the stored value is the label."""
    return [(value, value) for value in values]
