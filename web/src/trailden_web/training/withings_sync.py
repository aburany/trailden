"""Fetching his weights and his nights from Withings, in the worker: one fetch, one login, one state. The
nights' part is ``withings_nights``; what this text says of the list is said of the weights.

**When.** A look every five minutes (``due``): each connection is fetched at 9 in his morning and at 21
(``SLOTS``, his home zone), and soon after he asked, or the open page did because last night isn't here yet
(``withings_state.look``). Never two at once for an athlete (a database lock that a killed worker gives back).
The same look deletes a login's file that belongs to no connection (a dump from before the sign-in was
restored), and seals what an older release left in the clear.

**What one fetch reads.** What was added or corrected since the last good one, with a day of overlap; then
the whole list of the last 60 days, because a weighing he deleted is only seen by being missing from a
complete list (and only believed when a second one lacks it too: ``weight.compare``). The whole history
instead: at first, once a week, while a weight waits for that second list or can't be opened any more, and
when the 60 days lack more than is believable (three of five gone is odd, three of four hundred is not). It
is asked for by its dates (``EVER``): what Withings sends without any is not written down. An empty list
proves nothing: it moves no mark and removes nothing. An entry that can't be read is counted and left out,
alone.

**The login.** Renewed when it is about to end, or once when Withings refuses it; the new one is on the disk
before it is used (``withings_login``). A disk that can't take it is found out before Withings is asked: a new
login it gave begins the end of the old one.

**After a failure** the next try waits longer each time: 1, 2, 4 ... 24 hours after a refusal (or as long as
Withings asks), 1, 2, 4, 6 hours when it can't be reached or is too slow (``RUN_FOR_S``). The waits are in the
database, so a restart changes nothing.

**A try is written down as failed before its first request** (``cut_off``), and put right when it ends. So a
worker that is killed leaves a failure behind: said on the page, counted for the status page, and tried again
after 10 minutes, then 1, 2, 4, 6 hours. What it had stored stays. A worker that is asked to stop is no
failure: it hears of it 5 seconds later (``PROCRASTINATE_WORKER_DEFAULTS``) and ends after the request it
is in.

**One part doesn't stop the other.** What was read well is remembered (``done``) also when what comes after it
fails; and weights that are not believed don't keep the nights away. When the nights alone don't come
(refused, no answer, one we can't read, or a list that isn't believed), the fetch has gone well: the weights
came with the same login a moment before. They go on at their times, and ``nights_result`` says what is wrong
(``withings_state.nights_fail``). The nights are tried again after ten minutes, then each time after as long
as they have failed so far, and with every fetch of a slot. Only "too many requests" holds up everything.

**Without the server's encryption key** (``sealing``) nothing could be stored, so nothing is asked for.

Logged: our own words and codes. No number of Withings', and no count of his weights: he may paste a log.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
from datetime import time as time_of_day
from typing import Any

from django.db.models import Q

from trailden_connectors.errors import ErrorCode
from trailden_connectors.withings import (
    NIGHTS,
    RENEW_BEFORE_S,
    WEIGHTS,
    NightPage,
    Page,
    Tokens,
    WithingsClient,
    WithingsError,
)
from trailden_connectors.withings_login import LoginGone
from trailden_web import clock
from trailden_web.training import days, locks, sealing, sleep, weight, withings_nights, withings_state
from trailden_web.training.codes import (
    WITHINGS_CUT_OFF,
    WITHINGS_INTERNAL,
    WITHINGS_LOGIN_LOST,
    WITHINGS_LOGIN_NOT_SAVED,
    WITHINGS_NIGHTS_NOT_BELIEVED,
    WITHINGS_NO_STORAGE_KEY,
    WITHINGS_NOT_BELIEVED,
    WITHINGS_OK,
    WITHINGS_STOPPED,
    withings_failure,
)
from trailden_web.training.models import WithingsLink

LOGGER = logging.getLogger("trailden_web.training")

SLOTS = (time_of_day(9), time_of_day(21))
RESUME = withings_state.GO_ON
OVERLAP = timedelta(days=1)
RECENT = timedelta(days=60)
EVER = datetime.fromtimestamp(1, UTC)
WHOLE_EVERY = timedelta(days=7)
MAX_PAGES = 200
RUN_FOR_S = 200.0  # one fetch; well under ``withings_state.RUN_AT_MOST``. More is an outage, not patience
PART_FOR_S = 140.0  # after so long no new part of a long history is begun: the next fetch goes on
REFUSED_WAITS = tuple(timedelta(hours=hours) for hours in (1, 2, 4, 8, 16, 24))
OUTAGE_WAITS = tuple(timedelta(hours=hours) for hours in (1, 2, 4, 6))
# Not his or our mistake: worth asking again soon.
OUTAGES = frozenset({ErrorCode.NETWORK.value, ErrorCode.UNAVAILABLE.value, WITHINGS_LOGIN_NOT_SAVED,
                     WITHINGS_NO_STORAGE_KEY, WITHINGS_INTERNAL})

# A stop asked for while a request runs is seen after it.
Stop = Callable[[], bool]


class _Stopped(Exception):
    pass


class _Failed(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass
class _Counts:
    values: dict[str, int] = field(default_factory=dict)

    def add(self, **more: int) -> None:
        for name, number in more.items():
            self.values[name] = self.values.get(name, 0) + number


def due(now: datetime) -> list[int]:
    """The athletes whose weights are to be fetched now."""
    far = now + withings_state.TOO_FAR
    ready = (Q(next_at__lte=now) | Q(next_at__gt=far)) & (
        Q(hold_until__isnull=True) | Q(hold_until__lte=now) | Q(hold_until__gt=far))
    return list(WithingsLink.objects.exclude(mark="").filter(ready).order_by("next_at")
                .values_list("athlete_id", flat=True))


def run(athlete_id: int, stop: Stop) -> str | None:
    """Fetch, if it is due. The result's code; None: nothing to do, or the connection went away."""
    with locks.withings_lock(athlete_id) as mine:
        if not mine:
            return None
        now = clock.now()
        if athlete_id not in due(now):
            return None
        link = WithingsLink.objects.of(athlete_id).get()
        # Before the first request: whatever happens to this process, this try is on record as failed.
        again = now + (OUTAGE_WAITS[min(link.outages, len(OUTAGE_WAITS)) - 1] if link.outages else RESUME)
        if not _write(link, started_at=now, last_run_at=now, next_at=again, hold_until=again,
                      result=WITHINGS_CUT_OFF, counts={}, outages=link.outages + 1,
                      failing_since=_failing_since(link, now)):
            return None
        counts = _Counts()
        done: dict[str, Any] = {}
        try:
            _fetch(link, now, stop, counts, done)
            result = WITHINGS_OK
        except (weight.ConnectionGone, LoginGone):
            return None  # his disconnect has cleared the row, or his new connect asked for a fetch itself
        except _Stopped:
            _write(link, started_at=None, next_at=now + RESUME, hold_until=None, result=WITHINGS_STOPPED,
                   counts=counts.values, outages=link.outages, failing_since=link.failing_since,
                   **_kept(done))
            return WITHINGS_STOPPED
        except _Failed as failure:
            result = failure.code
            LOGGER.warning("withings fetch %s", withings_failure(result, "the app"))
            _refused(link, now, result, counts, None, done)
        except WithingsError as error:
            result = error.code.value
            LOGGER.warning("withings fetch %s", withings_failure(result, error.stage))
            if error.number is not None:
                counts.add(withings_status=error.number)
            _refused(link, now, result, counts, error.retry_after, done)
        except Exception:
            _refused(link, now, WITHINGS_INTERNAL, counts, None, done)
            raise  # the job logs its class name
        else:
            slot = next_slot(now, days.home_zone_of(athlete_id))
            following = min(slot, done.get("next_at", slot))
            _write(link, started_at=None, next_at=following, hold_until=None, refusals=0, outages=0,
                   last_ok_at=now, failing_since=None, result=result, counts=counts.values, **_kept(done))
            LOGGER.info("withings fetch: ok")
        return result


