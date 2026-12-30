"""Withings' public API, weight and sleep: the sign-in, the list of weighings and the list of nights.

What this builds on, and which page says so, is in ``web/README.md`` ("Weight from Withings"). In short:

- He is sent to ``authorize_url``; Withings sends his browser back with a code that lives 30 seconds, which
  ``exchange`` turns into a login (``Tokens``). Asked for: ``user.metrics``, the smallest permission that
  holds weight, and ``user.activity``, which holds sleep. Weight works without the second. The first list is
  asked for weight alone, the second for the numbers in ``NIGHT_FIELDS`` alone (their terms, 8.14: no more
  than is used); nothing else in an answer is read. Not their sleep score, and no index of breathing.
- The access token lives three hours. ``refresh`` gives a new one **and a new refresh token**; the old one
  stops working eight hours later, or as soon as the new access token is used. So the new login is handed to
  ``save`` first and used only once ``save`` has returned: whatever is cut off in between, one that works is
  still stored.
- Both token calls are signed (HMAC-SHA256 with the client secret over a number Withings gives for one use):
  the secret itself is never sent.
- **Withings answers 200 to nearly everything, with a status number of its own in the body.** ``_refused``
  maps every number to one of our codes.

No error, log line or ``repr`` holds a weight, a number of a night, a time, an id, a token or Withings' own
words: only our code, the stage and the status number. The server's address is fixed here; no setting or
variable changes it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

from trailden_connectors.errors import ConnectorError, ErrorCode, status_error
from trailden_connectors.form import FormReply, FormTransport, post_form
from trailden_engine.sleep import Measured

SIGN_IN_URL = "https://account.withings.com/oauth2_user/authorize2"
BASE_URL = "https://wbsapi.withings.net"
NONCE_PATH = "/v2/signature"
TOKEN_PATH = "/v2/oauth2"  # noqa: S105 (a path)
MEASURE_PATH = "/measure"
SLEEP_PATH = "/v2/sleep"
NEEDED = "user.metrics"  # weight
SCOPE = f"{NEEDED},user.activity"  # and sleep
WEIGHTS, NIGHTS = "weights", "nights"  # the two lists, as a stage
WEIGHT_TYPE = 1
REAL_MEASURES = 1  # the category; 2 is his goals

MAX_TOKEN_BYTES = 64 * 1024
MAX_LIST_BYTES = 8 * 1024 * 1024
MAX_GROUPS = 20_000  # in one answer
RENEW_BEFORE_S = 10 * 60  # a run is over long before this
TIMEOUT_S = 8.0
WHOLE_S = 20.0
SIGN_IN_WHOLE_S = 10.0  # two calls within the code's 30 seconds
REVOKE_WHOLE_S = 5.0  # two calls, and he waits for them

# Who a weighing belongs to, in Withings' numbers. His for sure: a scale that knew him (0, 8), one he typed in
# (2), one he confirmed (7). 1 is "may be another user's". Any other number (4: the guess typed at sign-up;
# ones not known here) is left out too.
HIS = frozenset({0, 2, 7, 8})
DOUBTFUL = 1

# A person's weight. Anything else (a parcel, a cat, another unit) is not one.
MIN_KG, MAX_KG = Decimal(20), Decimal(400)
GRAM = Decimal("0.001")

# A night of his mat. ``model`` 32 is "a Sleep Monitor", 16 "a tracker" (a watch); of ``model_id`` these are
# the mats. A new mat with a number not known here is left out and counted: better none than a watch's guess.
MONITOR = 32
MATS = frozenset({60, 61, 63})  # Aura Dock, Aura Sensor, Aura Sensor V2 (the Sleep and the Sleep Analyzer)
LONGEST_NIGHT = timedelta(hours=24)
# Said to be unfinished, and over for longer than this: it is taken as it is.
UNFINISHED_FOR = timedelta(hours=12)
DAY_S = 24 * 3600
# Our name of each number, theirs, and what a person can have: a number outside is left out, not the night.
# The last word: whether 0 is a value (0 heartbeats a minute is "not measured").
NIGHT_FIELDS: Mapping[str, tuple[str, float, float, bool]] = {
    "asleep_s": ("total_sleep_time", 0, DAY_S, True), "in_bed_s": ("total_timeinbed", 0, DAY_S, True),
    "light_s": ("lightsleepduration", 0, DAY_S, True), "deep_s": ("deepsleepduration", 0, DAY_S, True),
    "rem_s": ("remsleepduration", 0, DAY_S, True), "awake_s": ("wakeupduration", 0, DAY_S, True),
    "wake_ups": ("wakeupcount", 0, 200, True), "got_up": ("out_of_bed_count", 0, 200, True),
    "to_sleep_s": ("sleep_latency", 0, DAY_S, True),
    "heart_rate": ("hr_average", 25, 220, False), "lowest_heart_rate": ("hr_min", 20, 220, False),
    "breathing": ("rr_average", 3, 60, False), "snoring_s": ("snoring", 0, DAY_S, True),
    "hrv_start": ("rmssd_start_avg", 1, 500, False), "hrv_end": ("rmssd_end_avg", 1, 500, False),
}

# Withings' numbers in the body, in the words of its reference: "Authentication failed", "Unauthorized", and
# "Invalid params: check your tokens and your params".
_LOGIN = frozenset({100, 101, 102, 200, 401})
_NOT_ALLOWED = frozenset({214, 277, 2553, 2555})
_WRONG_INPUT = frozenset(number for first, last in (
    (201, 213), (216, 218), (220, 221), (223, 223), (225, 225), (227, 230), (234, 236), (238, 238),
    (240, 252), (254, 254), (260, 267), (271, 272), (275, 276), (283, 288), (290, 290), (293, 295),
    (297, 297), (300, 304), (321, 321), (323, 353), (380, 382), (400, 400), (501, 511), (523, 523),
    (532, 532), (3017, 3019),
) for number in range(first, last + 1))
_TOO_MANY = 601
_BUSY = frozenset({522})


class WithingsError(ConnectorError):
    """``number``: the status number in Withings' answer (None: it didn't come that far)."""

    def __init__(self, code: ErrorCode, *, stage: str, status: int | None = None, number: int | None = None,
                 cause: BaseException | None = None, retry_after: int | None = None) -> None:
        self.number = number if type(number) is int and 0 <= number <= 99_999 else None
        super().__init__(code, stage=stage, status=status, cause=cause)
        self.retry_after = retry_after if type(retry_after) is int else None

    def _text(self) -> str:
        return super()._text() + (f"; withings status {self.number}" if self.number is not None else "")

    def report(self) -> dict[str, object]:
        return {**super().report(), "withings_status": self.number}


@dataclass(frozen=True)
class Tokens:
    access: str = field(repr=False)
    refresh: str = field(repr=False)
    expires_at: float  # seconds since 1970
    user_id: str = field(repr=False)  # Withings' number of the person


@dataclass(frozen=True)
class Weighing:
    number: int = field(repr=False)  # Withings' id of it
    at: datetime = field(repr=False)
    kilograms: Decimal = field(repr=False)


@dataclass(frozen=True)
class Page:
    """One answer of the list. ``not_his``: the listed ones Withings says are not his (any more), by id.
    ``unread``: listed, but what they say can't be read: one we have is left as it is. ``unnamed``: how many
    entries had no id we can read; the list may be complete, but not for telling what is missing from it.

    ``empty``: how many are listed without a weight: what may be left of a weighing he deleted. (Withings:
    when a measure is deleted "the corresponding measure group is updated". It doesn't say whether the group
    stays.) Their ids are not kept, so one we have goes as if it weren't listed."""

    weighings: tuple[Weighing, ...]
    not_his: tuple[int, ...] = field(repr=False)
    unread: tuple[int, ...] = field(repr=False)
    empty: int
    unnamed: int
    doubtful: int  # may be another user's
    others: int  # of an origin that isn't surely his, or not a real weighing by its category
    odd: int  # no weight a person has, or unreadable (the unnamed ones too)
    next_offset: int | None  # there is more: ask again with this


