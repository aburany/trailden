"""Reading one workout file from start to end: load, read, clean, resample, total up."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.loading import LoadedFile, load_bytes, load_path
from trailden_engine.model import Activity, FileIdentity, SourceFormat
from trailden_engine.readers.common import ReaderOutput
from trailden_engine.readers.fit import read_fit, read_fit_messages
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


def _read_loaded(loaded: LoadedFile, fit_messages: dict[str, list[dict[str, Any]]] | None = None) -> Activity:
    if loaded.format is SourceFormat.FIT and fit_messages is not None:
        out: ReaderOutput = read_fit_messages(fit_messages)
    else:
        reader = {SourceFormat.FIT: read_fit, SourceFormat.GPX: read_gpx, SourceFormat.TCX: read_tcx}
        out = reader[loaded.format](loaded.data)
    track = build_track(out)
    streams = to_1hz(track)
    summary = summarize(track, streams)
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
        sport_family=family(out.sport, out.sub_sport),
        indoor=is_indoor(out.sub_sport, summary.has_gps),
        track=track,
        streams=streams,
        summary=summary,
        device_totals=out.device_totals,
        engine_version=ENGINE_VERSION,
        utc_offset_min=out.utc_offset_min,
    )
