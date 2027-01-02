"""The fixed words of the training app: kinds, statuses and error codes. Stored as they are; never free text.

An error is stored as one of these codes, never as an exception's text: a library's message can quote a value
from a file (a position, a name, a serial number) or a path.
"""

from __future__ import annotations

from enum import StrEnum

from trailden_connectors.errors import ErrorCode as ConnectorCode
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

# The years a workout may start in. A file or a row that says another year is refused (a file as
# ``invalid_input``): the fitness rows go from his first day to his last, and one workout in the year 9999
# makes millions of them, more than the worker has memory for. Wide on purpose: a watch whose clock was reset
# writes 1989 or 1990, and his workout still comes in.
FIRST_YEAR, LAST_YEAR = 1970, 2099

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


class WeightSource(StrEnum):
    WITHINGS = "withings"  # his scale, through Withings
    TYPED = "typed"  # typed in on the page "Weight": his own word


class HealthKind(StrEnum):
    """What he types in on the page "Health" (``HealthEntry.kind``)."""

    HEIGHT = "height"
    BLOOD_PRESSURE = "blood_pressure"
    CHOLESTEROL = "cholesterol"
    BLOOD_SUGAR = "blood_sugar"
    SMOKING = "smoking"
    FOOD = "food"


# How the last fetch of his weights ended (``WithingsLink.result``): our words, then the connector's codes.
WITHINGS_NOTHING_YET = ""
WITHINGS_OK = "ok"
WITHINGS_RUNNING = "running"  # in the status report only: a fetch is going on
WITHINGS_STOPPED = "stopped"  # the worker was stopped in the middle: it goes on when it is back
WITHINGS_LOGIN_LOST = "login_lost"  # the login's file is gone or unreadable: he connects again
WITHINGS_LOGIN_NOT_SAVED = "login_not_saved"  # a new login could not be written to the disk
WITHINGS_NO_STORAGE_KEY = "no_storage_key"  # the server's encryption key is missing: nothing was asked
WITHINGS_CUT_OFF = "cut_off"  # the fetch never ended: the worker was killed in the middle
WITHINGS_NOT_BELIEVED = "list_not_believed"  # most of the weights we have are missing from the list
WITHINGS_NIGHTS_NOT_BELIEVED = "nights_not_believed"  # the same, of the nights
WITHINGS_INTERNAL = "internal_error"
WITHINGS_RESULTS: tuple[str, ...] = (
    WITHINGS_NOTHING_YET, WITHINGS_OK, WITHINGS_RUNNING, WITHINGS_STOPPED, WITHINGS_LOGIN_LOST,
    WITHINGS_LOGIN_NOT_SAVED, WITHINGS_NO_STORAGE_KEY, WITHINGS_CUT_OFF, WITHINGS_NOT_BELIEVED,
    WITHINGS_NIGHTS_NOT_BELIEVED, WITHINGS_INTERNAL, *(code.value for code in ConnectorCode))


# What a fetch counts (``WithingsLink.counts``): numbers only. The last one is no count: the status number in
# the answer that ended it, Withings' own word for what was wrong.
# ``empty``: listed without a weight (what may be left of a deleted one): shown nowhere, as
# ``nights_empty`` and ``nights_unfinished``.
WITHINGS_COUNTS: tuple[str, ...] = (
    "new", "changed", "removed", "doubtful", "others", "odd", "empty", "not_believed", "nights_new",
    "nights_changed", "nights_removed", "nights_others", "nights_odd", "nights_empty", "nights_unfinished",
    "nights_not_believed", "withings_status")


def withings_failure(code: str, stage: str) -> str:
    """What a log says of a failure at Withings: our code and our word for the step. Not the numbers in its
    answer: nothing that comes from Withings is in anything he may paste."""
    return f"FAILED: {code} at {stage}"


def choices(values: tuple[str, ...]) -> list[tuple[str, str]]:
    """Django choices from fixed words: the stored value is the label."""
    return [(value, value) for value in values]


