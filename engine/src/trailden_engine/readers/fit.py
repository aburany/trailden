"""FIT reader, on Garmin's official FIT SDK.

Traps found while building it (Garmin SDK 21.221):
- ``Decoder.is_fit()`` and ``check_integrity()`` read the stream to its end. A ``read()`` on the same
  decoder afterwards returns no messages and no errors, silently. So each step gets a fresh decoder.
- ``check_integrity()`` rejects a header CRC of 0, which the FIT protocol allows ("not computed") and
  which real devices write. So the integrity check is ours (``integrity_ok``).
- Records with compressed timestamp headers (older devices) are "not currently supported".
- Positions are semicircles (whole numbers): degrees = semicircles * 180 / 2**31.
- ``activity.timestamp`` (type ``date_time``) comes back as an aware UTC datetime, but
  ``activity.local_timestamp`` (type ``local_date_time``) as a raw integer: seconds since 1989-12-31 00:00 on
  the watch's local clock. The decoder converts ``date_time`` fields only. So the offset the watch recorded is
  ``local_timestamp - timestamp`` in FIT seconds (``utc_offset_min``).
- The encoder's mirror trap: a datetime written into a ``local_date_time`` field goes through
  ``.timestamp()``, so an aware one comes out as UTC (offset 0) and a naive one in the computer's own zone.
  Write the integer.
- A pool swim (``lap_swimming``) keeps its distance in ``length`` messages, one per length swum (``active``)
  and per rest at the wall (``idle``), and the pool's length in the session (``pool_length``, in metres
  whatever ``pool_length_unit`` says: the profile's scale 100, units m). The ``record`` messages of most such
  files carry no distance. A length's ``timestamp`` is when the watch wrote the message, seconds after the
  length ended; its ``start_time`` and ``total_elapsed_time`` say when it was swum (``pool.py``).
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from garmin_fit_sdk import CrcCalculator, Decoder, Stream

from trailden_engine.days import offset_min_from_seconds
from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.model import POOL_UNITS, SWIM_STROKES, DeviceTotals, PauseSource, PoolLength
from trailden_engine.readers.common import ReaderOutput, SampleBuffer, TimerEventKind, epoch, number
from trailden_engine.sports import family

SEMICIRCLE_TO_DEG = 180.0 / 2**31
# FIT times count seconds from 1989-12-31 00:00 (UTC for date_time, the local clock for local_date_time).
FIT_EPOCH_S = 631_065_600

# A ``length`` message's ``length_type`` (the profile's words).
LENGTH_ACTIVE, LENGTH_IDLE = "active", "idle"

_START_EVENTS = {"start"}
_STOP_EVENTS = {"stop", "stop_all", "stop_disable", "stop_disable_all"}


def _decoder(data: bytes) -> Decoder:
    return Decoder(Stream.from_byte_array(bytearray(data)))


def _crc(data: bytes, start: int, end: int) -> int:
    return int(CrcCalculator.calculate_crc(data, start, end))


def integrity_ok(data: bytes) -> bool:
    """Header and file CRCs of every FIT file in ``data`` (devices may chain several in one file).

    A header CRC of 0 means "not computed" and is accepted; any other value must match. The file CRC
    must always match, and the file must hold exactly whole FIT files.
    """
    offset, files = 0, 0
    while offset < len(data):
        header_size = data[offset]
        if header_size not in (12, 14) or len(data) - offset < header_size \
                or data[offset + 8:offset + 12] != b".FIT":
            return False
        data_size = int.from_bytes(data[offset + 4:offset + 8], "little")
        if header_size == 14:
            header_crc = int.from_bytes(data[offset + 12:offset + 14], "little")
            if header_crc not in (0, _crc(data, offset, offset + 12)):
                return False
        end = offset + header_size + data_size
        if end + 2 > len(data) or int.from_bytes(data[end:end + 2], "little") != _crc(data, offset, end):
            return False
        offset, files = end + 2, files + 1
    return files > 0


class _TooManyMessages(Exception):
    """Raised from the decoder's message listener to stop a decode that passed ``max_messages``."""


class _MessageCounter:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.count = 0

    def __call__(self, _number: int, _message: object) -> None:
        self.count += 1
        if self.count > self.limit:
            raise _TooManyMessages


