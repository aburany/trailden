"""Fetching the nights of his Withings mat: the second part of a fetch (``withings_sync`` runs it, with the
same login, right after the weights).

**What one fetch reads.** What was added or corrected since the last good one, with a day of overlap; then the
whole list of the last 60 days, because a night he deleted is only seen by being missing (``weight.settle``
says when that is believed). The whole history instead: at first, every four weeks, when one from before those
60 days waits for a second list or any can't be opened, and when the 60 days lack more than is believable.

**"A single call can span up to 7 days"** stands under one of the two dates in Withings' reference, and
nothing says what happens to a longer question. So a list is asked for in one go, and its answer is only taken
for complete when it holds nights more than a week apart. Refused, not answered in time, or nothing further
apart than that: asked for again week by week (``_weeks``). For the last 60 days only when a night we have is
missing from the answer: otherwise there is nothing to find out.

**Week by week** goes backwards from tomorrow, at most ``WEEKS_A_RUN`` in one fetch, fewer when the answers
are slow or the worker is stopped; how far it came is kept (``nights_back_to``), and the next part comes ten
minutes later, also when a week on the way failed. Each week shares a day with the next: nobody says what
comes of a night that lies across their edge. The first time it goes back to before there were mats, whatever
is missing on the way (he may not have used his for a year); unless there is no night at all, which one
question without days in it tells (``_any``). Later, and then, it ends after half a year without a night (five
weeks, if there never was one), past the oldest night we have.

**He left sleep out when he signed in**: Withings refuses this list and gives the weights. That is no failure:
it is said on the page and in the settings, and asked again after a week, or when he presses "Fetch now". It
is taken for that only when Withings says so in its own words, and no list of nights was ever answered over
this connection. Every other refusal is a failure of the nights, tried again with the next fetch
(``withings_sync``).

An empty list proves nothing and removes nothing. While there is no night at all the history is looked for
once a day, so a mat he buys later is found. ``date`` in an entry is not used: which day a night belongs to is
ours.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from trailden_connectors.errors import ErrorCode
from trailden_connectors.withings import NIGHTS, NightPage, WithingsError
from trailden_web.training import sleep, withings_state
from trailden_web.training.models import WithingsLink
from trailden_web.training.weight import MISSING_ALWAYS_BELIEVED

OVERLAP = timedelta(days=1)
RECENT_DAYS = 60
WHOLE_EVERY = timedelta(days=28)
NONE_YET_EVERY = timedelta(days=1)
REFUSED_FOR = timedelta(days=7)
EVER = date(2014, 1, 1)  # before the first mat
WEEK = 7
WEEKS_A_RUN = 60
EMPTY_WEEKS = 26
EMPTY_WEEKS_NONE_YET = 5
MARGIN = timedelta(days=2)  # from a list's edge, where the days of a night could be counted differently

Pages = Callable[..., Iterator[NightPage]]


class NotBelieved(Exception):
    """A list lacks so many nights that it is more likely broken than true."""


@dataclass
class Listed:
    """What a list held."""

    numbers: set[int]
    others: int = 0
    odd: int = 0
    empty: int = 0
    unfinished: int = 0
    unnamed: int = 0
    first: datetime | None = None  # the ends of its first and its last night
    last: datetime | None = None

    def spans_more_than_a_week(self) -> bool:
        return self.first is not None and self.last is not None \
            and self.last - self.first > timedelta(days=WEEK + 1)


class Fetch:
    """One fetch of the nights. ``pages`` asks (``withings_sync``'s session); ``done`` takes what to remember
    of it, as far as it went well, and ``counts`` what it did."""

    def __init__(self, link: WithingsLink, now: datetime, pages: Pages, enough: Callable[[], bool],
                 counts: dict[str, int], done: dict[str, Any]) -> None:
        self._link, self._now, self._pages, self._enough = link, now, pages, enough
        self._counts, self._done = counts, done
        self._today = now.astimezone(UTC).date()

    def run(self) -> None:
        link, now = self._link, self._now
        refused = withings_state.since_connected(link, link.nights_refused_at, now)
        if refused is not None and now - refused < REFUSED_FOR and not withings_state.was_asked(link, now):
            return
        try:
            self._read()
        except WithingsError as error:
            # The weights came with this very login: so it is the sleep that isn't allowed, not the login.
            if (error.stage != NIGHTS or error.code not in (ErrorCode.FORBIDDEN, ErrorCode.TOKEN_REJECTED)
                    or error.number is None or "nights_until" in self._done
                    or withings_state.since_connected(link, link.nights_until, now) is not None):
                raise
            self._done["nights_refused_at"] = now
        else:
            self._done["nights_refused_at"] = None

    def _read(self) -> None:
        link, now = self._link, self._now
        changes = withings_state.since_connected(link, link.nights_until, now)
        whole_at = withings_state.since_connected(link, link.nights_whole_at, now)
        back_to = link.nights_back_to if changes is not None else None
        held = sleep.of_the_mat(link.athlete_id)
        recent = self._today - timedelta(days=RECENT_DAYS)
        if changes is not None:
            for page in self._pages(changed_since=changes - OVERLAP):
                self._keep(page)
        whole = (back_to is not None or changes is None or whole_at is None or held.unreadable > 0
                 or now - whole_at >= (WHOLE_EVERY if held.stored else NONE_YET_EVERY)
                 or (held.missing is not None and held.missing < recent + MARGIN)
                 or (not held.stored and self._counts.get("nights_new", 0) > 0))
        if not whole and not self._recent(recent):
            whole = True  # few of the last 60 days can be few of everything
        if whole:
            # Until nights have been read to the very beginning once, it counts as never read.
            first_time = whole_at is None or not held.stored
            if first_time:
                self._done["nights_whole_at"] = None
            if self._history(back_to, held, first_time=first_time):
                self._done["nights_whole_at"] = now
            else:
                self._done["next_at"] = now + withings_state.GO_ON
        self._done["nights_until"] = now

    def _add(self, **more: int) -> None:
        for name, number in more.items():
            self._counts[name] = self._counts.get(name, 0) + number

    # --- one list

    def _keep(self, page: NightPage) -> None:
        kept = sleep.keep(self._link.athlete_id, self._link.mark, page.nights, page.others)
        self._add(nights_new=kept.new, nights_changed=kept.changed, nights_removed=kept.removed)

    def _list(self, first: date, last: date, into: Listed | None = None) -> Listed:
        listed = into or Listed(set())
        for page in self._pages(days=(first, last)):
            self._keep(page)
            listed.numbers.update(one.number for one in page.nights)
            listed.numbers.update(page.unread)
            listed.others += len(page.others)
            listed.odd += page.odd
            listed.empty += page.empty
            listed.unfinished += page.unfinished
            listed.unnamed += page.unnamed
            for night in page.nights:
                listed.first = min(listed.first or night.end, night.end)
                listed.last = max(listed.last or night.end, night.end)
        return listed

    def _in_one_go(self, first: date, last: date) -> Listed | None:
        """None: Withings doesn't take so long a question, or can't answer it. When it answers nothing at all,
        the first week says so."""
        try:
            return self._list(first, last)
        except WithingsError as error:
            if error.stage != NIGHTS or error.code in (
                    ErrorCode.RATE_LIMITED, ErrorCode.FORBIDDEN, ErrorCode.TOKEN_REJECTED):
                raise
            return None

    def _compared(self, listed: Listed, first: date | None, last: date | None) -> int:
        """What is missing goes, or is marked. How many are missing unbelievably."""
        # Of the last list alone: a second one would count the same again.
        self._counts.update(nights_others=listed.others, nights_odd=listed.odd, nights_empty=listed.empty,
                            nights_unfinished=listed.unfinished, nights_not_believed=0)
        if listed.unnamed:  # one without an id may be the one that seems to be missing
            return 0
        found = sleep.compare(self._link.athlete_id, self._link.mark, listed.numbers, first, last)
        self._add(nights_removed=found.removed)
        self._counts["nights_not_believed"] = found.not_believed
        return found.not_believed

    # --- what is asked for

    def _recent(self, since: date) -> bool:
        """The last 60 days. False: more is missing than can be believed."""
        last = self._today + timedelta(days=1)
        listed = self._in_one_go(since, last)
        if listed is None or not listed.spans_more_than_a_week():
            have = sleep.numbers(self._link.athlete_id, since + MARGIN)
            if listed is None or not have <= listed.numbers:
                listed = Listed(set())
                for _, first, end in _weeks(last, since):
                    self._list(first, end, listed)
        return self._compared(listed, since + MARGIN, None) <= MISSING_ALWAYS_BELIEVED

    def _history(self, back_to: date | None, held: sleep.Held, *, first_time: bool) -> bool:
        """Everything; or the next part of it. True: it is all read."""
        tomorrow = self._today + timedelta(days=1)
        if back_to is None:
            listed = self._in_one_go(EVER, tomorrow)
            if listed is not None and listed.spans_more_than_a_week():
                self._believed(self._compared(listed, None, None))
                self._done["nights_back_to"] = None
                return True
        any_yet = held.stored > 0 or back_to is not None
        to_the_end = first_time and (any_yet or self._any())
        start = tomorrow if back_to is None else back_to + 2 * MARGIN
        listed, empty, low, finished = Listed(set()), 0, start, True
        failure: WithingsError | None = None
        for number, first, last in _weeks(start, EVER):
            before = len(listed.numbers)
            try:
                self._list(first, last, listed)
            except WithingsError as error:
                if number == 1:
                    raise
                failure, finished = error, False  # the next fetch goes on at this week
                break
            low = first
            empty = 0 if len(listed.numbers) > before else empty + 1
            any_yet = any_yet or empty == 0
            past = held.oldest is None or first < held.oldest - MARGIN
            if not to_the_end and past and empty >= (EMPTY_WEEKS if any_yet else EMPTY_WEEKS_NONE_YET):
                break
            if number == WEEKS_A_RUN or self._enough():
                finished = first <= EVER
                break
        self._believed(self._compared(listed, None if finished else low + MARGIN,
                                      None if back_to is None else start - MARGIN))
        self._done["nights_back_to"] = None if finished else low
        if failure is not None:
            self._done["nights_until"] = self._now
            raise failure
        return finished

    def _any(self) -> bool:
        """Is there any night? What was ever added or changed; what comes is kept."""
        found = False
        for page in self._pages(changed_since=datetime.combine(EVER, time.min, UTC)):
            self._keep(page)
            found = found or bool(page.nights or page.unread)
        return found

    def _believed(self, missing: int) -> None:
        if missing > MISSING_ALWAYS_BELIEVED:
            raise NotBelieved


def _weeks(last: date, down_to: date) -> Iterator[tuple[int, date, date]]:
    """1, and the seven days up to ``last``; 2, and seven more, of which the last is the first of those; ...
    until ``down_to`` is among them."""
    number = 0
    while last > down_to:
        number, first = number + 1, last - timedelta(days=WEEK - 1)
        yield number, first, last
        last = first
