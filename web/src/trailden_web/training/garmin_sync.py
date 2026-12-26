"""The Garmin sync (session 1.6): the worker asks Garmin for the list of recent workouts, downloads the ones
that aren't here yet, and stores them by the one way in (``store.store_file``), as the source the merge ranks
between Garmin's export and Strava. The only module of the web app that uses the Garmin client; only the
worker (and the "look first" command) loads it.

**When it runs.** A job looks every five minutes whether a run is due (``run``); the answer is in the
athlete's ``GarminSync`` row, so a restart of the worker changes nothing. A run is due an hour after the last
one, minutes after a run that had more to do, at once on "Sync now", and later and later after a failure:

- **Garmin refused** (401, 403, 429): no request at all, not even on "Sync now", for 1, 2, 4 ... at most 24
  hours, and never sooner than its Retry-After. A refused **key** that was replaced since lifts the wait.
- **No answer, a failing one or an odd one**: 1, 2, 4, at most 6 hours; "Sync now" may try sooner, unless
  Garmin said how long to wait.
- **No key**: nothing is asked; the job looks again every five minutes.

**What it asks.** One request at a time, with a pause before each. The list of the last 7 days: one page, and
one is enough when nothing on it is new. Once a day (and on "Sync now") 21 days with every page, for a
workout uploaded late; a run that needed more than one list request and found nothing new waits that many
hours, so it stays at one list request an hour. After a gap it starts at the last day it was complete, or, the
first time, at the newest Garmin workout known (none: 30 days back), and goes forward 30 days at a time; the
day it has reached is stored (``window_from``), so a run cut off anywhere goes on from there.

**What is known.** A Garmin id with a ``SourceRecord`` of the export or of this sync is never downloaded, nor
one whose file this sync stored just before it was killed (its record is then made up for).

**What is believed.** Nothing without a check: the reply's size (the client), the ZIP
(``download.unpack``), and that the file is the workout asked for: its name starts with the id, or it starts
at the time the list says. What can't be fetched is noted (``GarminSyncItem``), tried again after 1, 6, 24 and
72 hours, then given up and listed on the settings page. It never holds up the others.

**Workouts without a recording** (entered by hand, or a file without samples) are made from the list's
numbers, as the export's import does, once at least 5 of the files here agree with the list on its units
(``garmin_api.agrees``); until then they are only counted.

**Never two at once**: an advisory lock of the database session. PostgreSQL lets go of it when the worker is
killed; a lock kept by the job queue would stay. A killed run goes on four minutes later: the next look is
written before its first request, so a worker that dies and starts again and again doesn't ask Garmin each
time.

Only counts, row ids and fixed codes are logged or stored about a run.
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from django.db import connection, transaction
from django.db.models import Max

from trailden_connectors.download import Member, unpack
from trailden_connectors.errors import ConnectorError, ErrorCode
from trailden_connectors.garmin import GarminClient
from trailden_connectors.garmin_check import KEY_VARIABLE, TOKEN_CACHE_NAME
from trailden_engine.errors import EngineError
from trailden_engine.pipeline import read_activity
from trailden_web import clock
from trailden_web.core.models import Athlete
from trailden_web.training import batches, entered, garmin_sync_state, locks, merge_entered, store
from trailden_web.training.codes import (
    ITEM_BY_HAND,
    ITEM_NO_SAMPLES,
    ITEM_NO_WORKOUT_FILE,
    ITEM_NOT_THE_WORKOUT,
    SYNC_COUNTS,
    SYNC_KEY_REFUSED,
    SYNC_REFUSED,
    BatchStatus,
    ConnectionKind,
    SyncItemStatus,
    SyncResult,
)
from trailden_web.training.importers import garmin_api
from trailden_web.training.importers.garmin import MIN_PAIRS, UNIT_SHARE, activity_facts
from trailden_web.training.importers.garmin_api import Listed
from trailden_web.training.merge import FORMAT_FIT
from trailden_web.training.models import (
    Activity,
    GarminSync,
    GarminSyncItem,
    ImportBatch,
    RawFile,
    SourceConnection,
    SourceRecord,
)

LOGGER = logging.getLogger("trailden_web.training")

GARMIN = (ConnectionKind.GARMIN_EXPORT.value, ConnectionKind.GARMIN_API.value)

PAGE = 20  # Garmin's own examples ask for 20; the most it allows is not published
MAX_PAGES = 30  # of one stretch of the list: 600 workouts in 30 days
BACK_DAYS = 7
LONGER_BACK_DAYS = 21
FIRST_DAYS = 30
SLICE_DAYS = 30

MAX_DOWNLOADS = 20  # per run; the next run, minutes later, goes on
RUN_S = 40.0  # no new request after this: the worker does nothing else meanwhile
TIMEOUT_S = 20.0  # per read; three times that for a whole reply
PAUSE_S = 1.0

HOUR = timedelta(hours=1)
SOON = timedelta(minutes=4)  # the job looks every five minutes
MAX_REFUSED_HOURS = 24
MAX_OUTAGE_HOURS = 6
MAX_QUIET_HOURS = 6
ITEM_WAITS = (HOUR, 6 * HOUR, 24 * HOUR, 72 * HOUR)  # after the 1st, 2nd ... try; then it is given up
BAD_IN_A_ROW = 3
START_TOLERANCE_S = 120.0

_OUTAGE = (ErrorCode.UNAVAILABLE, ErrorCode.NETWORK)
_ENDS_THE_RUN = (ErrorCode.RATE_LIMITED, ErrorCode.TOKEN_REJECTED, ErrorCode.FORBIDDEN)


class _Ended(Exception):
    """The run ends here, for a reason of our own."""

    def __init__(self, result: SyncResult) -> None:
        self.result = result
        super().__init__(result.value)


# ------------------------------------------------------------------ the key and the client


def key() -> str:
    """The key, as systemd handed it to the worker ("" none)."""
    return os.environ.get(KEY_VARIABLE, "").strip()


def key_mark(value: str) -> str:
    """Tells one key from another, and nothing else: part of a hash of a long random text."""
    return hashlib.sha256(f"trailden sync\0{value}".encode()).hexdigest()[:16] if value else ""


def make_client(value: str) -> GarminClient:
    """Garmin's own address is fixed in the client: no setting or variable changes it. (Tests replace this
    function.)"""
    cache = Path(os.environ.get("HOME") or ".") / TOKEN_CACHE_NAME
    return GarminClient(value, token_cache=cache, timeout=TIMEOUT_S)


@contextmanager
def _only_one(athlete_id: int) -> Iterator[bool]:
    """Whether this is the only sync of the athlete now."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s::integer, %s::integer)", [locks.SYNC_LOCK, athlete_id])
        row = cursor.fetchone()
    mine = row is not None and row[0] is True
    try:
        yield mine
    finally:
        if mine:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s::integer, %s::integer)",
                               [locks.SYNC_LOCK, athlete_id])