@dataclass(frozen=True)
class Night:
    """One time in bed as Withings lists it (a nap too: what is a night is decided elsewhere)."""

    number: int = field(repr=False)  # Withings' id of it
    start: datetime = field(repr=False)  # UTC
    end: datetime = field(repr=False)
    zone: str | None = field(repr=False)  # the zone's name Withings gives with it; None: none we can read
    changed: int = field(repr=False)  # when Withings last changed it, in seconds since 1970; 0: not said
    measured: Measured = field(repr=False)


@dataclass(frozen=True)
class NightPage:
    """One answer of the list of nights; the words are ``Page``'s. ``others``: from a watch or an unknown
    device, by id. ``unread``: the odd ones, and those not finished yet: one we have is left as it is.
    ``empty``: nobody slept, or the numbers are gone: as if it weren't listed."""

    nights: tuple[Night, ...]
    others: tuple[int, ...] = field(repr=False)
    unread: tuple[int, ...] = field(repr=False)
    empty: int
    unnamed: int
    unfinished: int
    odd: int
    next_offset: int | None


def authorize_url(client_id: str, return_address: str, state: str) -> str:
    return SIGN_IN_URL + "?" + urlencode({
        "response_type": "code", "client_id": client_id, "scope": SCOPE, "redirect_uri": return_address,
        "state": state})


