"""``trailden-garmin-check``: does the Personal API key work, and does Garmin send the full workout file?

Run on the NAS through ``ops/garmin-check.sh``, which hands over the key without printing it.
It prints counts, field names and yes/no only: no dates, names, places, ids or measured values, so
the output is safe to paste.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import time
import zipfile
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from trailden_connectors.errors import ConnectorError, ErrorCode
from trailden_connectors.garmin import MAX_DOWNLOAD_BYTES, GarminClient
from trailden_connectors.http import Transport, urllib_transport
from trailden_engine.errors import EngineError
from trailden_engine.loading import LoadedFile, load_bytes
from trailden_engine.model import SourceFormat
from trailden_engine.pipeline import read_activity
from trailden_engine.structure import describe

KEY_VARIABLE = "GARMIN_API_KEY"
TOKEN_CACHE_NAME = "garmin-token.json"  # noqa: S105 (a file name)
LIST_LIMIT = 20  # Garmin's own examples use 20; the maximum isn't published
MAX_MEMBERS = 20
MAX_UNPACKED_BYTES = 4 * MAX_DOWNLOAD_BYTES

_PLAIN_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}")
_EXTENSION = re.compile(r"\.([A-Za-z0-9]{1,8})$")

HINTS = {
    ErrorCode.NO_KEY: "No key. On the NAS, run: ops/set-secret.sh garmin",
    ErrorCode.KEY_REJECTED: ("Garmin refused the key. Check it was copied whole (type it again with "
                             "ops/set-secret.sh garmin) and that it hasn't expired."),
    ErrorCode.FORBIDDEN: ("Garmin answered 'forbidden'. Either the key lacks access, or Garmin blocks this "
                          "kind of client. Paste these lines to Claude."),
    ErrorCode.RATE_LIMITED: "Garmin says too many requests. Wait an hour, then run the check again.",
    ErrorCode.NETWORK: "No answer from Garmin. Check that the container reaches the internet.",
    ErrorCode.UNAVAILABLE: "Garmin's side is failing right now. Try again later.",
}

Out = Callable[[str], None]


def main(argv: list[str] | None = None, *, transport: Transport = urllib_transport,
         today: date | None = None, out: Out = print, clock: Callable[[], float] = time.time) -> int:
    parser = argparse.ArgumentParser(prog="trailden-garmin-check", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--details", action="store_true",
                        help="also print the downloaded file's structure report (no values, safe to paste)")
    args = parser.parse_args(argv)

    out("Garmin key check. Only counts, field names and yes/no are shown: safe to paste.")
    key = os.environ.get(KEY_VARIABLE, "")
    if not key.strip():
        out(HINTS[ErrorCode.NO_KEY])
        return 2
    cache = Path(os.environ.get("HOME") or ".") / TOKEN_CACHE_NAME
    try:
        client = GarminClient(key, token_cache=cache, transport=transport, clock=clock)
        return _check(client, today or date.today(), out, details=args.details)
    except ConnectorError as error:
        out(f"FAILED: {error}")
        hint = HINTS.get(error.code)
        out(hint or "Paste these lines to Claude.")
        return 2
    except Exception as exc:  # noqa: BLE001 (deliberate, see below)
        # Anything else is a bug of ours; its message could hold a value, so only the class is shown.
        out(f"FAILED: unexpected {type(exc).__name__}. Paste these lines to Claude.")
        return 3


def _check(client: GarminClient, today: date, out: Out, *, details: bool) -> int:
    """The verdict comes first; how far back the key reaches is asked last, and may fail on its own."""
    client.token()
    out("token: ok")

    recent = client.search_activities(limit=LIST_LIMIT, start_date=today - timedelta(days=7), end_date=today)
    out(f"workouts in the last 7 days: {_count(recent)}")
    sample = recent or client.search_activities(limit=1)
    if sample:
        verdict = _download_and_judge(client, sample[0], out, details=details)
    else:
        out("no workout to download: record one, then run the check again")
        out("verdict: unknown")
        verdict = 1

    for years in (1, 5):
        label = f"workouts {years} year{'s' if years > 1 else ''} ago, in a 30-day window"
        end = today - timedelta(days=365 * years)
        try:
            found = client.search_activities(limit=LIST_LIMIT, start_date=end - timedelta(days=30),
                                             end_date=end)
        except ConnectorError as error:
            out(f"{label}: couldn't ask ({error})")
            continue
        out(f"{label}: {_count(found)}")
    return verdict


def _download_and_judge(client: GarminClient, summary: dict[str, Any], out: Out, *, details: bool) -> int:
    fields = sorted({_plain(key) for key in summary})
    out(f"fields in a workout summary ({len(fields)}): {', '.join(fields)}")
    out(f"sport of the workout downloaded: {_sport(summary)}")
    activity_id = summary.get("activityId")
    if type(activity_id) is not int:
        raise ConnectorError(ErrorCode.BAD_RESPONSE, stage="list")
    kind, files = _unpack(client.download_activity(activity_id))
    out(f"download: ok, {kind} with {len(files)} file(s): {', '.join(ext for ext, _ in files) or '-'}")
    return _judge(files, out, details=details)


def _unpack(body: bytes) -> tuple[str, list[tuple[str, bytes]]]:
    """The files in Garmin's download. Member names are never used, except for their extension."""
    if body[:4] != b"PK\x03\x04":
        return "a single file", [("(no name)", body)]
    files: list[tuple[str, bytes]] = []
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            members = [info for info in archive.infolist() if not info.is_dir()]
            if len(members) > MAX_MEMBERS:
                raise ConnectorError(ErrorCode.DOWNLOAD_TOO_LARGE, stage="unpack")
            for info in members:
                with archive.open(info) as handle:
                    data = handle.read(MAX_DOWNLOAD_BYTES + 1)
                total += len(data)
                if len(data) > MAX_DOWNLOAD_BYTES or total > MAX_UNPACKED_BYTES:
                    raise ConnectorError(ErrorCode.DOWNLOAD_TOO_LARGE, stage="unpack")
                files.append((_extension(info.filename), data))
    except ConnectorError:
        raise
    except Exception as exc:  # noqa: BLE001 (deliberate) BadZipFile, encrypted or unsupported members, zlib errors...
        raise ConnectorError(ErrorCode.DOWNLOAD_NOT_A_FILE, stage="unpack", cause=exc) from None
    return "a ZIP", files


