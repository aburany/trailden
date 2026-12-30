"""The connection to Withings, seen from the pages: signing in, disconnecting, "Fetch now", and how it goes.
The fetching itself is the worker's (``withings_sync``).

**Signing in.** ``begin`` gives the address to send him to, with a random word (``state``) of which only the
hash is stored, for ten minutes. Withings sends his browser back to ``/withings/return`` with that word and a
code. ``finish`` uses the word up first, whatever comes next, so an answer works once; a word that is wrong,
late or used gets no request to Withings at all. Then it turns the code, which lives 30 seconds, into the
login at once, stores that in its file (``trailden_connectors.withings_login``) and asks for a first fetch.

**Disconnecting** forgets the login here first, whatever Withings says; then Withings is asked, once, to take
the permission back.

**The return address** is this app's own, from the settings, never from the request.

**Without the server's encryption key** nobody is sent to Withings, and an answer from there is not used: the
login could not be stored (``sealing``).

Nothing here logs a value, nor a number of Withings'; a failure is logged as our code for it.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import TypedDict

from django.conf import settings
from django.db import models, transaction
from procrastinate.contrib.django import app
from procrastinate.exceptions import AlreadyEnqueued

from trailden_connectors.errors import ErrorCode
from trailden_connectors.form import FormTransport, post_form
from trailden_connectors.withings import Tokens, WithingsClient, WithingsError, authorize_url
from trailden_connectors.withings_login import LoginFile
from trailden_web.core.models import Athlete
from trailden_web.training import sealing, sleep, weight
from trailden_web.training.codes import (
    WITHINGS_COUNTS,
    WITHINGS_NOT_BELIEVED,
    WITHINGS_OK,
    WITHINGS_RESULTS,
    WITHINGS_RUNNING,
    WeightSource,
    withings_failure,
)
from trailden_web.training.models import BodyMeasurement, MatNight, ScaleWeight, WithingsLink

LOGGER = logging.getLogger("trailden_web.training")

FETCH_TASK = "trailden.withings_fetch"
RETURN_PATH = "/withings/return"
CLIENT_ID, CLIENT_SECRET = "WITHINGS_CLIENT_ID", "WITHINGS_CLIENT_SECRET"

STATE_LIVES = timedelta(minutes=10)
ASK_AGAIN = timedelta(minutes=5)
LOOK_AGAIN = timedelta(minutes=30)
LOOK_AGAIN_IN_TROUBLE = timedelta(hours=3)  # the nights alone fail
RUN_AT_MOST = timedelta(minutes=5)
GO_ON = timedelta(minutes=10)  # a fetch that ended before it was through
FAILING_AFTER = timedelta(days=1)
# Further away than any wait we ever write (Withings' own: a week at most): a clock that was wrong once.
TOO_FAR = timedelta(days=8)


# Nothing is known of what was read of the nights: they are read again from the beginning.
NO_NIGHTS_READ: dict[str, None] = dict.fromkeys(
    ("nights_until", "nights_whole_at", "nights_back_to", "nights_refused_at", "nights_result",
     "nights_failing_since"))


class Refusal(StrEnum):
    """Why nothing was started."""

    NO_KEY = "no_key"  # the two secrets are not set
    NO_STORAGE_KEY = "no_storage_key"  # the server has no encryption key, so nothing may be stored
    NO_ADDRESS = "no_return_address"  # this app has no https address of its own (development)
    NOT_CONNECTED = "not_connected"
    RUNNING = "running"
    WAITING = "waiting"  # Withings said too many requests: until ``hold_until``
    TOO_SOON = "too_soon"
    FILE = "login_file"  # the login's file can't be deleted


class LinkRefused(Exception):
    def __init__(self, code: Refusal) -> None:
        self.code = code
        super().__init__(code.value)


class Told(StrEnum):
    """After a disconnect: does Withings know?"""

    TOLD = "told"  # the permission there is taken back
    NOT_TOLD = "not_told"  # it couldn't be: he takes it back there himself
    NOTHING = "nothing"  # there was no connection


class Ending(StrEnum):
    """How a sign-in ended: the only word that goes into the address he lands on."""

    CONNECTED = "connected"
    DECLINED = "declined"  # he said no, or Withings did
    LATE = "late"  # the word is wrong, used or too old
    NO_KEY = "no_key"
    KEY_REJECTED = "key_rejected"
    CODE_REJECTED = "code_rejected"
    NO_WEIGHT = "no_weight"  # signed in, without the permission for weight
    UNREACHABLE = "unreachable"
    OTHER_ACCOUNT = "other_account"
    NOT_SAVED = "not_saved"
    FAILED = "failed"


_ENDINGS = {
    ErrorCode.NO_KEY: Ending.NO_KEY, ErrorCode.KEY_REJECTED: Ending.KEY_REJECTED,
    ErrorCode.TOKEN_REJECTED: Ending.CODE_REJECTED, ErrorCode.FORBIDDEN: Ending.NO_WEIGHT,
    ErrorCode.NETWORK: Ending.UNREACHABLE, ErrorCode.UNAVAILABLE: Ending.UNREACHABLE,
    ErrorCode.RATE_LIMITED: Ending.UNREACHABLE,
}


def make_client(transport: FormTransport = post_form) -> WithingsClient:
    """With the two secrets, or a ``WithingsError`` ``no_key``. Tests replace this one function."""
    return WithingsClient(os.environ.get(CLIENT_ID, ""), os.environ.get(CLIENT_SECRET, ""),
                          transport=transport)


def has_key() -> bool:
    return bool(os.environ.get(CLIENT_ID, "").strip() and os.environ.get(CLIENT_SECRET, "").strip())


def login_file(athlete_id: int) -> LoginFile:
    return LoginFile(Path(settings.TRAILDEN_STATE_DIR), athlete_id, sealing.sealer())


def return_address() -> str | None:
    for origin in settings.CSRF_TRUSTED_ORIGINS:
        if origin.startswith("https://"):
            return origin + RETURN_PATH
    return None


def _hash(word: str) -> str:
    return hashlib.sha256(word.encode()).hexdigest()


def _row(athlete: Athlete) -> WithingsLink:
    """The athlete's row, locked until the transaction ends."""
    WithingsLink.objects.of(athlete).get_or_create(athlete=athlete)
    return WithingsLink.objects.of(athlete).select_for_update().get()