def next_slot(now: datetime, home: tzinfo) -> datetime:
    """The next of ``SLOTS`` on his clock, also when it is minutes away: what the page asked for just before 9
    may have been too early for last night."""
    here = now.astimezone(home)
    slots = (datetime.combine(here.date() + timedelta(days=n), slot, home).astimezone(UTC)
             for n in range(3) for slot in SLOTS)
    return next(slot for slot in slots if slot > now)


def _kept(done: dict[str, Any]) -> dict[str, Any]:
    """What to remember of a fetch, whatever it came to."""
    return {name: value for name, value in done.items() if name != "next_at"}


def _write(link: WithingsLink, **values: Any) -> bool:
    """Only while it is still the same connection."""
    return WithingsLink.objects.of(link.athlete_id).filter(mark=link.mark).update(**values) == 1


def _failing_since(link: WithingsLink, now: datetime) -> datetime:
    return link.failing_since if link.failing_since is not None and link.failing_since <= now else now


def _refused(link: WithingsLink, now: datetime, code: str, counts: _Counts, asked: int | None,
             done: dict[str, Any]) -> None:
    outage = code in OUTAGES
    so_far = link.outages if outage else link.refusals
    waits = OUTAGE_WAITS if outage else REFUSED_WAITS
    wait = max(waits[min(so_far, len(waits) - 1)], timedelta(seconds=asked or 0))
    _write(link, started_at=None, next_at=now + wait, hold_until=now + wait, result=code,
           counts=counts.values, failing_since=_failing_since(link, now),
           outages=link.outages + outage, refusals=link.refusals + (not outage), **_kept(done))


