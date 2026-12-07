"""Helpers of the API tests: a client that calls the API as the browser will, a small made-up history, and a
planted build of the pages. Every value is made up.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from django.http import HttpResponse
from django.test import Client

from trailden_engine.records import ActivityEfforts
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import batches, records, routes
from trailden_web.training.codes import ConnectionKind, RawFileStatus
from trailden_web.training.models import (
    Activity,
    ActivityEdit,
    ActivityLoad,
    ActivityRoute,
    BestEffort,
    RawFile,
)

API = "/api/v1/"
UNSAFE = ("post", "put", "patch", "delete")


class ApiClient:
    """Calls the API as the signed-in owner, the way the browser will: the Access token on every call, and on
    an unsafe one the site's Origin and Django's CSRF token (from ``GET me``) in ``X-CSRFToken``, with the
    cookie that answer set. Django's test client skips the CSRF check unless told not to: this one is told."""

    def __init__(self, headers: dict[str, str]) -> None:
        self.client = Client(enforce_csrf_checks=True)
        self.headers = headers
        self._token: str | None = None

    def token(self) -> str:
        if self._token is None:
            answer = self.get("me")
            assert answer.status_code == 200, answer.content
            self._token = answer.json()["csrf_token"]
        return self._token

    def get(self, path: str, **params: Any) -> HttpResponse:
        return self.call("get", path, params=params)

    def put(self, path: str, body: Any) -> HttpResponse:
        return self.call("put", path, body)

    def call(self, method: str, path: str, body: Any = None, *, params: dict[str, Any] | None = None,
             token: bool = True, headers: dict[str, str] | None = None, raw: str | None = None,
             content_type: str = "application/json") -> HttpResponse:
        """``path`` is under ``/api/v1/`` unless it starts with "/". ``raw``: the body as sent, else ``body``
        as JSON."""
        url = path if path.startswith("/") else API + path
        sent = dict(self.headers)
        if method in UNSAFE and token:
            sent["X-CSRFToken"] = self.token()
        sent.update(headers or {})
        data = raw if raw is not None else (json.dumps(body) if body is not None else "")
        call = getattr(self.client, method)
        if method in ("get", "head"):
            return call(url, params or {}, headers=sent)  # type: ignore[no-any-return]
        return call(url, data, content_type=content_type, headers=sent)  # type: ignore[no-any-return]


# --- a small made-up history ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Workout:
    """One made-up workout of the history: what its rows hold."""

    key: str
    start: datetime  # UTC
    offset: int | None
    family: str
    day: date  # its local day, worked out by hand (the readers must agree)
    indoor: bool = False
    name: str = ""
    override: str = ""  # an edit's sport override
    distance_m: float | None = 10_000.0  # the cleaned numbers (BestEffort)
    moving_s: int = 3_000
    climb_m: float | None = 40.0
    points: float = 60.0
    pending: bool = False  # no best efforts and no load yet
    summary_distance_m: float = 11_500.0  # the file's own (it differs: the readers must never show it)


@dataclass(frozen=True)
class History:
    athlete: Athlete
    workouts: tuple[Workout, ...]
    ids: dict[str, int] = field(default_factory=dict)
    files_waiting: int = 1
    files_failed: int = 1

    @property
    def first_day(self) -> date:
        return min(w.day for w in self.workouts)

    @property
    def last_day(self) -> date:
        return max(w.day for w in self.workouts)


def history_plan() -> tuple[Workout, ...]:
    """The made-up workouts, home Budapest (the default zone). Days were worked out by hand."""
    return (
        Workout("swim", datetime(2026, 2, 27, 6, 0, tzinfo=UTC), 60, "swim", date(2026, 2, 27),
                distance_m=1_500.0, moving_s=1_800, climb_m=None, points=25.0),
        Workout("run", datetime(2026, 3, 2, 7, 0, tzinfo=UTC), 60, "run", date(2026, 3, 2),
                name="Morning run"),
        Workout("indoor", datetime(2026, 3, 4, 17, 0, tzinfo=UTC), None, "ride", date(2026, 3, 4),
                indoor=True, distance_m=None, climb_m=None, points=70.0),
        # On a trip to New York: 23:15 there is the next day in UTC and in Budapest.
        Workout("trip", datetime(2026, 3, 7, 4, 15, tzinfo=UTC), -300, "run", date(2026, 3, 6)),
        # A ride the athlete says was something else: its rows were worked out for "other".
        Workout("override", datetime(2026, 3, 8, 9, 0, tzinfo=UTC), 60, "ride", date(2026, 3, 8),
                override="other", name="Commute"),
        Workout("pending", datetime(2026, 3, 10, 6, 30, tzinfo=UTC), 60, "run", date(2026, 3, 10),
                pending=True),
        # 22:30 UTC on 31 March is 00:30 on 1 April in Budapest (summer time from 29 March).
        Workout("boundary", datetime(2026, 3, 31, 22, 30, tzinfo=UTC), 120, "ride", date(2026, 4, 1)),
    )