# --- signing in --------------------------------------------------------------------------------------------


def begin(athlete: Athlete, now: datetime) -> str:
    """Where to send him. A second press makes the first one's word worthless."""
    if not has_key():
        raise LinkRefused(Refusal.NO_KEY)
    if sealing.sealer() is None:
        raise LinkRefused(Refusal.NO_STORAGE_KEY)
    address = return_address()
    if address is None:
        raise LinkRefused(Refusal.NO_ADDRESS)
    word = secrets.token_urlsafe(32)
    with transaction.atomic():
        row = _row(athlete)
        row.state_hash, row.state_until = _hash(word), now + STATE_LIVES
        row.save(update_fields=["state_hash", "state_until"])
    return authorize_url(os.environ[CLIENT_ID].strip(), address, word)


def _use_up(athlete: Athlete, word: str, now: datetime) -> bool:
    """True, once, for the word given out last, in time."""
    with transaction.atomic():
        row = WithingsLink.objects.of(athlete).select_for_update().first()
        if row is None or not row.state_hash or not hmac.compare_digest(row.state_hash, _hash(word)):
            return False  # a forged answer doesn't use up the real one's word
        in_time = row.state_until is not None and now <= row.state_until <= now + STATE_LIVES
        row.state_hash, row.state_until = "", None
        row.save(update_fields=["state_hash", "state_until"])
    return in_time