def is_our_question(error: WithingsError) -> bool:
    """Withings doesn't take what the list was asked for ("invalid params")."""
    return error.code is ErrorCode.HTTP_ERROR and error.number in _WRONG_INPUT


def _refused(number: int, stage: str) -> WithingsError:
    """The error for a status number other than 0. In the calls about the login, "invalid params" is about the
    login: a signature made with a wrong secret, a code or refresh token that is over. Asking for a list, it
    would be our mistake. Every number not named here ("An error occurred", mostly) is ``http_error``."""
    if number in _LOGIN or (number in _WRONG_INPUT and stage not in (WEIGHTS, NIGHTS)):
        code = ErrorCode.KEY_REJECTED if stage == "nonce" else ErrorCode.TOKEN_REJECTED
    elif number in _NOT_ALLOWED:
        code = ErrorCode.FORBIDDEN
    elif number == _TOO_MANY:
        code = ErrorCode.RATE_LIMITED
    elif number in _BUSY:
        code = ErrorCode.UNAVAILABLE
    else:
        code = ErrorCode.HTTP_ERROR
    return WithingsError(code, stage=stage, status=200, number=number)


def _whole(value: object, low: int, high: int) -> int | None:
    return value if type(value) is int and low <= value <= high else None


def _number(digits: str) -> int | None:
    return int(digits) if len(digits) <= 20 else None


def _word(value: object, longest: int = 4096) -> str | None:
    """A token as we can store it and send it back in a header."""
    if not isinstance(value, str) or not 1 <= len(value) <= longest:
        return None
    return value if all("!" <= letter <= "~" for letter in value) else None


