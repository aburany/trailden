"""The Garmin sync's switch and its button, and what the pages say of it: the web side. It never talks to
Garmin and never loads the client: it writes the athlete's ``GarminSync`` row and saves a job, and the worker
does the rest (``garmin_sync``)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from procrastinate.contrib.django import app
from procrastinate.exceptions import AlreadyEnqueued

from trailden_web.training.codes import SYNC_COUNTS, SYNC_FINE, SYNC_ITEM_CODES, SyncItemStatus, SyncResult
from trailden_web.training.models import GarminSync, GarminSyncItem

SYNC_NOW_TASK = "trailden.garmin_sync_now"
ASK_AGAIN = timedelta(minutes=5)  # "Sync now" at most this often
RUN_AT_MOST = timedelta(minutes=5)  # a run begun longer ago than this was killed: it is not running
LONGEST_WAIT = timedelta(days=7, hours=1)  # Garmin's longest Retry-After (the connector's cap), and a bit
FAILING_AFTER = timedelta(days=1)  # the status page says so after this
LISTED_AT_MOST = 20  # given-up workouts named on the page


class Refusal(StrEnum):
    """Why "Sync now" or the switch did nothing."""

    OFF = "sync_off"
    RUNNING = "sync_running"
    WAITING = "sync_waiting"  # Garmin refused us or said how long to wait
    TOO_SOON = "sync_too_soon"
    TAKEN = "sync_taken"  # another athlete has it on: Garmin's key is one person's


class SyncRefused(Exception):
    def __init__(self, why: Refusal) -> None:
        self.why = why
        super().__init__(why.value)


@dataclass(frozen=True)
class MissedWorkout:
    """A workout that was given up: its day and title are his own, for his own page only."""

    id: int
    start: datetime | None
    name: str
    code: str


@dataclass(frozen=True)
class SyncState:
    enabled: bool
    running: bool
    asked: bool  # "Sync now" was pressed and the worker hasn't begun
    result: str  # a ``SyncResult``
    last_run: datetime | None
    last_ok: datetime | None
    failing_since: datetime | None
    next_run: datetime | None  # None: as soon as the worker looks
    hold_until: datetime | None  # Garmin made us wait, and the wait is not over
    counts: dict[str, int]  # ``SYNC_COUNTS`` of the last run
    came_total: int
    retrying: int
    given_up: int
    no_file: int
    missed: tuple[MissedWorkout, ...]  # the given-up ones, newest first, at most ``LISTED_AT_MOST``


NOTHING = SyncState(enabled=False, running=False, asked=False, result="", last_run=None, last_ok=None,
                    failing_since=None, next_run=None, hold_until=None, counts=dict.fromkeys(SYNC_COUNTS, 0),
                    came_total=0, retrying=0, given_up=0, no_file=0, missed=())


def is_running(row: GarminSync, now: datetime) -> bool:
    return row.started_at is not None and abs(now - row.started_at) < RUN_AT_MOST


def is_ahead(moment: datetime | None, now: datetime) -> bool:
    """Whether a stored "not before" still holds. One further away than the longest wait there is was written
    while the clock was wrong: it holds nothing up."""
    return moment is not None and now < moment <= now + LONGEST_WAIT


def _counts(stored: object) -> dict[str, int]:
    found = stored if isinstance(stored, dict) else {}
    return {key: value if type(value := found.get(key)) is int and value >= 0 else 0 for key in SYNC_COUNTS}


def state_of(athlete_id: int, now: datetime) -> SyncState:
    """What the settings page shows. At most three queries (one when it was never turned on)."""
    row = GarminSync.objects.of(athlete_id).first()
    if row is None:
        return NOTHING
    running = row.enabled and is_running(row, now)
    items = GarminSyncItem.objects.of(athlete_id)
    if running and row.started_at is not None:
        # The one that is being fetched now is written down as a try: it hasn't failed.
        items = items.exclude(code=SyncResult.INTERNAL.value, updated_at=row.started_at)
    status = {word.value: Count("id", filter=Q(status=word.value)) for word in SyncItemStatus}
    totals = items.aggregate(**status)
    missed: tuple[MissedWorkout, ...] = ()
    if totals[SyncItemStatus.GIVEN_UP.value]:
        missed = tuple(MissedWorkout(item.pk, item.start_time, item.name, item.code)
                       for item in items.filter(status=SyncItemStatus.GIVEN_UP.value)
                       .order_by("-start_time", "-id")[:LISTED_AT_MOST] if item.code in SYNC_ITEM_CODES)
    held = row.hold_until if is_ahead(row.hold_until, now) else None
    next_run = row.next_at if row.next_at is not None and row.next_at <= now + LONGEST_WAIT else None
    return SyncState(
        enabled=row.enabled, running=running,
        asked=row.enabled and row.asked_at is not None, result=row.result, last_run=row.last_run_at,
        last_ok=row.last_ok_at, failing_since=row.failing_since,
        next_run=next_run if row.enabled else None, hold_until=held, counts=_counts(row.counts),
        came_total=row.came_total, retrying=totals[SyncItemStatus.RETRY.value],
        given_up=totals[SyncItemStatus.GIVEN_UP.value], no_file=totals[SyncItemStatus.NO_FILE.value],
        missed=missed)


def _queue(athlete_id: int) -> None:
    lock = f"{SYNC_NOW_TASK}:{athlete_id}"
    try:
        with transaction.atomic():  # a refused insert must not end the caller's transaction
            app.configure_task(SYNC_NOW_TASK, allow_unknown=False, queueing_lock=lock).defer(
                athlete_id=athlete_id)
    except AlreadyEnqueued:
        return  # one waits already


def turn_on(athlete_id: int, now: datetime) -> None:
    """The first run comes at once, but never sooner after the last one than "Sync now" may (switching it off
    and on is no way round that), and never inside a wait Garmin asked for."""
    try:
        with transaction.atomic():
            GarminSync.objects.get_or_create(athlete_id=athlete_id)
            row = GarminSync.objects.of(athlete_id).select_for_update().get()
            if row.enabled:
                return
            row.enabled = True
            row.asked_at = None
            row.next_at = (max(now, row.last_run_at + ASK_AGAIN)
                           if row.last_run_at is not None and row.last_run_at <= now else now)
            row.save(update_fields=["enabled", "asked_at", "next_at"])
            _queue(athlete_id)
    except IntegrityError:
        raise SyncRefused(Refusal.TAKEN) from None


def turn_off(athlete_id: int) -> None:
    """A run that is on stops before its next request (``garmin_sync``). What came stays."""
    GarminSync.objects.of(athlete_id).update(enabled=False, asked_at=None)


def ask(athlete_id: int, now: datetime) -> None:
    """"Sync now". Refused (``SyncRefused``) while it is off, runs, waits for Garmin or ran just now."""
    with transaction.atomic():
        row = GarminSync.objects.of(athlete_id).select_for_update().first()
        if row is None or not row.enabled:
            raise SyncRefused(Refusal.OFF)
        if is_running(row, now):
            raise SyncRefused(Refusal.RUNNING)
        if is_ahead(row.hold_until, now):
            raise SyncRefused(Refusal.WAITING)
        if row.last_run_at is not None and timedelta(0) <= now - row.last_run_at < ASK_AGAIN:
            raise SyncRefused(Refusal.TOO_SOON)
        row.asked_at = now
        row.save(update_fields=["asked_at"])
        _queue(athlete_id)


@dataclass(frozen=True)
class SyncStatus:
    """For the status page and its report: no value of a workout."""

    enabled: bool
    result: str = ""
    last_run: datetime | None = None
    counts: tuple[tuple[str, int], ...] = ()
    missed: int = 0
    failing: bool = False  # or overdue, for more than ``FAILING_AFTER``


def _is_failing(row: GarminSync, now: datetime) -> bool:
    """For a sync that is on. Each run says how it went, but a job that fails before its run says nothing (and
    ``lost_jobs`` clears its failed jobs): so a run that is overdue counts as a failure too."""
    if (row.result not in SYNC_FINE and row.failing_since is not None
            and now - row.failing_since > FAILING_AFTER):
        return True
    waits = [moment for moment in (row.next_at, row.hold_until)
             if moment is not None and moment <= now + LONGEST_WAIT]
    due = max(waits) if waits else row.last_run_at
    return due is not None and now - due > FAILING_AFTER


def failing(athlete_id: int, now: datetime) -> bool:
    """Whether this athlete's sync is on and has failed, or is overdue, for more than ``FAILING_AFTER``
    (Home's note). One query."""
    row = GarminSync.objects.of(athlete_id).filter(enabled=True).first()
    return row is not None and _is_failing(row, now)


def synced_to(athlete_id: int) -> date | None:
    """The day of the last complete run, also when it is off now; None: there was none. One query."""
    return GarminSync.objects.of(athlete_id).values_list("synced_to", flat=True).first()


def switched_on() -> int | None:
    """The athlete whose sync is on (there is at most one: a constraint of the table)."""
    return GarminSync.objects.filter(enabled=True).values_list("athlete_id", flat=True).first()


def status(now: datetime) -> SyncStatus:
    """The one sync that is on. Three small queries at most."""
    athlete_id = switched_on()
    row = GarminSync.objects.of(athlete_id).first() if athlete_id is not None else None
    if row is None:
        return SyncStatus(enabled=False)
    missed = GarminSyncItem.objects.of(row.athlete_id).filter(status=SyncItemStatus.GIVEN_UP.value).count()
    known = {word.value for word in SyncResult}
    return SyncStatus(enabled=True, result=row.result if row.result in known else "",
                      last_run=row.last_run_at, counts=tuple(_counts(row.counts).items()), missed=missed,
                      failing=_is_failing(row, now))