def finish(athlete: Athlete, answer: Mapping[str, str], now: datetime) -> Ending:
    """What Withings' answer (the address's own words) came to."""
    word, code = answer.get("state", ""), answer.get("code", "")
    if not 1 <= len(word) <= 200 or not _use_up(athlete, word, now):
        return Ending.LATE
    if not code:
        return Ending.DECLINED
    address = return_address()
    if address is None:
        return Ending.FAILED
    if sealing.sealer() is None:
        return Ending.NOT_SAVED
    try:
        login = make_client().exchange(code, address)
    except WithingsError as error:
        LOGGER.warning("withings sign-in %s", withings_failure(error.code.value, error.stage))
        return _ENDINGS.get(error.code, Ending.FAILED)
    account, mark = _hash(f"withings {login.user_id}"), secrets.token_hex(16)
    try:
        with transaction.atomic():
            row = _row(athlete)
            sleep.forget_other_nights(athlete.pk)
            # No account on record and weights all the same: v0.7.0 forgot it, and can't delete sealed ones.
            if row.account != account and (
                    ScaleWeight.objects.of(athlete).exists() or _clear_rows(athlete).exists()
                    or MatNight.objects.of(athlete).exists()):
                return Ending.OTHER_ACCOUNT
            WithingsLink.objects.of(athlete).filter(pk=row.pk).update(
                mark=mark, account=account, connected_at=now, changes_until=None, whole_at=None,
                asked_at=now, started_at=None, next_at=now, hold_until=None, refusals=0, outages=0,
                last_run_at=None, last_ok_at=None, failing_since=None, result="", counts={},
                nights_account=account, **NO_NIGHTS_READ)
            _queue(athlete.pk)
            # Last, so that anything failing before it leaves the old connection as it was. If the commit
            # after it fails, the file's mark matches no row: he connects again.
            login_file(athlete.pk).store(mark, login)
    except OSError as error:
        LOGGER.error("withings sign-in could not be stored: %s", type(error).__name__)
        return Ending.NOT_SAVED
    return Ending.CONNECTED


def _clear_rows(athlete: Athlete) -> models.QuerySet[BodyMeasurement]:
    """What an older release stored, and nobody has sealed yet (``sealing``)."""
    return BodyMeasurement.objects.of(athlete).filter(source=WeightSource.WITHINGS.value)


def disconnect(athlete: Athlete, *, keep_weights: bool) -> Told:
    """Forget the login; the scale's weights and the mat's nights go with it unless he keeps them. What he
    typed in stays. A fetch that is running stores nothing more. Then tell Withings, which can't change any of
    that any more."""
    with transaction.atomic():
        row = _row(athlete)
        connected = bool(row.mark)
        login = login_file(athlete.pk).read(row.mark) if connected else None
        if not keep_weights:
            ScaleWeight.objects.of(athlete).delete()
            _clear_rows(athlete).delete()
            MatNight.objects.of(athlete).delete()
        # Another account may be connected next only when nothing of this one's is left.
        account = row.account if keep_weights else ""
        WithingsLink.objects.of(athlete).filter(pk=row.pk).update(
            mark="", account=account, connected_at=None, state_hash="", state_until=None, changes_until=None,
            whole_at=None, asked_at=None, started_at=None, next_at=None, hold_until=None, refusals=0,
            outages=0, last_run_at=None, last_ok_at=None, failing_since=None, result="", counts={},
            nights_account=account, **NO_NIGHTS_READ)
        try:
            login_file(athlete.pk).forget()
        except OSError as error:
            LOGGER.error("withings login could not be deleted: %s", type(error).__name__)
            raise LinkRefused(Refusal.FILE) from None  # and everything above is undone
    return _tell(login) if connected else Told.NOTHING


def _tell(login: Tokens | None) -> Told:
    """Withings takes the permission back: one try, some seconds, in no transaction. Not when he connects
    again over an old login: it would end the new one too (``WithingsClient.revoke``)."""
    if login is None:
        return Told.NOT_TOLD  # the file was lost, and Withings' number for him with it
    try:
        make_client().revoke(login.user_id)
    except WithingsError as error:
        LOGGER.warning("withings could not be told of the disconnect, %s",
                       withings_failure(error.code.value, error.stage))
        return Told.NOT_TOLD
    return Told.TOLD


def forget_strays() -> None:
    """Delete the login files that belong to no connection: the database was restored from before the sign-in,
    or its commit failed. ``finish`` writes the file under the row's lock, so a sign-in that is just ending is
    waited for."""
    for athlete_id in LoginFile.athletes(Path(settings.TRAILDEN_STATE_DIR)):
        with transaction.atomic():
            row = WithingsLink.objects.of(athlete_id).select_for_update().first()
            if row is None or not row.mark:
                login_file(athlete_id).forget()
                LOGGER.info("a withings login without a connection was deleted")


def seal_logins() -> None:
    """The logins v0.7.0 left in the clear."""
    if sealing.sealer() is None:
        return
    for athlete_id in LoginFile.athletes(Path(settings.TRAILDEN_STATE_DIR)):
        if login_file(athlete_id).seal_clear():
            LOGGER.info("a withings login stored in the clear was sealed")