# ------------------------------------------------------------------ which days


def _newest_known(athlete_id: int, now: datetime) -> date | None:
    """The day of the newest workout Garmin's export or this sync brought. A start in the future is a clock
    gone wrong, not a reason to skip the days before it."""
    latest = now + timedelta(days=1)
    from_files = (RawFile.objects.of(athlete_id)
                  .filter(origins__connection__kind__in=GARMIN, read_start__lte=latest)
                  .aggregate(at=Max("read_start")))["at"]
    by_hand = (Activity.objects.of(athlete_id)
               .filter(source_records__connection__kind__in=GARMIN, start_time__lte=latest)
               .aggregate(at=Max("start_time")))["at"]
    found = [moment for moment in (from_files, by_hand) if moment is not None]
    return min(max(found), now).date() if found else None


@dataclass(frozen=True)
class Window:
    start: date
    end: date
    quick: bool  # one page is enough when nothing on it is new
    longer: bool  # it looked back the longer way

    def slices(self) -> list[tuple[date, date]]:
        out = []
        first = self.start
        while first <= self.end:
            last = min(first + timedelta(days=SLICE_DAYS - 1), self.end)
            out.append((first, last))
            first = last + timedelta(days=1)
        return out


def window_of(athlete_id: int, state: GarminSync | None, now: datetime, *, asked: bool) -> Window:
    """The days to list. They end tomorrow: Garmin counts days by the clock of the place."""
    today = now.date()
    synced_to = state.synced_to if state is not None else None
    if synced_to is not None:
        longer = asked or state is None or state.looked_back_on != today
        start = min(synced_to, today) - timedelta(days=LONGER_BACK_DAYS if longer else BACK_DAYS)
    else:
        longer = True
        newest = _newest_known(athlete_id, now)
        start = today - timedelta(days=FIRST_DAYS) if newest is None else newest - timedelta(days=BACK_DAYS)
    if state is not None and state.window_from is not None:
        start = min(state.window_from, today - timedelta(days=1))
    end = today + timedelta(days=1)
    return Window(start, end, longer=longer,
                  quick=not longer and (end - start).days < SLICE_DAYS)


