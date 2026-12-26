"""The page "Thresholds": the values the load is worked out with, typed in, accepted, dismissed or removed.

- ``GET thresholds``: every key, its value in force today and its history. Fast: the entries only.
- ``GET thresholds/offers``: one list of suggestions (``open`` or ``steps``). It reads the curves of the
  workouts, so the page asks for it apart. The resting heart rate's comes from what the watch wrote into the
  files: it says which days it rests on and which workouts' load would change.
- ``POST thresholds/entries``: values typed in, in force from a day (or for all his past workouts).
- ``POST thresholds/remove``: one value taken back, named with the value he saw.
- ``POST thresholds/accept`` and ``POST thresholds/dismiss``: one suggestion (with the max heart rate it
  needs). There is no call that takes a whole list.

**Nothing here decides a value**: a change is what he typed, or a suggestion he named, made again and
compared under the lock (``training/thresholds.py``). Every change is stored whole or not at all, and the
load from its day on is worked out again by the worker (``GET freshness`` says ``pending`` meanwhile).

Refusals, nothing stored: a value or a day that can't be, ``422`` at its field (``value_out_of_range``,
``beats_not_whole``, ``repeated_key``, ``day_refused``, ``threshold_not_under_max``); a change that doesn't
go with what is stored, ``409`` (``threshold_not_under_max``, ``max_needed``, ``entry_changed``,
``suggestion_gone``, ``one_at_a_time``); the athlete's lock not free within a few seconds, ``409 busy``.
"""

from __future__ import annotations

from collections.abc import Callable

from django.http import HttpRequest
from ninja import Router, Status

from trailden_web import clock
from trailden_web.api.core import NOT_FOUND, ApiError, as_known, athlete, log_unknown
from trailden_web.api.schemas import (
    RestingFiles,
    Sport,
    ThresholdAcceptIn,
    ThresholdBasis,
    ThresholdConfidence,
    ThresholdDay,
    ThresholdDismissIn,
    ThresholdEvidence,
    ThresholdInForce,
    ThresholdKey,
    ThresholdOffer,
    ThresholdOfferList,
    ThresholdOfferRef,
    ThresholdOffers,
    ThresholdRemoveIn,
    ThresholdReworks,
    Thresholds,
    ThresholdSource,
    ThresholdStored,
    ThresholdValues,
    ThresholdValuesIn,
    ThresholdWarning,
    responses,
)
from trailden_web.api.workout import BUSY
from trailden_web.core.models import Athlete
from trailden_web.training import locks, thresholds, thresholds_read
from trailden_web.training.thresholds import OfferRef, Offers, Refusal, ThresholdRefused

router = Router(tags=["thresholds"])


@router.get("/thresholds", operation_id="thresholds", response=responses(Thresholds))
def thresholds_page(request: HttpRequest) -> Thresholds:
    return _page(athlete(request))


@router.get("/thresholds/offers", operation_id="threshold_offers",
            response=responses(ThresholdOfferList, 422))
def threshold_offers(request: HttpRequest, offers: ThresholdOffers) -> ThresholdOfferList:
    """One list of suggestions, made from the workouts as they are now."""
    found = thresholds_read.offered(athlete(request), Offers(offers.value), clock.now())
    unknown = sum(as_known(ThresholdWarning, w) is None for o in found.offers for w in o.warnings)
    log_unknown("threshold_offers", "warning", unknown)
    return ThresholdOfferList(offers=offers, items=[_offer(o) for o in found.offers],
                              resting_hr_files=RestingFiles(found.resting_hr_files.value))


@router.post("/thresholds/entries", operation_id="set_thresholds",
             response=responses(Thresholds, 409, 422))
def set_thresholds(request: HttpRequest, body: ThresholdValuesIn) -> Thresholds:
    """Stores values typed in, in one change; answers the page's values."""
    who = athlete(request)
    keys = [item.key.value for item in body.values]
    for i, key in enumerate(keys):
        if key in keys[:i]:
            raise ApiError(422, Refusal.REPEATED_KEY, loc=("body", "values", i, "key"))
    try:
        _changed(lambda: thresholds.set_values(who, {v.key.value: v.value for v in body.values}, body.since,
                                               now=clock.now()))
    except ThresholdRefused as exc:
        loc = ("body", "since") if exc.code is Refusal.DAY or exc.key is None else (
            "body", "values", keys.index(exc.key), "value")
        raise ApiError(422, exc.code.value, loc=loc) from None
    return _page(who)


@router.post("/thresholds/remove", operation_id="remove_threshold",
             response=responses(Thresholds, 404, 409, 422))