# --- fetching ----------------------------------------------------------------------------------------------


def _queue(athlete_id: int) -> None:
    """The fetch's job, at most one waiting; saved with the transaction."""
    try:
        with transaction.atomic():
            app.configure_task(FETCH_TASK, allow_unknown=False,
                               queueing_lock=f"withings-{athlete_id}").defer(athlete_id=athlete_id)
    except AlreadyEnqueued:
        pass


def is_running(row: WithingsLink, now: datetime) -> bool:
    return row.started_at is not None and timedelta(0) <= now - row.started_at < RUN_AT_MOST


def was_asked(row: WithingsLink, now: datetime) -> bool:
    """Somebody asked for a fetch, and none has begun since."""
    last_run = _past(row.last_run_at, now)
    return row.asked_at is not None and (last_run is None or last_run < row.asked_at)


def is_coming(row: WithingsLink, now: datetime) -> bool:
    """A fetch runs, or was asked for and will start in a moment."""
    return is_running(row, now) or (row.asked_at is not None and was_asked(row, now)
                                    and timedelta(0) <= now - row.asked_at < RUN_AT_MOST)


def since_connected(row: WithingsLink, moment: datetime | None, now: datetime) -> datetime | None:
    """A moment of this connection. An older one was left by v0.7.2, which connects again without a word
    about the nights; one of the future was written by a wrong clock."""
    if moment is None or row.connected_at is None:
        return None
    return moment if row.connected_at <= moment <= now else None


def may_look(row: WithingsLink, now: datetime) -> bool:
    """Whether the open page may have the worker fetch now, without him pressing anything: not while Withings
    or a failure says to wait, and not within half an hour of the last time; three hours while the nights
    fail."""
    if is_coming(row, now) or (row.hold_until is not None and now < row.hold_until <= now + TOO_FAR):
        return False
    trouble = since_connected(row, row.nights_failing_since, now) is not None
    again = LOOK_AGAIN_IN_TROUBLE if trouble else LOOK_AGAIN
    return all(moment is None or not timedelta(0) <= now - moment < again
               for moment in (row.asked_at, row.last_run_at))


def _at_once(row: WithingsLink, now: datetime) -> datetime:
    """The next fetch, when somebody asks for one. One that is overdue stays so: else asking would hide that
    nothing is fetched any more (``fails``)."""
    return now if row.next_at is None else min(row.next_at, now)


def look(athlete: Athlete, now: datetime) -> None:
    """The open page asks: last night isn't here yet. Nothing happens when it may not (``may_look``)."""
    with transaction.atomic():
        row = WithingsLink.objects.of(athlete).select_for_update().first()
        if row is None or not row.mark or not may_look(row, now):
            return
        row.asked_at, row.next_at = now, _at_once(row, now)
        row.save(update_fields=["asked_at", "next_at"])
        _queue(athlete.pk)


def ask(athlete: Athlete, now: datetime) -> None:
    """"Fetch now". After "too many requests" he waits like the worker; after any other failure he may try
    (he may just have put it right)."""
    with transaction.atomic():
        row = WithingsLink.objects.of(athlete).select_for_update().first()
        if row is None or not row.mark:
            raise LinkRefused(Refusal.NOT_CONNECTED)
        if is_running(row, now):
            raise LinkRefused(Refusal.RUNNING)
        if row.hold_until is not None and row.hold_until > now and row.result == ErrorCode.RATE_LIMITED.value:
            raise LinkRefused(Refusal.WAITING)
        if row.asked_at is not None and timedelta(0) <= now - row.asked_at < ASK_AGAIN:
            raise LinkRefused(Refusal.TOO_SOON)
        row.asked_at, row.next_at, row.hold_until = now, _at_once(row, now), None
        row.save(update_fields=["asked_at", "next_at", "hold_until"])
        _queue(athlete.pk)


@dataclass(frozen=True)
class LinkState:
    """What the Settings page shows. No value of his, no id."""

    has_key: bool
    connected: bool
    running: bool = False  # a fetch runs, or was asked for and will start
    connected_at: datetime | None = None
    last_run_at: datetime | None = None
    last_ok_at: datetime | None = None
    hold_until: datetime | None = None
    result: str = ""
    counts: dict[str, int] = field(default_factory=dict)
    scale_weights: int = 0  # how many are stored, for the question when he disconnects
    unreadable: int = 0  # how many of them can't be opened
    nights: int = 0  # the same two of the mat's (naps too)
    unreadable_nights: int = 0
    sleep_refused: bool = False  # Withings gives this connection the weights only
    nights_result: str = ""  # why the nights alone could not be fetched the last time, while the weights came
    has_storage_key: bool = True  # the server's encryption key is there