# ------------------------------------------------------------------ what is known, and what a file says


@dataclass(frozen=True)
class _Known:
    recorded: dict[str, tuple[float | None, float | None]]  # id: its file's elapsed time and distance
    stored: dict[str, int]  # id: a file of this sync without its record (killed in between)
    noted: set[str]  # ids of ``GarminSyncItem``


def _known(athlete_id: int, ids: Sequence[str]) -> _Known:
    if not ids:
        return _Known({}, {}, set())
    recorded: dict[str, tuple[float | None, float | None]] = {}
    for source_id, elapsed, distance in (
            SourceRecord.objects.of(athlete_id).filter(connection__kind__in=GARMIN, source_id__in=ids)
            .values_list("source_id", "raw_file__read_elapsed_s", "raw_file__read_distance_m")):
        recorded[source_id] = (elapsed, distance)
    stored = {source_id: pk for source_id, pk in (
        RawFile.objects.of(athlete_id)
        .filter(batch__connection__kind=ConnectionKind.GARMIN_API.value, source_id__in=ids)
        .values_list("source_id", "id")) if source_id not in recorded}
    noted = set(GarminSyncItem.objects.of(athlete_id).filter(source_id__in=ids)
                .values_list("source_id", flat=True))
    return _Known(recorded, stored, noted)


@dataclass(frozen=True)
class _Read:
    data: bytes
    code: str  # "ok", or the engine's
    starts: tuple[float, ...]
    elapsed_s: float | None = None
    distance_m: float | None = None


def _read(data: bytes) -> _Read | None:
    """What one file of a download says (None: it is no workout file)."""
    found = store.identify(data)
    if found.refused:
        return None
    if found.fmt == FORMAT_FIT:
        facts = activity_facts(data, None)
        session = facts.session
        if session is not None and session.fit_type != "activity":
            return None
        starts = [facts.fit_id[1]] if facts.fit_id is not None else []
        if session is not None and session.start_time is not None:
            starts.append(session.start_time.timestamp())
        if facts.span is None:
            return _Read(data, facts.read, tuple(starts))
        return _Read(data, facts.read, (*starts, facts.span.start), facts.span.elapsed_s,
                     facts.span.distance_m)
    try:
        summary = read_activity(data).summary
    except EngineError as error:
        return _Read(data, error.code.value, ())
    return _Read(data, "ok", (summary.start_time.timestamp(),), summary.elapsed_s, summary.distance_m)


def pick(files: Sequence[Member], number: int, start: datetime | None) -> _Read | str:
    """The workout's file in a download, or why there is none (an item code). A file is the workout asked for
    when its name starts with the id, or it starts when the list says."""
    read = [(member, found) for member in files if (found := _read(member.data)) is not None]
    if not read:
        return ITEM_NO_WORKOUT_FILE
    at = start.timestamp() if start is not None else None
    right = [found for member, found in read
             if member.number == number
             or (at is not None and any(abs(at - moment) <= START_TOLERANCE_S for moment in found.starts))]
    if not right:
        return ITEM_NOT_THE_WORKOUT
    order = {"ok": 0, "no_samples": 2}
    return min(right, key=lambda found: order.get(found.code, 1))


# ------------------------------------------------------------------ one run