def decode_fit(data: bytes, max_messages: int | None = None, *,
               expand_sub_fields: bool = True) -> dict[str, list[dict[str, Any]]]:
    """Decode a FIT file into Garmin's message dictionary, after the header and CRC checks.

    ``max_messages`` (off by default) stops the decode as soon as a file holds more messages than that and
    raises ``FIT_TOO_MANY_MESSAGES``: the decoder keeps every message as a Python dict, so a huge file would
    otherwise fill the memory. The inventory uses it; an ordinary read of one workout does not.

    ``expand_sub_fields`` (on by default, as in Garmin's SDK) adds a field's second name when another field
    holds a certain value (``garmin_product`` by the manufacturer, ``total_strides`` by the sport). The
    inventory and ``structure`` turn it off: such a name tells a value."""
    counter = _MessageCounter(max_messages) if max_messages is not None else None
    try:
        if not _decoder(data).is_fit():
            raise EngineError(ErrorCode.FIT_HEADER_INVALID, Stage.FIT)
        if not integrity_ok(data):
            raise EngineError(ErrorCode.FIT_INTEGRITY_FAILED, Stage.FIT)
        messages, errors = _decoder(data).read(enable_crc_check=False, mesg_listener=counter,  # CRC: above
                                               expand_sub_fields=expand_sub_fields)
    except EngineError:
        raise
    except Exception as exc:
        # Every library failure becomes our own code; its message could quote a value from the file.
        raise EngineError(ErrorCode.FIT_DECODE_FAILED, Stage.FIT, cause=exc) from exc
    if errors and isinstance(errors[0], _TooManyMessages):
        raise EngineError(ErrorCode.FIT_TOO_MANY_MESSAGES, Stage.FIT, {"limit_messages": max_messages or 0})
    if errors:
        # The SDK's text is only used to pick a code here; it never leaves this function.
        unsupported = any("compressed timestamp" in str(error).lower() for error in errors)
        raise EngineError(
            ErrorCode.FIT_UNSUPPORTED_FEATURE if unsupported else ErrorCode.FIT_DECODE_FAILED, Stage.FIT,
            {"compressed_timestamps": 1} if unsupported else {"decoder_errors": len(errors)},
            cause=errors[0])
    # Garmin types this as a TypedDict of known message lists; we read it as plain lists of dicts.
    return cast(dict[str, list[dict[str, Any]]], dict(messages))


def fit_file_type(messages: Mapping[str, list[dict[str, Any]]]) -> str | None:
    file_ids = messages.get("file_id_mesgs") or []
    kind = file_ids[0].get("type") if file_ids else None
    return str(kind) if kind is not None else None


def read_fit(data: bytes) -> ReaderOutput:
    return read_fit_messages(decode_fit(data))


