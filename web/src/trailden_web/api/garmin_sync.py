"""The Garmin sync on the page "Settings": its switch, "Sync now", and how it goes.

- ``GET garmin-sync``: on or off, the last run and its result, what came, what didn't.
- ``PUT garmin-sync``: turns it on (the first run starts at once) or off.
- ``POST garmin-sync/run``: "Sync now".

These calls never talk to Garmin: the worker does (``training/garmin_sync.py``), and a page asks again while
``running`` or ``asked``. Refusals, nothing changed: ``409`` with ``sync_off``, ``sync_running``,
``sync_waiting`` (Garmin refused us or said how long to wait: ``hold_until``), ``sync_too_soon`` (within five
minutes of the last run) or ``sync_taken`` (another athlete has it on)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from django.http import HttpRequest
from ninja import Router

from trailden_web import clock
from trailden_web.api.core import ApiError, as_known, athlete, log_unknown
from trailden_web.api.schemas import (
    GarminSync,
    GarminSyncCounts,
    GarminSyncIn,
    GarminSyncMissed,
    GarminSyncReason,
    GarminSyncResult,
    responses,
)
from trailden_web.core.models import Athlete
from trailden_web.training import days, garmin_sync_state

router = Router(tags=["garmin-sync"])


@router.get("/garmin-sync", operation_id="garmin_sync", response=responses(GarminSync))
def garmin_sync(request: HttpRequest) -> GarminSync:
    return _page(athlete(request))


@router.put("/garmin-sync", operation_id="set_garmin_sync", response=responses(GarminSync, 409, 422))
def set_garmin_sync(request: HttpRequest, body: GarminSyncIn) -> GarminSync:
    who = athlete(request)
    if body.enabled:
        _or_conflict(lambda: garmin_sync_state.turn_on(who.pk, clock.now()))
    else:
        garmin_sync_state.turn_off(who.pk)
    return _page(who)


@router.post("/garmin-sync/run", operation_id="run_garmin_sync", response=responses(GarminSync, 409))
def run_garmin_sync(request: HttpRequest) -> GarminSync:
    who = athlete(request)
    _or_conflict(lambda: garmin_sync_state.ask(who.pk, clock.now()))
    return _page(who)


def _or_conflict(change: Callable[[], None]) -> None:
    try:
        change()
    except garmin_sync_state.SyncRefused as refused:
        raise ApiError(409, refused.why.value) from None


def _page(who: Athlete) -> GarminSync:
    found = garmin_sync_state.state_of(who.pk, clock.now())
    home = days.home_zone_of(who)

    def local(moment: datetime | None) -> datetime | None:
        return None if moment is None else moment.astimezone(home)

    result = as_known(GarminSyncResult, found.result)
    reasons = [as_known(GarminSyncReason, one.code) for one in found.missed]
    log_unknown("garmin_sync", "result", int(result is None) + sum(reason is None for reason in reasons))
    return GarminSync(
        enabled=found.enabled, running=found.running, asked=found.asked, result=result,
        last_run=local(found.last_run), last_ok=local(found.last_ok),
        failing_since=local(found.failing_since), next_run=local(found.next_run),
        hold_until=local(found.hold_until),
        counts=GarminSyncCounts(**found.counts), came_total=found.came_total, retrying=found.retrying,
        given_up=found.given_up, no_file=found.no_file,
        missed=[GarminSyncMissed(id=one.id, local_start=local(one.start), name=one.name or None,
                                 reason=reason)
                for one, reason in zip(found.missed, reasons, strict=True)])