@dataclass
class _Run:
    athlete: Athlete
    client: GarminClient
    window: Window
    now: datetime
    asked: bool
    stop: Callable[[], bool]
    state: GarminSync
    counts: Counter[str] = field(default_factory=Counter)
    lists: int = 0
    downloads: int = 0
    requests: int = 0
    bad_in_a_row: int = 0
    found_new: bool = False
    agree: set[str] = field(default_factory=set)
    differ: set[str] = field(default_factory=set)
    batch: ImportBatch | None = None
    began: float = field(default_factory=lambda: time.monotonic())

    # --- before every request

    def _ready(self) -> None:
        """Before each request: may the run go on, and the pause."""
        if self.stop() or not GarminSync.objects.of(self.athlete).filter(enabled=True).exists():
            raise _Ended(SyncResult.STOPPED)
        if time.monotonic() - self.began > RUN_S:
            raise _Ended(SyncResult.MORE)
        if self.requests:
            time.sleep(PAUSE_S)
        self.requests += 1

    # --- the list

    def days(self) -> None:
        """The whole window, a stretch at a time, the oldest first."""
        for first, last in self.window.slices():
            new = self._new_in(first, last)
            for listed in sorted(new, key=lambda one: (one.start or self.now, one.number)):
                if listed.by_hand:
                    self._note_simple(listed, ITEM_BY_HAND)
                else:
                    self._fetch(listed)
            GarminSync.objects.of(self.athlete).update(window_from=last + timedelta(days=1))

    def _new_in(self, first: date, last: date) -> list[Listed]:
        new: dict[int, Listed] = {}
        seen: set[int] = set()
        start = 0
        for _ in range(MAX_PAGES):
            self._ready()
            self.lists += 1
            page = self.client.search_activities(start=start, limit=PAGE, start_date=first, end_date=last)
            entries = {one.number: one for raw in page if (one := garmin_api.read(raw)) is not None}
            if page and not entries:
                raise ConnectorError(ErrorCode.BAD_RESPONSE, stage="list")  # not the list we know
            unseen = [one for number, one in entries.items() if number not in seen]
            seen.update(entries)
            fresh = self._sort_out(unseen)
            new.update((one.number, one) for one in fresh)
            # The last page; or a server that sends the same page again; or nothing new in the last days.
            if len(page) < PAGE or not unseen or (self.window.quick and not fresh):
                return list(new.values())
            start += len(page)
        raise ConnectorError(ErrorCode.BAD_RESPONSE, stage="list")

    def _sort_out(self, page: list[Listed]) -> list[Listed]:
        """The ones that aren't here. The known ones say whether the list's units are what we think."""
        self.counts["listed"] += len(page)
        known = _known(self.athlete.pk, [one.source_id for one in page])
        fresh = []
        for one in page:
            if one.source_id in known.recorded:
                self._compare(one, *known.recorded[one.source_id])
            elif one.source_id in known.stored:
                self._record(one, known.stored[one.source_id])
            elif one.source_id not in known.noted:
                fresh.append(one)
        self.found_new = self.found_new or bool(fresh)
        return fresh

    def _compare(self, one: Listed, elapsed_s: float | None, distance_m: float | None) -> None:
        verdict = garmin_api.agrees(one, elapsed_s, distance_m)
        if verdict is not None:
            (self.agree if verdict else self.differ).add(one.source_id)

    # --- one workout

    def _fetch(self, one: Listed) -> None:
        if self.downloads >= MAX_DOWNLOADS:
            raise _Ended(SyncResult.MORE)
        self._ready()
        self.downloads += 1
        try:
            _kind, files = unpack(self.client.download_activity(one.number))
        except ConnectorError as error:
            if error.stage == "token" or error.code in (ErrorCode.RATE_LIMITED, ErrorCode.TOKEN_REJECTED):
                raise  # it is about us, not about this workout
            self._missed(one, error.code.value)
            if error.code in _ENDS_THE_RUN or error.retry_after is not None \
                    or self.bad_in_a_row >= (2 if error.code in _OUTAGE else BAD_IN_A_ROW):
                raise
            return
        self.bad_in_a_row = 0
        try:
            found = pick(files, one.number, one.start)
        except Exception as exc:  # noqa: BLE001 (one odd file must not hold up the others: only its class name)
            LOGGER.error("garmin sync: a file could not be read: %s", type(exc).__name__)
            found = SyncResult.INTERNAL.value
        if isinstance(found, str):
            self._missed(one, found)
            self.bad_in_a_row = 0  # Garmin answered: the next one is asked for
        elif found.code == ITEM_NO_SAMPLES:
            self._note_simple(one, ITEM_NO_SAMPLES)
        else:
            self._compare(one, found.elapsed_s, found.distance_m)
            self._keep(one, found)

    def _keep(self, one: Listed, found: _Read) -> None:
        """The one way in. A file the engine refuses is stored all the same, as failed: a later engine may
        read it (as in the exports' imports)."""
        if self.batch is None:
            self.batch = batches.open_batch(self.athlete, ConnectionKind.GARMIN_API)
        outcome = store.store_file(self.athlete, found.data, self.batch, source_id=one.source_id)
        what = "had" if outcome.result == "duplicate" else "came" if found.code == "ok" else "unread"
        self.counts[what] += 1
        self._record(one, outcome.raw_file_id)

    def _record(self, one: Listed, raw_file_id: int) -> None:
        """Garmin's id and title of a stored file, as the export's import keeps them."""
        with transaction.atomic():
            source, _ = SourceConnection.objects.of(self.athlete).get_or_create(
                athlete=self.athlete, kind=ConnectionKind.GARMIN_API.value)
            SourceRecord.objects.of(self.athlete).get_or_create(
                athlete=self.athlete, connection=source, source_id=one.source_id,
                defaults={"raw_file_id": raw_file_id, "name": one.name})
            GarminSyncItem.objects.of(self.athlete).filter(source_id=one.source_id).delete()

    def _missed(self, one: Listed, code: str) -> None:
        """It didn't come: when to try again, or that it is given up."""
        self.counts["failed"] += 1
        self.bad_in_a_row += 1
        item = GarminSyncItem.objects.of(self.athlete).filter(source_id=one.source_id).first()
        tries = min(item.tries + 1 if item is not None else 1, 1000)
        waits = tries <= len(ITEM_WAITS)
        GarminSyncItem.objects.of(self.athlete).update_or_create(
            athlete=self.athlete, source_id=one.source_id, defaults={
                "status": (SyncItemStatus.RETRY if waits else SyncItemStatus.GIVEN_UP).value, "code": code,
                "tries": tries, "next_try_at": self.now + ITEM_WAITS[tries - 1] if waits else None,
                "updated_at": self.now, **_facts(one)})

    def _note_simple(self, one: Listed, code: str) -> None:
        """It has no recording: noted, and made from the list's numbers when they can be believed."""
        GarminSyncItem.objects.of(self.athlete).update_or_create(
            athlete=self.athlete, source_id=one.source_id, defaults={
                "status": SyncItemStatus.NO_FILE.value, "code": code, "next_try_at": None,
                "updated_at": self.now, **_facts(one)})

    # --- after the list

    def again(self) -> None:
        """The workouts that didn't come before and are due; on "Sync now" the given-up ones too. They wait
        for the next run when this one has done enough."""
        due = GarminSyncItem.objects.of(self.athlete).filter(status=SyncItemStatus.RETRY.value,
                                                             next_try_at__lte=self.now)
        if self.asked:
            due = due | GarminSyncItem.objects.of(self.athlete).filter(
                status=SyncItemStatus.GIVEN_UP.value, updated_at__lt=self.now)
        try:
            for item in due.order_by("updated_at", "id")[:MAX_DOWNLOADS]:
                if item.updated_at < self.now and item.source_id.isdigit():
                    self._fetch(_listed(item))
        except _Ended as ended:
            if ended.result is not SyncResult.MORE:
                raise

    def simple(self) -> None:
        """The workouts without a recording, once the list's units are known (the module's text)."""
        agree, differ = len(self.agree), len(self.differ)
        backed = self.state.units_backed
        if agree + differ >= MIN_PAIRS:
            backed = agree >= UNIT_SHARE * (agree + differ)
        if backed != self.state.units_backed:
            self.state.units_backed = backed
            GarminSync.objects.of(self.athlete).update(units_backed=backed)
        items = GarminSyncItem.objects.of(self.athlete).filter(status=SyncItemStatus.NO_FILE.value,
                                                               entered__isnull=False)
        if not backed or not items.exists():
            return
        with transaction.atomic():
            locks.lock_athlete(self.athlete.pk)
            source, _ = SourceConnection.objects.of(self.athlete).get_or_create(
                athlete=self.athlete, kind=ConnectionKind.GARMIN_API.value)
            made = [(item.pk, merge_entered.EnteredItem(item.source_id, item.name, workout))
                    for item in items.order_by("id")
                    if (workout := entered.from_stored(item.entered, None)) is not None]
            if made:
                merge_entered.keep_entered(source, [item for _pk, item in made])
                GarminSyncItem.objects.of(self.athlete).filter(pk__in=[pk for pk, _item in made]).delete()
        self.counts["simple"] += len(made)

    def close(self) -> None:
        if self.batch is not None:
            batches.close_batch(self.athlete, self.batch)
            self.batch = None