def read_fit_messages(messages: dict[str, list[dict[str, Any]]]) -> ReaderOutput:
    """Like ``read_fit``, from messages that were decoded already (the inventory decodes each file once)."""
    fit_type = fit_file_type(messages)
    if fit_type != "activity":
        raise EngineError(ErrorCode.NOT_AN_ACTIVITY, Stage.FIT)

    samples = SampleBuffer()
    for record in messages.get("record_mesgs") or []:
        moment = record.get("timestamp")
        if not isinstance(moment, datetime):
            samples.dropped["no_timestamp"] += 1
            continue
        lat, lon = number(record.get("position_lat")), number(record.get("position_long"))
        samples.add(epoch(moment), {
            "lat": lat * SEMICIRCLE_TO_DEG if lat is not None and lon is not None else None,
            "lon": lon * SEMICIRCLE_TO_DEG if lat is not None and lon is not None else None,
            "altitude": _first_number(record, "enhanced_altitude", "altitude"),
            "distance": number(record.get("distance")),
            "speed": _first_number(record, "enhanced_speed", "speed"),
            "heart_rate": number(record.get("heart_rate")),
            "cadence": number(record.get("cadence")),
            "power": number(record.get("power")),
            "temperature": number(record.get("temperature")),
        })

    events: list[tuple[float, TimerEventKind]] = []
    for event in messages.get("event_mesgs") or []:
        moment = event.get("timestamp")
        if event.get("event") != "timer" or not isinstance(moment, datetime):
            continue
        kind = event.get("event_type")
        if kind in _START_EVENTS:
            events.append((epoch(moment), "start"))
        elif kind in _STOP_EVENTS:
            events.append((epoch(moment), "stop"))

    sessions = messages.get("session_mesgs") or []
    sport, sub_sport = _sport(sessions, messages.get("sport_mesgs") or [])
    file_id = (messages.get("file_id_mesgs") or [{}])[0]
    created = file_id.get("time_created")
    serial = file_id.get("serial_number")
    return ReaderOutput(
        samples=samples,
        pause_source=PauseSource.TIMER_EVENTS if events else PauseSource.NONE,
        timer_events=events,
        sport=sport,
        sub_sport=sub_sport,
        device_totals=_device_totals(sessions),
        fit_type=fit_type,
        manufacturer=_text(file_id.get("manufacturer")),
        product=_text(file_id.get("garmin_product") or file_id.get("product_name") or file_id.get("product")),
        serial_number=serial if isinstance(serial, int) and not isinstance(serial, bool) else None,
        time_created=created if isinstance(created, datetime) else None,
        utc_offset_min=utc_offset_min(messages.get("activity_mesgs") or []),
        lengths=pool_lengths(messages.get("length_mesgs") or []),
        pool_length_m=pool_length_m(sessions),
        pool_unit=_pool_unit(sessions),
        session_count=len(sessions),
        watch_resting_hr=watch_resting_hr(messages.get("user_profile_mesgs") or []),
        hr_sensor=hr_sensor(messages.get("device_info_mesgs") or []),
        power_meter=power_meter(messages.get("device_info_mesgs") or []),
    )


def pool_lengths(lengths: Iterable[Mapping[str, Any]]) -> tuple[PoolLength, ...]:
    """The ``length`` messages of a pool swim, in file order: each one's type, its own times and, for a length
    swum, the stroke the watch names; what the message lacks is None. A message that is neither active nor
    idle is left out. Never raises on odd values."""
    found: list[PoolLength] = []
    for length in lengths:
        kind = length.get("length_type")
        if kind not in (LENGTH_ACTIVE, LENGTH_IDLE):
            continue
        start, stroke = length.get("start_time"), length.get("swim_stroke")
        found.append(PoolLength(
            active=kind == LENGTH_ACTIVE,
            start=epoch(start) if isinstance(start, datetime) else None,
            elapsed_s=_duration(length.get("total_elapsed_time")),
            timer_s=_duration(length.get("total_timer_time")),
            stroke=stroke if kind == LENGTH_ACTIVE and stroke in SWIM_STROKES else None))
    return tuple(found)


# A pool length is taken only in this range, both ends in (FIT can hold 0.01 to 655.35 m): a hotel pool to a
# long open-air one. A session with another value names none, and the file reads as one without a pool.
POOL_LENGTH_MIN_M, POOL_LENGTH_MAX_M = 10.0, 150.0


def _pool_session(sessions: Iterable[Mapping[str, Any]]) -> tuple[float, Mapping[str, Any]] | None:
    """The first session that names a pool length in the range, with that length."""
    for session in sessions:
        value = number(session.get("pool_length"))
        if value is not None and POOL_LENGTH_MIN_M <= value <= POOL_LENGTH_MAX_M:
            return value, session
    return None


def pool_length_m(sessions: Iterable[Mapping[str, Any]]) -> float | None:
    """The pool length the first session that names one (``POOL_LENGTH_MIN_M`` to ``POOL_LENGTH_MAX_M``)
    gives, in metres. None: none names one."""
    found = _pool_session(sessions)
    return None if found is None else found[0]


def _pool_unit(sessions: Iterable[Mapping[str, Any]]) -> str | None:
    """The unit next to that pool length (how the watch shows it): a ``POOL_UNITS`` word, else None."""
    found = _pool_session(sessions)
    if found is None:
        return None
    unit = found[1].get("pool_length_unit")
    return unit if isinstance(unit, str) and unit in POOL_UNITS else None


def _duration(value: object) -> float | None:
    """A duration of 0 or more seconds, else None."""
    seconds = number(value)
    return seconds if seconds is not None and seconds >= 0 else None