class _Stored(TypedDict):
    scale_weights: int
    unreadable: int
    nights: int
    unreadable_nights: int
    has_storage_key: bool


def known_counts(stored: object) -> dict[str, int]:
    found = stored if isinstance(stored, dict) else {}
    return {name: found[name] for name in WITHINGS_COUNTS
            if type(found.get(name)) is int and 0 <= found[name] < 10**9}


def _past(moment: datetime | None, now: datetime) -> datetime | None:
    """A moment of the future was written by a clock that was wrong: as if there were none."""
    return moment if moment is not None and moment <= now else None


def fails(row: WithingsLink, now: datetime) -> bool:
    """For a connection. A fetch says how it went, but a job that fails before its fetch says nothing (and
    ``lost_jobs`` clears its failed jobs): so a fetch that is overdue for a day counts as a failure too."""
    if row.failing_since is not None and now - row.failing_since >= FAILING_AFTER:
        return True
    waits = [moment for moment in (row.next_at, row.hold_until)
             if moment is not None and moment <= now + TOO_FAR]
    due = max(waits) if waits else row.last_run_at
    return due is not None and now - due > FAILING_AFTER


def nights_trouble(row: WithingsLink, now: datetime) -> str:
    """The code of why the nights alone could not be fetched the last time; empty: they could, or nothing
    could."""
    if (since_connected(row, row.nights_failing_since, now) is None
            or row.result not in (WITHINGS_OK, WITHINGS_NOT_BELIEVED)):
        return ""
    return row.nights_result if row.nights_result in WITHINGS_RESULTS else ""


def nights_fail(row: WithingsLink, now: datetime) -> bool:
    """For a day or more no nights have come: the whole connection fails, or they alone do."""
    since = since_connected(row, row.nights_failing_since, now)
    return fails(row, now) or (since is not None and now - since >= FAILING_AFTER)


def state_of(athlete: Athlete, now: datetime) -> LinkState:
    """Four queries."""
    row = WithingsLink.objects.of(athlete).first()
    stored, unreadable = weight.of_the_scale(athlete.pk)
    of_the_mat = sleep.of_the_mat(athlete.pk)
    held: _Stored = {"scale_weights": stored + _clear_rows(athlete).count(), "unreadable": unreadable,
                     "nights": of_the_mat.stored, "unreadable_nights": of_the_mat.unreadable,
                     "has_storage_key": sealing.sealer() is not None}
    if row is None or not row.mark:
        return LinkState(has_key=has_key(), connected=False, **held)
    return LinkState(
        has_key=has_key(), connected=True, running=is_coming(row, now),
        connected_at=row.connected_at, last_run_at=_past(row.last_run_at, now),
        last_ok_at=_past(row.last_ok_at, now),
        sleep_refused=since_connected(row, row.nights_refused_at, now) is not None,
        nights_result=nights_trouble(row, now),
        hold_until=row.hold_until,
        result=row.result if row.result in WITHINGS_RESULTS else "", counts=known_counts(row.counts),
        **held)


@dataclass(frozen=True)
class LinkReading:
    """For the status page and the report: the connection that fails, or else the one whose last good fetch is
    the oldest."""

    connected: int
    last_run_at: datetime | None = None
    result: str = ""
    failing: bool = False


def status(now: datetime) -> LinkReading:
    rows = list(WithingsLink.objects.exclude(mark="").order_by("pk"))
    if not rows:
        return LinkReading(connected=0)
    row = min(rows, key=lambda one: (not nights_fail(one, now), one.failing_since or now))
    # A fetch that goes on is on record as cut off until it ends.
    result = WITHINGS_RUNNING if is_running(row, now) else row.result
    if result == WITHINGS_OK:
        result = nights_trouble(row, now) or result
    return LinkReading(connected=len(rows), last_run_at=_past(row.last_run_at, now),
                       result=result if result in WITHINGS_RESULTS else "", failing=nights_fail(row, now))
