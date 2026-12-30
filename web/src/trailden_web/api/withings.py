"""The Withings part of the Settings page (``training/withings_state.py`` says how each works).

- ``GET withings``: whether it is connected, and how the last fetch went. The page asks again while one runs.
- ``POST withings/connect``: the address at Withings to send him to. He comes back to ``/withings/return``.
- ``POST withings/run``: "Fetch now".
- ``POST withings/disconnect``: forget the login; ``keep_weights`` says what happens to the scale's weights
  and the mat's nights.
  ``at_withings`` in its answer: whether Withings took the permission back.

``409``, and nothing done: ``no_key``, ``no_storage_key``, ``no_return_address``, ``not_connected``,
``running``, ``waiting``, ``too_soon``, ``login_file``. No answer holds a token, an id of Withings', a
weight or a number of a night.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from django.http import HttpRequest
from ninja import Router, Schema
from pydantic import ConfigDict

from trailden_web import clock
from trailden_web.api.core import ApiError, athlete
from trailden_web.api.schemas import responses
from trailden_web.core.models import Athlete
from trailden_web.training import days, withings_state
from trailden_web.training.withings_state import LinkRefused, Told

router = Router(tags=["withings"])


class WithingsCounts(Schema):
    """What the last fetch did: numbers of weighings and of times in bed (``nights_...``), never what they
    say."""

    new: int
    changed: int
    removed: int
    doubtful: int  # left out: Withings says they may be another user's
    others: int  # left out: not surely his, or no real weighing
    odd: int  # left out: no weight a person has
    not_believed: int  # kept although the list lacked them: too many at once
    nights_new: int
    nights_changed: int
    nights_removed: int
    nights_others: int  # left out: from a watch, not from a mat
    nights_odd: int  # left out: it can't be read
    nights_not_believed: int
    withings_status: int  # the status number Withings refused the fetch with; 0: none


class Withings(Schema):
    """Moments are on the clock of his home zone. ``result``: a code (``codes.WITHINGS_RESULTS``); empty: not
    fetched yet."""

    has_key: bool  # the client id and secret are set on the server
    has_storage_key: bool  # and the key everything of Withings' is encrypted with
    connected: bool
    running: bool  # a fetch runs, or will in a moment
    last_run_at: datetime | None
    last_ok_at: datetime | None
    hold_until: datetime | None  # after a failure: no try of its own before this
    result: str
    counts: WithingsCounts
    scale_weights: int  # how many of the scale's weights are stored
    unreadable: int  # how many of them can't be opened
    nights: int  # the same two of the mat's: every time in bed, naps too
    unreadable_nights: int
    nights_result: str  # why the nights alone could not be fetched the last time, as ``result``; empty: no
    sleep_refused: bool  # connected, and Withings gives the weights only: he left sleep out when he signed in


class WithingsDisconnected(Withings):
    at_withings: Told


class WithingsConnect(Schema):
    url: str


class WithingsDisconnectIn(Schema):
    model_config = ConfigDict(extra="forbid", strict=True)

    keep_weights: bool


@router.get("/withings", operation_id="withings", response=responses(Withings))
def withings(request: HttpRequest) -> Withings:
    return _state(athlete(request))


@router.post("/withings/connect", operation_id="connect_withings", response=responses(WithingsConnect, 409))
def connect_withings(request: HttpRequest) -> WithingsConnect:
    who = athlete(request)
    return WithingsConnect(url=_or_refused(lambda: withings_state.begin(who, clock.now())))


@router.post("/withings/run", operation_id="run_withings", response=responses(Withings, 409))
def run_withings(request: HttpRequest) -> Withings:
    who = athlete(request)
    _or_refused(lambda: withings_state.ask(who, clock.now()))
    return _state(who)


@router.post("/withings/disconnect", operation_id="disconnect_withings",
             response=responses(WithingsDisconnected, 409, 422))
def disconnect_withings(request: HttpRequest, body: WithingsDisconnectIn) -> WithingsDisconnected:
    who = athlete(request)
    told = _or_refused(lambda: withings_state.disconnect(who, keep_weights=body.keep_weights))
    return WithingsDisconnected(**_state(who).model_dump(), at_withings=told)


def _or_refused[T](change: Callable[[], T]) -> T:
    try:
        return change()
    except LinkRefused as refused:
        raise ApiError(409, refused.code.value) from None


def _state(who: Athlete) -> Withings:
    now, home = clock.now(), days.home_zone_of(who)
    found = withings_state.state_of(who, now)

    def there(moment: datetime | None) -> datetime | None:
        return None if moment is None else moment.astimezone(home)

    held = found.hold_until is not None and found.hold_until > now
    return Withings(
        has_key=found.has_key, has_storage_key=found.has_storage_key, connected=found.connected,
        running=found.running,
        last_run_at=there(found.last_run_at), last_ok_at=there(found.last_ok_at),
        hold_until=there(found.hold_until) if held else None,
        result=found.result,
        counts=WithingsCounts(**{name: found.counts.get(name, 0) for name in WithingsCounts.model_fields}),
        scale_weights=found.scale_weights, unreadable=found.unreadable, nights=found.nights,
        unreadable_nights=found.unreadable_nights, nights_result=found.nights_result,
        sleep_refused=found.sleep_refused)