class _Session:
    """The client with his login: renewed when needed."""

    def __init__(self, link: WithingsLink, client: WithingsClient, stop: Stop) -> None:
        self._link = link
        self._client = client
        self._stop = stop
        self._file = withings_state.login_file(link.athlete_id)
        login = self._file.read(link.mark)
        if login is None:
            raise _Failed(WITHINGS_LOGIN_LOST)
        self._login: Tokens = login
        self._renewed = False
        self._began = time.monotonic()

    def _renew(self) -> None:
        try:
            self._file.try_out(self._link.mark)
            self._login = self._client.refresh(self._login)
            self._renewed = True
            self._file.replace(self._link.mark, self._login)
        except OSError as error:
            # A new login that isn't stored isn't used: until it is, Withings takes the old one, for 8 hours.
            LOGGER.error("a renewed withings login can't be stored: %s", type(error).__name__)
            raise _Failed(WITHINGS_LOGIN_NOT_SAVED) from None
        if self._stop():
            raise _Stopped

    def weights(self, **what: Any) -> Iterator[Page]:
        """Every answer of one list, to the end."""
        return self._pages(self._client.weights, WEIGHTS, what)

    def nights(self, **what: Any) -> Iterator[NightPage]:
        return self._pages(self._client.nights, NIGHTS, what)

    def enough(self) -> bool:
        """A long history had better go on in the next fetch."""
        return self._stop() or time.monotonic() - self._began > PART_FOR_S

    def _pages[P: (Page, NightPage)](self, ask: Callable[..., P], stage: str, what: dict[str, Any]
                                     ) -> Iterator[P]:
        offset: int | None = None
        for _ in range(MAX_PAGES):
            if self._stop():
                raise _Stopped
            if time.monotonic() - self._began > RUN_FOR_S:
                raise WithingsError(ErrorCode.NETWORK, stage=stage)
            page = self._page(ask, offset, what)
            yield page
            if page.next_offset is None:
                return
            offset = page.next_offset
        raise WithingsError(ErrorCode.BAD_RESPONSE, stage=stage)

    def _page[P: (Page, NightPage)](self, ask: Callable[..., P], offset: int | None, what: dict[str, Any]
                                    ) -> P:
        if not self._renewed and self._login.expires_at - RENEW_BEFORE_S <= clock.now().timestamp():
            self._renew()
        try:
            return ask(self._login.access, offset=offset, **what)
        except WithingsError as error:
            if error.code is not ErrorCode.TOKEN_REJECTED or self._renewed:
                raise
        self._renew()
        return ask(self._login.access, offset=offset, **what)