def _facts(one: Listed) -> dict[str, object]:
    return {"start_time": one.start, "name": one.name,
            "entered": entered.to_stored(one.workout) if one.workout is not None else None}


def _listed(item: GarminSyncItem) -> Listed:
    return Listed(int(item.source_id), item.start_time, item.name, False, None, None,
                  entered.from_stored(item.entered, None))


def _tidy(athlete: Athlete) -> None:
    """What a killed run or a new export left: a batch still open, a note of a workout that has come."""
    for batch in ImportBatch.objects.of(athlete).filter(
            connection__kind=ConnectionKind.GARMIN_API.value, status=BatchStatus.STORING.value):
        batches.close_batch(athlete, batch)
    GarminSyncItem.objects.of(athlete).filter(
        source_id__in=SourceRecord.objects.of(athlete).filter(connection__kind__in=GARMIN)
        .values("source_id")).delete()


# ------------------------------------------------------------------ when, and how it ended


def _due(state: GarminSync, now: datetime, mark: str) -> bool:
    if not state.enabled:
        return False
    new_key = bool(mark) and mark != state.key_mark and state.result in SYNC_KEY_REFUSED
    if state.hold_until is not None and state.hold_until > now and not new_key:
        return False
    return new_key or state.asked_at is not None or state.next_at is None or state.next_at <= now