def _judge(files: list[tuple[str, bytes]], out: Out, *, details: bool) -> int:
    workout: LoadedFile | None = None
    for _, data in files:
        try:
            workout = load_bytes(data)
            break
        except EngineError:
            continue
    if workout is None:
        out("workout file in the download: none found")
        out("verdict: full FIT file: no")
        return 1

    try:
        structure = describe(workout)
    except EngineError as error:
        out(f"file: {workout.format.value}, structure unreadable: {error}")
        out("verdict: full FIT file: no")
        return 1
    raw_messages = structure.get("messages")
    messages: dict[str, dict[str, Any]] = raw_messages if isinstance(raw_messages, dict) else {}
    out(f"file: {workout.format.value}, FIT type: {structure.get('fit_type', '-')}")
    if messages:
        counts = ", ".join(f"{name} {info['count']}" for name, info in messages.items())
        developer = sum(int(info.get("developer_fields", 0)) for info in messages.values())
        out(f"messages: {counts}")
        out(f"developer fields: {developer}")

    try:
        activity = read_activity(workout.data)
        out(f"engine: read ok, channels: {', '.join(sorted(activity.streams.channels)) or '-'}")
        engine_ok = True
    except EngineError as error:
        out(f"engine: {error}")
        engine_ok = False

    full = (workout.format is SourceFormat.FIT and structure.get("fit_type") == "activity"
            and "session_mesgs" in messages and "record_mesgs" in messages and engine_ok)
    out(f"verdict: full FIT file: {'yes' if full else 'no'}")
    if details:
        out(json.dumps(structure, indent=2, default=str))
    return 0 if full else 1


def _count(items: list[dict[str, Any]]) -> str:
    return f"{len(items)}+" if len(items) >= LIST_LIMIT else str(len(items))


def _plain(text: object) -> str:
    value = str(text)
    return value if _PLAIN_NAME.fullmatch(value) else "(other)"


def _sport(summary: dict[str, Any]) -> str:
    kind = summary.get("activityType")
    key = kind.get("typeKey") if isinstance(kind, dict) else None
    return _plain(key) if isinstance(key, str) else "(unknown)"


def _extension(name: str) -> str:
    match = _EXTENSION.search(name)
    return match.group(1).lower() if match else "(none)"


if __name__ == "__main__":
    raise SystemExit(main())