class WithingsClient:
    """``save`` stores a renewed login. It is called before that login is first used, and it must raise when
    it couldn't store it."""

    def __init__(self, client_id: str, client_secret: str, *, transport: FormTransport = post_form,
                 clock: Callable[[], float] = time.time, timeout: float = TIMEOUT_S) -> None:
        identity, secret = _word(client_id.strip()), _word(client_secret.strip())
        if identity is None or secret is None:
            raise WithingsError(ErrorCode.NO_KEY, stage="nonce")
        self._id = identity
        self._secret = secret
        self._transport = transport
        self._clock = clock
        self._timeout = timeout

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"

    # --- the login

    def exchange(self, code: str, return_address: str) -> Tokens:
        """The login for a code Withings just gave."""
        if _word(code, 1024) is None:
            raise WithingsError(ErrorCode.TOKEN_REJECTED, stage="token")
        return self._token({"grant_type": "authorization_code", "code": code, "redirect_uri": return_address},
                           None, whole=SIGN_IN_WHOLE_S)

    def refresh(self, tokens: Tokens) -> Tokens:
        return self._token({"grant_type": "refresh_token", "refresh_token": tokens.refresh}, tokens.user_id,
                           whole=WHOLE_S)

    def _token(self, form: dict[str, str], user_id: str | None, *, whole: float) -> Tokens:
        # What raises below, after Withings gave a new login (an odd answer, a permission he took back), loses
        # that one only. The old refresh token still works for eight hours: four more tries fall into them.
        nonce = self._nonce(whole)
        asked_at = self._clock()
        body = self._ask(TOKEN_PATH, {**self._signed("requesttoken", nonce=nonce), **form}, stage="token",
                         max_bytes=MAX_TOKEN_BYTES, whole=whole)
        access, refresh = _word(body.get("access_token")), _word(body.get("refresh_token"))
        lives = _whole(body.get("expires_in"), 1, 366 * 24 * 3600)
        scope = body.get("scope")
        given = body.get("userid")
        person = str(given) if type(given) is int else _word(given, 64)
        person = person if person is not None else user_id
        if access is None or refresh is None or lives is None or person is None:
            raise WithingsError(ErrorCode.BAD_TOKEN, stage="token")
        if isinstance(scope, str) and scope and NEEDED not in scope.replace(" ", ",").split(","):
            raise WithingsError(ErrorCode.FORBIDDEN, stage="token")  # he unticked it
        return Tokens(access, refresh, asked_at + lives, person)

    def revoke(self, user_id: str) -> None:
        """Take back what he allowed. It ends **every** login this client id has for him: also one he makes a
        moment later in another tab, or one of another copy of this app."""
        signed = self._signed("revoke", nonce=self._nonce(REVOKE_WHOLE_S))
        self._ask(TOKEN_PATH, {**signed, "userid": user_id}, stage="revoke", max_bytes=MAX_TOKEN_BYTES,
                  whole=REVOKE_WHOLE_S, empty=True)

    def demo(self) -> str:
        """An access token for Withings' own demo account, for ``withings_check``. (The answer names no
        person, and nothing of it is stored.)"""
        signed = self._signed("getdemoaccess", nonce=self._nonce(WHOLE_S))
        body = self._ask(TOKEN_PATH, {**signed, "scope_oauth2": SCOPE}, stage="token",
                         max_bytes=MAX_TOKEN_BYTES, whole=WHOLE_S)
        access = _word(body.get("access_token"))
        if access is None:
            raise WithingsError(ErrorCode.BAD_TOKEN, stage="token")
        return access

    def _nonce(self, whole: float) -> str:
        """Withings' number for one signed call."""
        body = self._ask(NONCE_PATH, self._signed("getnonce", timestamp=str(int(self._clock()))),
                         stage="nonce", max_bytes=MAX_TOKEN_BYTES, whole=whole)
        nonce = _word(body.get("nonce"), 512)
        if nonce is None:
            raise WithingsError(ErrorCode.BAD_TOKEN, stage="nonce")
        return nonce

    def _signed(self, action: str, **once: str) -> dict[str, str]:
        """The values Withings has us sign, in its order: the action, our id, then the time or the number."""
        values = {"action": action, "client_id": self._id, **once}
        signature = hmac.new(self._secret.encode("ascii"), ",".join(values.values()).encode("ascii"),
                             hashlib.sha256).hexdigest()
        return {**values, "signature": signature}

    # --- the list

    def weights(self, access: str, *, changed_since: datetime | None = None,
                days: tuple[datetime, datetime] | None = None, offset: int | None = None) -> Page:
        """One answer of the list: what was added or changed since a moment, or everything of a time. (Without
        either, Withings decides how far back it goes: only ``withings_check`` asks that.) A deleted weighing
        is not in it, or is there without its weight."""
        form = {"action": "getmeas", "meastypes": str(WEIGHT_TYPE), "category": str(REAL_MEASURES)}
        if changed_since is not None:
            form["lastupdate"] = str(int(changed_since.timestamp()))
        if days is not None:
            form["startdate"], form["enddate"] = (str(int(moment.timestamp())) for moment in days)
        if offset is not None:
            form["offset"] = str(offset)
        body = self._ask(MEASURE_PATH, form, stage=WEIGHTS, max_bytes=MAX_LIST_BYTES, whole=WHOLE_S,
                         headers={"Authorization": f"Bearer {access}"})
        return self._page(body, offset or 0)

    def _page(self, body: dict[str, Any], offset: int) -> Page:
        groups = _entries(body, "measuregrps", WEIGHTS)
        latest = datetime.fromtimestamp(self._clock(), UTC) + timedelta(days=1)
        weighings: list[Weighing] = []
        not_his: list[int] = []
        unread: list[int] = []
        doubtful = others = unnamed = empty = 0
        for group in groups:  # an odd entry fails alone: it is counted, and the others are read
            number = _whole(group.get("grpid"), 1, 2**63 - 1) if isinstance(group, dict) else None
            if number is None:
                unnamed += 1
                continue
            origin, category = _whole(group.get("attrib"), 0, 10**6), _whole(group.get("category"), 0, 2**33)
            if origin is None or category is None:
                unread.append(number)
                continue
            if category != REAL_MEASURES or origin not in HIS:
                mine = category == REAL_MEASURES and origin == DOUBTFUL
                doubtful += mine
                others += not mine
                not_his.append(number)
                continue
            measured, readable = _weight_in(group.get("measures"))
            if measured is None and readable:
                empty += 1
                continue
            at = _moment(group.get("date"), latest)
            kilograms = None if measured is None else _kilograms(measured)
            if at is None or kilograms is None:
                unread.append(number)
                continue
            weighings.append(Weighing(number, at, kilograms))
        return Page(tuple(weighings), tuple(not_his), tuple(unread), empty, unnamed, doubtful, others,
                    len(unread) + unnamed, _following(body, offset, WEIGHTS))

    def nights(self, access: str, *, changed_since: datetime | None = None,
               days: tuple[date, date] | None = None, offset: int | None = None) -> NightPage:
        """One answer of the list of nights: what was added or changed since a moment, or everything from one
        day to another (one of the two; Withings takes no other question)."""
        if (changed_since is None) == (days is None):
            raise ValueError("a moment, or two days")
        form = {"action": "getsummary", "data_fields": ",".join(name for name, *_ in NIGHT_FIELDS.values())}
        if changed_since is not None:
            form["lastupdate"] = str(int(changed_since.timestamp()))
        if days is not None:
            form["startdateymd"], form["enddateymd"] = (day.isoformat() for day in days)
        if offset is not None:
            form["offset"] = str(offset)
        body = self._ask(SLEEP_PATH, form, stage=NIGHTS, max_bytes=MAX_LIST_BYTES, whole=WHOLE_S,
                         headers={"Authorization": f"Bearer {access}"})
        return self._night_page(body, offset or 0)

    def _night_page(self, body: dict[str, Any], offset: int) -> NightPage:
        now = datetime.fromtimestamp(self._clock(), UTC)
        nights: list[Night] = []
        others: list[int] = []
        unread: list[int] = []
        unnamed = empty = unfinished = 0
        for entry in _entries(body, "series", NIGHTS):  # as with the weighings: an odd one fails alone
            number = _whole(entry.get("id"), 1, 2**63 - 1) if isinstance(entry, dict) else None
            if number is None:
                unnamed += 1
                continue
            model, mat = entry.get("model"), entry.get("model_id")
            if type(model) is not int or type(mat) not in (int, type(None)):
                unread.append(number)
                continue
            if model != MONITOR or not (mat is None or mat in MATS):
                others.append(number)
                continue
            start, end = (_moment(entry.get(name), now + timedelta(days=1))
                          for name in ("startdate", "enddate"))
            data = entry.get("data")
            data = {} if data == [] else data  # how PHP may write one with nothing in it
            if start is None or end is None or not isinstance(data, dict):
                unread.append(number)
                continue
            if entry.get("completed") is False and now - end < UNFINISHED_FOR:
                unfinished += 1
                unread.append(number)
                continue
            measured, readable = _measured(data)
            if measured is None and readable:
                empty += 1
                continue
            if measured is None or not timedelta(0) < end - start <= LONGEST_NIGHT:
                unread.append(number)
                continue
            nights.append(Night(number, start, end, _zone_name(entry.get("timezone")),
                                _whole(entry.get("modified"), 0, 2**33) or 0, measured))
        return NightPage(tuple(nights), tuple(others), tuple(unread), empty, unnamed, unfinished,
                         len(unread) - unfinished + unnamed, _following(body, offset, NIGHTS))

    # --- one call

    def _ask(self, path: str, form: Mapping[str, str], *, stage: str, max_bytes: int, whole: float,
             headers: Mapping[str, str] | None = None, empty: bool = False) -> dict[str, Any]:
        """The answer's ``body`` (``empty``: it needs none). Everything else raises a ``WithingsError``."""
        try:
            reply = self._transport(BASE_URL + path, form, headers or {}, stage=stage, max_bytes=max_bytes,
                                    timeout=self._timeout, whole=whole)
        except ConnectorError as error:
            raise WithingsError(error.code, stage=stage, status=error.status) from None
        except Exception as exc:  # noqa: BLE001 (nothing else may leave: a raw error can quote the form)
            raise WithingsError(ErrorCode.NETWORK, stage=stage, cause=exc) from None
        if reply.status != 200:
            raise _http_refused(reply, stage)
        try:
            # A broken character or an endless number spoils its own entry, not the whole answer.
            answer = json.loads(reply.body.decode("utf-8", "replace"), parse_int=_number)
        except (ValueError, RecursionError):
            raise WithingsError(ErrorCode.BAD_RESPONSE, stage=stage) from None
        number = answer.get("status") if isinstance(answer, dict) else None
        if type(number) is not int:
            raise WithingsError(ErrorCode.BAD_RESPONSE, stage=stage)
        if number != 0:
            raise _refused(number, stage)
        body = answer.get("body")
        if empty:
            return {}
        if not isinstance(body, dict):
            raise WithingsError(ErrorCode.BAD_RESPONSE, stage=stage)
        return body