def remove_threshold(request: HttpRequest, body: ThresholdRemoveIn) -> Thresholds:
    """Takes one value back: the one before it counts again. Answers the page's values."""
    who = athlete(request)
    if not _or_conflict(lambda: thresholds.remove_entry(who, body.id, body.value)):
        raise ApiError(404, NOT_FOUND)
    return _page(who)


@router.post("/thresholds/accept", operation_id="accept_threshold", response=responses(Thresholds, 409, 422))
def accept_threshold(request: HttpRequest, body: ThresholdAcceptIn) -> Thresholds:
    """Accepts one suggestion, or a threshold heart rate with the max it needs; answers the page's values."""
    who = athlete(request)
    _or_conflict(lambda: thresholds.accept_offers(who, Offers(body.offers.value),
                                                  [_ref(r) for r in body.accept], now=clock.now()))
    return _page(who)


@router.post("/thresholds/dismiss", operation_id="dismiss_threshold",
             response={204: None, **{k: v for k, v in responses(None, 409, 422).items() if k != 200}})
def dismiss_threshold(request: HttpRequest, body: ThresholdDismissIn) -> Status[None]:
    """Says no to one suggestion for 90 days. No threshold and no load changes."""
    who = athlete(request)
    _or_conflict(lambda: thresholds.dismiss_offer(who, Offers(body.offers.value), _ref(body.dismiss),
                                                  now=clock.now()))
    return Status(204, None)


def _changed[T](change: Callable[[], T]) -> T:
    try:
        return change()
    except locks.AthleteBusy:
        raise ApiError(409, BUSY) from None


def _or_conflict[T](change: Callable[[], T]) -> T:
    """A change of what is stored: what it doesn't go with is a 409."""
    try:
        return _changed(change)
    except ThresholdRefused as exc:
        raise ApiError(409, exc.code.value) from None


def _ref(ref: ThresholdOfferRef) -> OfferRef:
    return OfferRef(ref.key.value, ref.made_at, ref.value)


def _page(who: Athlete) -> Thresholds:
    found = thresholds_read.overview(who, clock.now())
    return Thresholds(today=found.today, keys=[_values(k) for k in found.keys])


def _values(found: thresholds_read.KeyValues) -> ThresholdValues:
    now = found.in_force
    return ThresholdValues(
        key=ThresholdKey(found.key), low=found.low, high=found.high,
        in_force=None if now is None else ThresholdInForce(
            value=now.value, source=ThresholdSource(now.source.value),
            confidence=ThresholdConfidence(now.confidence.value), since=now.since,
            back_dated=now.back_dated),
        entries=[ThresholdStored(id=e.entry_id, value=e.value, since=e.since, accepted=e.accepted,
                                 confidence=ThresholdConfidence(e.confidence.value),
                                 back_dated=e.back_dated, made_on=e.made_on) for e in found.entries])


def _offer(found: thresholds_read.Offer) -> ThresholdOffer:
    s, needs = found.suggestion, found.needs
    return ThresholdOffer(
        key=ThresholdKey(s.key), made_at=s.made_at, value=s.value, made_on=found.made_on, since=found.since,
        back_dated=s.back_dated, in_force=found.in_force, step_before=found.step_before,
        confidence=ThresholdConfidence(s.confidence.value), basis=as_known(ThresholdBasis, s.basis),
        warnings=[w for word in found.warnings if (w := as_known(ThresholdWarning, word)) is not None],
        needs=None if needs is None else ThresholdOfferRef(
            key=ThresholdKey(needs.key), made_at=needs.made_at, value=needs.value),
        fits=found.fits, evidence=[_evidence(e) for e in found.evidence],
        days=[ThresholdDay(day=d.day, bpm=d.bpm) for d in s.days],
        reworks=None if found.reworks is None else [
            ThresholdReworks(sport=as_known(Sport, sport) or Sport.OTHER, workouts=n)
            for sport, n in found.reworks])


def _evidence(found: thresholds_read.EvidenceView) -> ThresholdEvidence:
    e = found.evidence
    named = {name: e.numbers.get(name) for name in (
        "best_20min_power_w", "best_20min_hr_bpm", "best_hr_bpm", "best_hr_window_s", "peak_5s_hr_bpm",
        "best_3min_speed_mps", "best_5min_speed_mps", "best_10min_speed_mps", "best_20min_speed_mps")}
    return ThresholdEvidence(
        workout_id=found.activity_id, day=found.day, sport=as_known(Sport, e.family) or Sport.OTHER,
        hard=e.hard, **named)