def _finish(state: GarminSync, result: SyncResult, run_: _Run | None, now: datetime,
            retry_after: int | None = None) -> None:
    """The run's end in the row (only the sync's own columns: the switch and the button are the page's)."""
    value = result.value
    wait = timedelta(seconds=retry_after or 0)
    values: dict[str, object] = {
        "started_at": None, "last_run_at": now, "result": value, "hold_until": None,
        "counts": {key: run_.counts[key] if run_ is not None else 0 for key in SYNC_COUNTS},
        "came_total": state.came_total + (run_.counts["came"] + run_.counts["simple"] if run_ else 0)}
    if result in (SyncResult.OK, SyncResult.MORE):
        values |= {"refusals": 0, "outages": 0, "failing_since": None, "last_ok_at": now}
    elif result is not SyncResult.STOPPED and state.failing_since is None:
        values["failing_since"] = now
    if result is SyncResult.OK and run_ is not None:
        quiet = 1 if run_.found_new else min(max(run_.lists, 1), MAX_QUIET_HOURS)
        values |= {"next_at": now + quiet * HOUR, "window_from": None, "synced_to": now.date()}
        if run_.window.longer:
            values["looked_back_on"] = now.date()
    elif result in (SyncResult.MORE, SyncResult.STOPPED):
        values["next_at"] = now + SOON
    elif result is SyncResult.NO_KEY:
        values["next_at"] = None
    elif value in SYNC_REFUSED:
        refusals = min(state.refusals + 1, 100)
        until = now + max(wait, min(2 ** (refusals - 1), MAX_REFUSED_HOURS) * HOUR)
        values |= {"refusals": refusals, "hold_until": until, "next_at": until}
    else:
        outages = min(state.outages + 1, 100)
        values |= {"outages": outages, "hold_until": now + wait if retry_after else None,
                   "next_at": now + max(wait, min(2 ** (outages - 1), MAX_OUTAGE_HOURS) * HOUR)}
    GarminSync.objects.of(state.athlete_id).update(**values)


def run(athlete_id: int, stop: Callable[[], bool] = lambda: False) -> SyncResult | None:
    """One sync of the athlete, when it is due. Returns how it ended (None: nothing was due, or one is on
    already). Never raises for anything Garmin does."""
    with _only_one(athlete_id) as mine:
        if not mine:
            return None
        now = clock.now()
        state = GarminSync.objects.of(athlete_id).select_related("athlete").first()
        the_key = key()
        mark = key_mark(the_key)
        if state is None or not _due(state, now, mark):
            return None
        asked = state.asked_at is not None
        if not the_key:
            if state.result != SyncResult.NO_KEY.value or asked:
                GarminSync.objects.of(athlete_id).update(asked_at=None)
                _finish(state, SyncResult.NO_KEY, None, now)
            return SyncResult.NO_KEY
        if mark != state.key_mark:
            state.refusals = 0
        # The next look is set before the first request: a run that is killed goes on a few minutes later, and
        # a worker that is started again and again (its job put back each time) doesn't ask Garmin each time.
        GarminSync.objects.of(athlete_id).update(
            started_at=now, asked_at=None, key_mark=mark, hold_until=None, next_at=now + SOON,
            refusals=state.refusals)
        return _run(state, the_key, now, asked, stop)