def utc_offset_min(activities: Iterable[Mapping[str, Any]]) -> int | None:
    """The offset from UTC the device recorded, in minutes, from the ``activity`` messages; None when there is
    none or it can't be trusted.

    Each activity message that has both ``timestamp`` and ``local_timestamp`` gives an offset in whole
    seconds. They must all agree (chained files have several messages); if two disagree, nothing is trusted.
    The offset must then be plausible (``days.offset_min_from_seconds``), or it counts as missing."""
    found: set[int] = set()
    for message in activities:
        seconds = _offset_seconds(message.get("timestamp"), message.get("local_timestamp"))
        if seconds is not None:
            found.add(seconds)
    if len(found) != 1:
        return None
    return offset_min_from_seconds(found.pop())


def _offset_seconds(utc: object, local: object) -> int | None:
    if not isinstance(utc, datetime):
        return None
    if isinstance(local, datetime):
        # Not what SDK 21.221 does (it hands back an integer); a later SDK might convert the field the way it
        # converts date_time ones, as if the local clock were UTC.
        difference = epoch(local) - epoch(utc)
        return int(difference) if difference.is_integer() else None
    if isinstance(local, bool) or not isinstance(local, int):
        return None
    utc_fit = epoch(utc) - FIT_EPOCH_S
    return local - int(utc_fit) if utc_fit.is_integer() else None


# The watch's own resting heart rate (``user_profile.resting_heart_rate``, a whole number up to 254) is taken
# only in this range, both ends in: under the lowest ever recorded is no heart at rest (0 is what a watch may
# write for "not known"), and over it nobody goes training.
RESTING_HR_MIN, RESTING_HR_MAX = 25, 120


def watch_resting_hr(profiles: Iterable[Mapping[str, Any]]) -> int | None:
    """The resting heart rate the watch wrote into the file (its ``user_profile`` messages), in whole beats
    per minute; None: none in the range above. It is the watch's number of that day, or one typed into the
    watch: nothing this workout measured (``load.resting`` says what may be made of it). Several messages
    (chained files) must agree, or nothing is trusted."""
    found = {int(value) for profile in profiles
             if (value := number(profile.get("resting_heart_rate"))) is not None
             and value.is_integer() and RESTING_HR_MIN <= value <= RESTING_HR_MAX}
    return found.pop() if len(found) == 1 else None


HR_STRAP, HR_WRIST = "strap", "wrist"


def hr_sensor(devices: Iterable[Mapping[str, Any]]) -> str | None:
    """What measured the heart rate, from the ``device_info`` messages: ``strap`` when a heart-rate sensor was
    connected by radio (ANT+ or Bluetooth), else ``wrist`` when the watch lists its own optical one, else None
    (the file doesn't say). Only these two words leave: no name and no number of the device. A strap that was
    connected and not worn reads as a strap."""
    kinds: set[str] = set()
    for device in devices:
        radio = {_text(device.get("antplus_device_type")), _text(device.get("ble_device_type"))}
        if radio & {"heart_rate"}:
            kinds.add(HR_STRAP)
        elif _text(device.get("local_device_type")) == "whr":
            kinds.add(HR_WRIST)
    return HR_STRAP if HR_STRAP in kinds else HR_WRIST if HR_WRIST in kinds else None


_POWER_DEVICES = {"bike_power", "fitness_equipment", "bike_trainer"}


def power_meter(devices: Iterable[Mapping[str, Any]]) -> str | None:
    """Which power meter or trainer was connected by radio, from the ``device_info`` messages: an opaque word
    of 16 letters, the same for the same device in every file. None: none was, or the file doesn't name it.
    Several (pedals and a trainer) make one word together, as nothing says which of them the watts are from.
    The word is a hash: no name and no number can be read back."""
    known: dict[str, dict[str, str]] = {}  # by the device's place in the file: a later message may say less
    for device in devices:
        radio = {_text(device.get("antplus_device_type")), _text(device.get("ble_device_type"))}
        if not radio & _POWER_DEVICES:
            continue
        told = known.setdefault(str(device.get("device_index")), {})
        for name in ("manufacturer", "product", "serial_number", "ant_device_number"):
            value = _text(device.get(name))
            if value is not None:
                told.setdefault(name, value)
    words = {"|".join(told.get(name, "") for name in ("manufacturer", "product", "serial_number",
                                                      "ant_device_number"))
             for told in known.values() if {"serial_number", "ant_device_number"} & set(told)}
    if not words:
        return None
    return hashlib.sha256("\n".join(sorted(words)).encode()).hexdigest()[:16]