# The cards he can have on Home (``HomeCard.key``, ``HomeSnooze.key``): one for each sport family, one for his
# weight and one for his sleep. Not for "other": it is no sport he could follow. Kept by a check constraint: a
# new one needs a migration.
HOME_CARD_WEIGHT = "weight"
HOME_CARD_SLEEP = "sleep"
HOME_CARD_SPORTS: tuple[str, ...] = tuple(family for family in SPORT_FAMILIES if family != "other")
HOME_CARD_KEYS: tuple[str, ...] = (*HOME_CARD_SPORTS, HOME_CARD_WEIGHT, HOME_CARD_SLEEP)


class SyncResult(StrEnum):
    """How a Garmin sync run ended (``GarminSync.result``). The words after ``INTERNAL`` are the connector's
    own codes (``trailden_connectors.errors.ErrorCode``; a test holds them equal)."""

    NEVER = ""  # no run yet
    OK = "ok"  # everything up to today was looked at
    MORE = "more"  # fine so far; the next run, minutes later, goes on
    STOPPED = "stopped"  # the worker was stopped, or the sync turned off, halfway
    INTERNAL = "internal_error"  # our own fault: the log has the error's class name
    NO_KEY = "no_key"
    KEY_REJECTED = "key_rejected"
    TOKEN_REJECTED = "token_rejected"  # noqa: S105 (a result code)
    FORBIDDEN = "forbidden"
    RATE_LIMITED = "rate_limited"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "service_unavailable"
    HTTP_ERROR = "http_error"
    NETWORK = "network_error"
    BAD_TOKEN = "bad_token"  # noqa: S105 (a result code)
    BAD_RESPONSE = "bad_response"
    RESPONSE_TOO_LARGE = "response_too_large"
    DOWNLOAD_NOT_A_FILE = "download_not_a_file"
    DOWNLOAD_TOO_LARGE = "download_too_large"


# Garmin said no to the key or to us: the sync waits, and longer each time (``garmin_sync``).
SYNC_KEY_REFUSED: tuple[str, ...] = (SyncResult.KEY_REJECTED.value, SyncResult.TOKEN_REJECTED.value,
                                     SyncResult.FORBIDDEN.value)
SYNC_REFUSED: tuple[str, ...] = (*SYNC_KEY_REFUSED, SyncResult.RATE_LIMITED.value)
SYNC_FINE: tuple[str, ...] = (SyncResult.NEVER.value, SyncResult.OK.value, SyncResult.MORE.value,
                              SyncResult.STOPPED.value)

# What a run counted (``GarminSync.counts``).
SYNC_COUNTS: tuple[str, ...] = (
    "listed",  # workouts in Garmin's list, in the days it looked at
    "came",  # new files stored
    "had",  # downloaded, and the same file was here already (from another source)
    "unread",  # stored, but the engine can't read the file (yet)
    "simple",  # came as a workout without a file
    "failed",  # didn't come this time
    "outside",  # of other days than the ones asked for: left out
)


class SyncItemStatus(StrEnum):
    """What is known of a workout in Garmin's list that didn't simply come in (``GarminSyncItem``)."""

    RETRY = "retry"  # it is tried again (``next_try_at``)
    GIVEN_UP = "given_up"  # tried several times: listed on the settings page, tried once more on "Sync now"
    NO_FILE = "no_file"  # Garmin has no recording of it (entered by hand): counted


# Why (``GarminSyncItem.code``): the connector's codes for a download, and our own.
ITEM_NOT_THE_WORKOUT = "not_the_workout"  # the file Garmin sent is of another workout
ITEM_NO_WORKOUT_FILE = "no_workout_file"  # the download holds no workout file
ITEM_BY_HAND = "by_hand"  # Garmin's list marks it as entered by hand
ITEM_NO_SAMPLES = "no_samples"  # its file holds no recording
SYNC_ITEM_CODES: tuple[str, ...] = (
    *(code.value for code in SyncResult if code not in (SyncResult.NEVER, SyncResult.OK, SyncResult.MORE,
                                                        SyncResult.STOPPED, SyncResult.NO_KEY)),
    ITEM_NOT_THE_WORKOUT, ITEM_NO_WORKOUT_FILE, ITEM_BY_HAND, ITEM_NO_SAMPLES)