def _fetch(link: WithingsLink, now: datetime, stop: Stop, counts: _Counts, done: dict[str, Any]) -> None:
    """Everything one fetch reads and stores. ``done``: what to remember of it, part by part."""
    if sealing.sealer() is None:
        raise _Failed(WITHINGS_NO_STORAGE_KEY)
    sealing.move_all_clear([link.athlete_id])
    if (link.nights_account or "") != link.account:
        sleep.forget_other_nights(link.athlete_id)
        link.refresh_from_db(fields=["nights_account", *withings_state.NO_NIGHTS_READ])
    session = _Session(link, withings_state.make_client(), stop)
    not_believed: _Failed | None = None
    try:
        done.update(_weights(link, now, session, counts))
    except _Failed as failure:
        if failure.code != WITHINGS_NOT_BELIEVED:
            raise
        not_believed = failure
    trouble = ""
    try:
        withings_nights.Fetch(link, now, session.nights, session.enough, counts.values, done).run()
    except withings_nights.NotBelieved:
        trouble = WITHINGS_NIGHTS_NOT_BELIEVED
    except WithingsError as error:
        # "Wait" is said to the whole connection, and what the login comes to concerns all of it.
        if error.stage != NIGHTS or error.code is ErrorCode.RATE_LIMITED:
            raise
        trouble = error.code.value
        if error.number is not None:
            counts.add(withings_status=error.number)
    if trouble:
        LOGGER.warning("withings fetch %s", withings_failure(trouble, NIGHTS))
    failing = withings_state.since_connected(link, link.nights_failing_since, now) or now
    done.update(nights_result=trouble or None, nights_failing_since=failing if trouble else None)
    if trouble and trouble != WITHINGS_NIGHTS_NOT_BELIEVED:
        done["next_at"] = now + max(RESUME, now - failing)
    if not_believed is not None:
        raise not_believed


def _weights(link: WithingsLink, now: datetime, session: _Session, counts: _Counts) -> dict[str, Any]:
    """The weights' part; what to remember of it."""
    # A moment of the future was written by a wrong clock: as if there were none.
    changes = link.changes_until if link.changes_until is not None and link.changes_until <= now else None
    lately = link.whole_at is not None and timedelta(0) <= now - link.whole_at < WHOLE_EVERY
    whole = changes is None or not lately or weight.some_missing(link.athlete_id) \
        or weight.of_the_scale(link.athlete_id)[1] > 0
    if changes is not None:
        for page in session.weights(changed_since=changes - OVERLAP):
            _keep(link, page, counts)
    if not whole:
        any_listed, not_believed = _complete(link, session, now - RECENT, now, counts)
        whole = not_believed > 0  # few of the last 60 days can be few of everything
    if whole:
        any_listed, not_believed = _complete(link, session, None, now, counts)
        if not_believed > weight.MISSING_ALWAYS_BELIEVED:
            raise _Failed(WITHINGS_NOT_BELIEVED)
    if not any_listed:
        return {}  # an empty list may be a broken answer: the next fetch asks for the same time again
    if whole:
        sealing.wipe_the_old_table()  # what the update may have left of the clear ones
    return {"changes_until": now, **({"whole_at": now} if whole else {})}


def _complete(link: WithingsLink, session: _Session, since: datetime | None, now: datetime,
              counts: _Counts) -> tuple[bool, int]:
    """The complete list since a moment (None: ever), stored and compared with what we have. Whether it lists
    anything, and how many of ours are missing from it unbelievably (``weight.compare``)."""
    listed: set[int] = set()
    seen = dict.fromkeys(("doubtful", "others", "odd", "empty", "not_believed"), 0)
    unnamed = 0
    for page in session.weights(days=(since or EVER, now + timedelta(days=1))):
        _keep(link, page, counts)
        for name in ("doubtful", "others", "odd", "empty"):
            seen[name] += getattr(page, name)
        listed.update(one.number for one in page.weighings)
        listed.update(page.unread)
        unnamed += page.unnamed
    if not unnamed:  # one without an id may be the one that seems to be missing
        # An hour in from the list's edge, where the two clocks could differ.
        found = weight.compare(link.athlete_id, link.mark, listed,
                               None if since is None else since + timedelta(hours=1))
        counts.add(removed=found.removed)
        seen["not_believed"] = found.not_believed
    counts.values.update(seen)  # of the last list alone: a second one would count the same again
    return bool(listed), seen["not_believed"]


def _keep(link: WithingsLink, page: Page, counts: _Counts) -> None:
    kept = weight.keep(link.athlete_id, link.mark, page.weighings, page.not_his)
    counts.add(new=kept.new, changed=kept.changed, removed=kept.removed)