def _run(state: GarminSync, the_key: str, now: datetime, asked: bool,
         stop: Callable[[], bool]) -> SyncResult:
    sync: _Run | None = None
    retry_after: int | None = None
    try:
        _tidy(state.athlete)
        window = window_of(state.athlete_id, state, now, asked=asked)
        GarminSync.objects.of(state.athlete_id).update(window_from=window.start)
        sync = _Run(state.athlete, make_client(the_key), window, now, asked, stop, state)
        result = SyncResult.OK
        try:
            try:
                sync.days()
                sync.again()
            except _Ended as ended:
                result = ended.result
            sync.simple()
        finally:
            sync.close()
    except ConnectorError as error:
        result, retry_after = SyncResult(error.code.value), error.retry_after
        LOGGER.warning("garmin sync: %s", error)
    except Exception as exc:  # noqa: BLE001 (any failure: only its class name may be logged)
        LOGGER.error("garmin sync failed: %s", type(exc).__name__)
        result = SyncResult.INTERNAL
    _finish(state, result, sync, clock.now(), retry_after)
    LOGGER.info("garmin sync: %s, %s list requests, %s downloads, %s came", result.value,
                sync.lists if sync else 0, sync.downloads if sync else 0, sync.counts["came"] if sync else 0)
    return result


def run_all(stop: Callable[[], bool] = lambda: False) -> None:
    """The job of every five minutes: for the athlete whose sync is on (there is at most one)."""
    athlete_id = garmin_sync_state.switched_on()
    if athlete_id is not None:
        run(athlete_id, stop)


# ------------------------------------------------------------------ look first


LOOK_LINES = ("days looked at", "list requests", "workouts in the list", "here already",
              "would be downloaded", "entered by hand", "without a usable id", "without a start time",
              "units agree", "units differ")


def look(athlete_id: int) -> dict[str, int]:
    """What a sync would fetch now, counted: asks for the list only, downloads nothing, writes nothing.
    Raises ``ConnectorError``."""
    now = clock.now()
    window = window_of(athlete_id, GarminSync.objects.of(athlete_id).first(), now, asked=True)
    client = make_client(key())
    counts: Counter[str] = Counter()
    seen: set[int] = set()
    for first, last in window.slices():
        for page_number in range(MAX_PAGES):
            if counts["list requests"]:
                time.sleep(PAUSE_S)
            counts["list requests"] += 1
            page = client.search_activities(start=page_number * PAGE, limit=PAGE, start_date=first,
                                            end_date=last)
            entries = {one.number: one for raw in page if (one := garmin_api.read(raw)) is not None}
            counts["without a usable id"] += sum(1 for raw in page if garmin_api.read(raw) is None)
            unseen = [one for number, one in entries.items() if number not in seen]
            seen.update(entries)
            known = _known(athlete_id, [one.source_id for one in unseen])
            for one in unseen:
                counts["workouts in the list"] += 1
                counts["without a start time"] += one.start is None
                if one.source_id in known.recorded or one.source_id in known.stored:
                    counts["here already"] += 1
                    verdict = garmin_api.agrees(one, *known.recorded.get(one.source_id, (None, None)))
                    counts["units agree"] += verdict is True
                    counts["units differ"] += verdict is False
                elif one.by_hand:
                    counts["entered by hand"] += 1
                else:
                    counts["would be downloaded"] += 1
            if len(page) < PAGE or not unseen:
                break
    counts["days looked at"] = (window.end - window.start).days + 1
    return dict(counts)


def held(athlete_id: int) -> bool:
    """Whether Garmin made us wait and the wait is not over (then nothing asks it, not even ``look``)."""
    state = GarminSync.objects.of(athlete_id).first()
    return state is not None and state.hold_until is not None and state.hold_until > clock.now()