def load_history(owner: Athlete, plan: tuple[Workout, ...]) -> History:
    """The plan's rows for ``owner``, written straight into the tables (no engine, no files): fast enough for
    every test, inside its own transaction. Also one file waiting and one refused."""
    ids: dict[str, int] = {}
    for w in plan:
        activity = Activity.objects.create(
            athlete=owner, start_time=w.start, utc_offset_min=w.offset, sport=w.family, sub_sport=None,
            family=w.family, indoor=w.indoor, elapsed_s=w.moving_s + 600.0, timer_s=w.moving_s + 120.0,
            distance_m=w.summary_distance_m, distance_source="gps", ascent_m=55.0, descent_m=54.0,
            avg_speed_mps=3.1, avg_heart_rate=141.0, max_heart_rate=171.0, avg_power=None, max_power=None,
            avg_cadence=84.0, has_gps=not w.indoor, sample_count=w.moving_s,
            streams_path=f"made/up/{w.key}.npz",
            engine_version=ENGINE_VERSION)
        ids[w.key] = activity.pk
        used = w.override or w.family
        if w.name or w.override:
            ActivityEdit.objects.create(athlete=owner, activity=activity, name=w.name,
                                        sport_override=w.override)
        if w.pending:
            continue
        efforts = ActivityEfforts(
            start=w.start, utc_offset_min=w.offset, family=used, indoor=w.indoor, cut=None,
            gpx_altitude=False, distance_source="gps", distance_m=w.distance_m, moving_s=w.moving_s,
            climb_m=w.climb_m, efforts=(),
            engine_version=ENGINE_VERSION, settings_version=records.EFFORT_SETTINGS.version())
        BestEffort.objects.create(
            athlete=owner, activity=activity, family=used, start=w.start, utc_offset_min=w.offset,
            distance_m=w.distance_m, moving_s=w.moving_s, climb_m=w.climb_m, data=efforts.to_dict(),
            engine_version=ENGINE_VERSION, settings_version=records.EFFORT_SETTINGS.version())
        ActivityLoad.objects.create(
            athlete=owner, activity=activity, family=used, picked_method="heart_rate", picked_points=w.points,
            picked_confidence="medium", data={}, engine_version=ENGINE_VERSION)
        # Its route row, current and with no line (no positions are planted here): a missing one would count
        # as stale in the freshness answer (step 7b).
        ActivityRoute.objects.create(
            athlete=owner, activity=activity, family=used, indoor=w.indoor, seconds=w.moving_s + 600,
            counts={}, engine_version=ENGINE_VERSION, settings_version=routes.ROUTE_SETTINGS.version())
    batch = batches.open_batch(owner, ConnectionKind.FILE_UPLOAD)
    for n, status in enumerate((RawFileStatus.WAITING, RawFileStatus.FAILED)):
        RawFile.objects.create(
            athlete=owner, batch=batch, sha256=f"{n:064x}", size_bytes=100, format="fit", gzipped=False,
            stored_path=f"made/up/{n}.fit", status=status.value,
            error_code="internal_error" if status is RawFileStatus.FAILED else "")
    return History(owner, plan, ids)


# --- a planted build of the pages -------------------------------------------------------------------------

SCRIPT = "assets/index-Ab3_Cd9z.js"
STYLE = "assets/index-Qw8-Er7t.css"
WORKER = "assets/maplibre-gl-worker-Zx1_Yv2u.mjs"
SHELL_HTML = (
    '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<title>Trailden</title>\n'
    f'<script type="module" crossorigin src="/{SCRIPT}"></script>\n'
    f'<link rel="stylesheet" crossorigin href="/{STYLE}">\n'
    '</head>\n<body><div id="root"></div></body>\n</html>\n')


def plant_build(root: Path, *, manifest: dict[str, Any] | None = None, shell: str | None = SHELL_HTML,
                files: tuple[str, ...] = (SCRIPT, STYLE, WORKER)) -> Path:
    """A build as Vite writes it: the shell, the manifest and the hashed files."""
    (root / "assets").mkdir(parents=True)
    (root / ".vite").mkdir()
    if shell is not None:
        (root / "index.html").write_text(shell)
    if manifest is None:
        manifest = {
            "index.html": {"file": SCRIPT, "name": "index", "src": "index.html", "isEntry": True,
                           "css": [STYLE], "assets": [WORKER]},
        }
    (root / ".vite" / "manifest.json").write_text(json.dumps(manifest))
    for name in files:
        (root / name).write_text(f"/* made-up {name} */\n")
    return root