def _http_refused(reply: FormReply, stage: str) -> WithingsError:
    """A refusal in HTTP's own words. Before there is a login, a 401 is about the id and secret."""
    code = status_error(reply.status, stage=stage).code
    if stage == "nonce" and code is ErrorCode.TOKEN_REJECTED:
        code = ErrorCode.KEY_REJECTED
    if stage == "token" and code is ErrorCode.KEY_REJECTED:
        code = ErrorCode.TOKEN_REJECTED
    return WithingsError(code, stage=stage, status=reply.status, retry_after=reply.retry_after)


def _entries(body: dict[str, Any], name: str, stage: str) -> list[Any]:
    entries = body.get(name)
    if not isinstance(entries, list) or len(entries) > MAX_GROUPS:
        raise WithingsError(ErrorCode.BAD_RESPONSE, stage=stage)
    return entries


def _following(body: dict[str, Any], offset: int, stage: str) -> int | None:
    """The offset of the next answer; None: this was the last."""
    if body.get("more") in (None, False, 0):
        return None
    following = _whole(body.get("offset"), offset + 1, 2**31 - 1)
    if following is None:  # "more", without a way to ask for it: never the same page for ever
        raise WithingsError(ErrorCode.BAD_RESPONSE, stage=stage)
    return following


def _measured(data: dict[str, Any]) -> tuple[Measured | None, bool]:
    """The night's numbers. None: there is no time asleep, and whether that is certain (nothing there, or 0)
    rather than unreadable. A number out of its range is as if it weren't there."""
    found: dict[str, Any] = {}
    for ours, (theirs, low, high, zero_counts) in NIGHT_FIELDS.items():
        value: Any = data.get(theirs)
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high \
                or (value == 0 and not zero_counts):
            continue
        found[ours] = round(value) if ours.endswith(("_s", "_ups", "_up")) else round(float(value), 1)
    asleep = data.get(NIGHT_FIELDS["asleep_s"][0])
    if "asleep_s" not in found:
        return None, asleep is None
    return (Measured(**found), True) if found["asleep_s"] > 0 else (None, True)


