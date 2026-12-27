"""Reading one workout file from start to end: load, read, clean, resample, total up."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.loading import LoadedFile, load_bytes, load_path
from trailden_engine.model import Activity, FileIdentity, PoolSwim, SourceFormat, Streams1Hz, Summary
from trailden_engine.pool import distance_m, spread
from trailden_engine.readers.common import ReaderOutput
from trailden_engine.readers.fit import decode_fit, read_fit, read_fit_messages, watch_resting_hr
from trailden_engine.readers.gpx import read_gpx
from trailden_engine.readers.tcx import read_tcx
from trailden_engine.resample import to_1hz
from trailden_engine.sports import family, is_indoor
from trailden_engine.summary import summarize
from trailden_engine.track import build_track
from trailden_engine.version import ENGINE_VERSION


def read_activity(source: Path | bytes) -> Activity:
    """Read one workout file. Raises ``EngineError`` (and only that) when it can't."""
    loaded = load_path(source) if isinstance(source, Path) else load_bytes(source)
    try:
        return _read_loaded(loaded)
    except EngineError:
        raise
    except Exception as exc:
        # Nothing else may leave the engine: a raw message could quote a value from the file.
        raise EngineError(ErrorCode.INTERNAL, Stage.SUMMARY, cause=exc) from exc


def read_loaded(loaded: LoadedFile, fit_messages: dict[str, list[dict[str, Any]]] | None = None) -> Activity:
    """Like ``read_activity``, from a file that was loaded already. ``fit_messages`` are the FIT messages
    the caller decoded from ``loaded`` (so the inventory decodes each FIT file once). Raises ``EngineError``
    only."""
    try:
        return _read_loaded(loaded, fit_messages)
    except EngineError:
        raise
    except Exception as exc:
        raise EngineError(ErrorCode.INTERNAL, Stage.SUMMARY, cause=exc) from exc


def read_watch_resting_hr(source: bytes, sha256: str) -> int | None:
    """Only the resting heart rate the watch wrote into a workout file (``Activity.watch_resting_hr``): for a
    file that was read before the engine took it, when nothing else of it is wanted again. ``sha256`` is the
    content's the caller means. Raises ``EngineError`` only."""
    try:
        loaded = load_bytes(source)
        if loaded.sha256 != sha256:
            raise EngineError(ErrorCode.INVALID_INPUT, Stage.LOAD)
        if loaded.format is not SourceFormat.FIT:
            return None
        return watch_resting_hr(decode_fit(loaded.data).get("user_profile_mesgs") or [])
    except EngineError:
        raise
    except Exception as exc:
        raise EngineError(ErrorCode.INTERNAL, Stage.FIT, cause=exc) from exc


def _read_loaded(loaded: LoadedFile, fit_messages: dict[str, list[dict[str, Any]]] | None = None) -> Activity:
    if loaded.format is SourceFormat.FIT and fit_messages is not None:
        out: ReaderOutput = read_fit_messages(fit_messages)
    else:
        reader = {SourceFormat.FIT: read_fit, SourceFormat.GPX: read_gpx, SourceFormat.TCX: read_tcx}
        out = reader[loaded.format](loaded.data)
    track = build_track(out)
    streams = to_1hz(track)
    summary = summarize(track, streams)
    sport_family = family(out.sport, out.sub_sport)
    indoor = is_indoor(out.sub_sport, summary.has_gps)
    pool = _pool(out, sport_family, indoor)
    if pool is not None:
        streams, summary = _with_lengths(streams, summary, pool)
    identity = FileIdentity(
        sha256=loaded.sha256,
        format=loaded.format,
        was_gzipped=loaded.was_gzipped,
        fit_type=out.fit_type,
        manufacturer=out.manufacturer,
        product=out.product,
        serial_number=out.serial_number,
        time_created=out.time_created,
    )
    return Activity(
        identity=identity,
        sport=out.sport,
        sub_sport=out.sub_sport,
        sport_family=sport_family,
        indoor=indoor,
        track=track,
        streams=streams,
        summary=summary,
        device_totals=out.device_totals,
        engine_version=ENGINE_VERSION,
        utc_offset_min=out.utc_offset_min,
        watch_resting_hr=out.watch_resting_hr,
        hr_sensor=out.hr_sensor,
        power_meter=out.power_meter,
    )


DISTANCE_FROM_LENGTHS = "lengths"  # ``Summary.distance_source``: a pool swim's lengths give its distance
# More length messages than a swim has (500 km in a 25 m pool): not a watch's count. Such a file reads as it
# did before the lengths were read, so the work that grows with the number of lengths is bounded.
MAX_POOL_LENGTHS = 20_000


def _pool(out: ReaderOutput, sport_family: str, indoor: bool) -> PoolSwim | None:
    """A pool swim's lengths, when they give its distance: an indoor swim (``sports.is_indoor``: lap swimming,
    or a swim without positions) whose file has one session, names a pool length (10 to 150 m:
    ``readers.fit``) and has an active length at least (and no more lengths than ``MAX_POOL_LENGTHS``). Any
    other file: None, and nothing about it changes: a swim with GPS that also names a pool, or a pool swim
    and an open-water swim in one file, keep the distance their records carry."""
    if sport_family != "swim" or not indoor or out.session_count != 1:
        return None
    if out.pool_length_m is None or len(out.lengths) > MAX_POOL_LENGTHS:
        return None
    if not any(length.active for length in out.lengths):
        return None
    return PoolSwim(pool_m=float(out.pool_length_m), unit=out.pool_unit, lengths=out.lengths)


def _with_lengths(streams: Streams1Hz, summary: Summary, pool: PoolSwim) -> tuple[Streams1Hz, Summary]:
    """A pool swim with lengths takes its distance from them (``pool.py``), also when its records carry one:
    the lengths are what the watch counted. The total is the active lengths times the pool's length. Second
    by second, each active length adds the pool's length over its own seconds, and that is the speed too;
    when the lengths can't be laid on the clock, the streams stay as the records gave them. The samples are
    not touched: the sample count is the records' own."""
    total = distance_m(pool)
    channels = dict(streams.channels)
    laid = spread(pool, streams.start_epoch, streams.active)
    if laid is not None:
        channels["distance"], channels["speed"] = laid
    timer = summary.timer_s
    return (Streams1Hz(start_epoch=streams.start_epoch, active=streams.active, channels=channels, pool=pool),
            replace(summary, distance_m=total, distance_source=DISTANCE_FROM_LENGTHS,
                    avg_speed_mps=total / timer if timer > 0 else None))