def _first_number(message: Mapping[str, Any], *names: str) -> float | None:
    for name in names:
        value = number(message.get(name))
        if value is not None:
            return value
    return None


def _text(value: object) -> str | None:
    return None if value is None else str(value)


def _sport(sessions: list[dict[str, Any]], sports: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    source = sessions or sports
    pairs = {(_text(m.get("sport")), _text(m.get("sub_sport"))) for m in source}
    if not pairs:
        return None, None
    if len({sport for sport, _ in pairs}) > 1:
        return "multisport", None
    if len(pairs) == 1:
        return next(iter(pairs))
    return next(iter(pairs))[0], None


def _device_totals(sessions: list[dict[str, Any]]) -> DeviceTotals:
    if not sessions:
        return DeviceTotals()

    def total(name: str) -> float | None:
        values = [v for v in (number(s.get(name)) for s in sessions) if v is not None]
        return sum(values) if values else None

    def maximum(name: str) -> float | None:
        values = [v for v in (number(s.get(name)) for s in sessions) if v is not None]
        return max(values) if values else None

    return DeviceTotals(
        elapsed_s=total("total_elapsed_time"),
        timer_s=total("total_timer_time"),
        distance_m=total("total_distance"),
        ascent_m=total("total_ascent"),
        descent_m=total("total_descent"),
        avg_heart_rate=_timer_weighted(sessions, "avg_heart_rate"),
        max_heart_rate=maximum("max_heart_rate"),
        avg_power=_timer_weighted(sessions, "avg_power"),
        calories=total("total_calories"),
    )


def _timer_weighted(sessions: Iterable[dict[str, Any]], name: str) -> float | None:
    weighted, weight = 0.0, 0.0
    for session in sessions:
        value, timer = number(session.get(name)), number(session.get("total_timer_time"))
        if value is None:
            continue
        w = timer if timer and timer > 0 else 1.0
        weighted += value * w
        weight += w
    return weighted / weight if weight else None


@dataclass(frozen=True)
class SessionFacts:
    """What a FIT activity's own summary messages say of it, without reading a sample: for an importer that
    compares a source's list with the file (the Garmin importer), also for a file the engine refuses
    (``no_samples``: a session message and no records). The totals are the sessions' sums, as
    ``DeviceTotals``; the sport is the sessions' (as the reader decides it), the family the engine's word for
    it; the offset is the one the reader takes (``utc_offset_min``)."""

    start_time: datetime | None  # the earliest session start
    elapsed_s: float | None
    timer_s: float | None
    distance_m: float | None
    ascent_m: float | None
    family: str
    sub_sport: str | None
    utc_offset_min: int | None
    sessions: int
    records: int
    fit_type: str | None
    serial_number: int | None
    time_created: datetime | None


def session_facts(messages: Mapping[str, list[dict[str, Any]]]) -> SessionFacts:
    """``SessionFacts`` from decoded messages (``decode_fit``). Never raises on odd values: what isn't of the
    expected type is no value."""
    sessions = list(messages.get("session_mesgs") or [])
    starts = [moment for moment in (s.get("start_time") for s in sessions) if isinstance(moment, datetime)]
    totals = _device_totals(sessions)
    sport, sub_sport = _sport(sessions, list(messages.get("sport_mesgs") or []))
    file_id = (messages.get("file_id_mesgs") or [{}])[0]
    serial = file_id.get("serial_number")
    created = file_id.get("time_created")
    return SessionFacts(
        start_time=min(starts, key=epoch) if starts else None,
        elapsed_s=totals.elapsed_s, timer_s=totals.timer_s, distance_m=totals.distance_m,
        ascent_m=totals.ascent_m, family=family(sport, sub_sport), sub_sport=sub_sport,
        utc_offset_min=utc_offset_min(messages.get("activity_mesgs") or []),
        sessions=len(sessions), records=len(messages.get("record_mesgs") or []),
        fit_type=fit_file_type(messages),
        serial_number=serial if isinstance(serial, int) and not isinstance(serial, bool) else None,
        time_created=created if isinstance(created, datetime) else None,
    )