def _zone_name(value: object) -> str | None:
    """The name alone, if it could be one ("Europe/Budapest"). Whether there is such a zone: the reader's."""
    if not isinstance(value, str) or not 1 <= len(value) <= 40 or not value.isascii():
        return None
    return value if all(letter.isalnum() or letter in "/_+-" for letter in value) else None


def _weight_in(measures: object) -> tuple[dict[str, Any] | None, bool]:
    """The group's weight, and whether all of the group could be read: then "none" is certain."""
    entries = measures if isinstance(measures, list) else [None]
    kinds = [one.get("type") if isinstance(one, dict) and type(one.get("type")) is int else None
             for one in entries]
    found = entries[kinds.index(WEIGHT_TYPE)] if WEIGHT_TYPE in kinds else None
    return found, None not in kinds


def _moment(value: object, latest: datetime) -> datetime | None:
    seconds = _whole(value, 1, 2**33)
    if seconds is None:
        return None
    moment = datetime.fromtimestamp(seconds, UTC)
    return moment if moment <= latest else None


def _kilograms(measure: dict[str, Any]) -> Decimal | None:
    """``value`` times ten to the power of ``unit``, to the gram."""
    value, unit = _whole(measure.get("value"), 1, 10**12), _whole(measure.get("unit"), -9, 3)
    if value is None or unit is None:
        return None
    found = Decimal(value).scaleb(unit)
    if not MIN_KG <= found <= MAX_KG:
        return None
    return found.quantize(GRAM)
