"""The route line of each workout in the database (``ActivityRoute``): what the workout's map and the heatmap
draw. The maths is the engine's (``trailden_engine.display.route_of``, engine README "The route line and the
chart streams"); this module stores its result. What the pages read is ``display_read``.

**Written where the best efforts are written** (``processing.derive``, not with ``curves=False``): on the
same prepared activity, after the sport override, so the line is made for the family the other rows were
worked out for. One row per activity, also when it has no route (both lines and the box None): "no route"
differs from "not worked out yet" (no row). A workout without a file (importer part 2) has no row and never
will: its readers answer "no route" for it (``display_read``), and no rule reads it as missing.

**Stale** (part 1's rule): another ``settings_version`` (it holds the engine version, the tolerances, the gap
rule, ``keep_cut``, the caps and the precision), another engine version, a family that is not the one the
activity's rows are worked out for (its sport changed), or new streams (the file read again, which writes the
row again anyway). Nothing else changes a line: no threshold, no home zone, no other workout. The version
recompute (``recompute.stale_raw_files``) reads a stale or missing one's file again, so the update's
``recompute --defer`` fills in the rows of the workouts stored before this step.

The map's squares the line was in are written with it, in the same row (``explored``).

When the engine refuses the route of one activity (it never should), the activity keeps its other rows and has
no route row, and every version recompute tries again (as the best efforts: a bug in the map must not lose a
workout). The log line names the activity's id and the code, never a position.

**Privacy.** The row holds where the athlete trains. Positions never go into a log line, an error text, a
job's arguments (no job here: the route is part of processing a file) or a report. ``route_dict`` is the one
place the stored lines are put back together, for the readers and the tests.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from django.db.models import F, Q, Value
from django.db.models.functions import Coalesce, NullIf

from trailden_engine.display import ActivityRoute as EngineRoute
from trailden_engine.display import RouteSettings, route_of
from trailden_engine.errors import EngineError
from trailden_engine.load import PreparedActivity
from trailden_engine.model import Activity as EngineActivity
from trailden_engine.version import ENGINE_VERSION
from trailden_web.training import explored
from trailden_web.training.models import Activity, ActivityRoute, with_file

LOGGER = logging.getLogger("trailden_web.training")

# The engine's defaults (part 1: 3 m and 25 m, measured on public samples). There is no profile to change
# them yet. Other settings give another settings version: the version recompute then makes every line again.
ROUTE_SETTINGS = RouteSettings()

BOX = ("south", "west", "north", "east")
# The columns that hold the engine's result: ``route_dict`` makes its ``to_dict()`` from them.
COLUMNS = ("family", "indoor", "seconds", *BOX, "detail", "overview", "counts", "engine_version",
           "settings_version")


def route_columns(found: EngineRoute) -> dict[str, Any]:
    """The columns of an ``ActivityRoute`` row for the engine's result."""
    data = found.to_dict()
    box = data["bbox"] if data["bbox"] is not None else [None] * len(BOX)
    return {"family": data["family"], "indoor": data["indoor"], "seconds": data["seconds"],
            **dict(zip(BOX, box, strict=True)),
            "detail": data["detail"], "overview": data["overview"], "counts": data["counts"],
            "engine_version": data["engine_version"], "settings_version": data["settings_version"]}


def route_dict(row: ActivityRoute | Mapping[str, Any]) -> dict[str, Any]:
    """A stored row (or its ``COLUMNS`` by name) as the engine's ``to_dict()``: ``ActivityRoute.from_dict``
    reads it back (a test holds it equal to the engine's result on a fresh read of the file)."""
    values = row if isinstance(row, Mapping) else {name: getattr(row, name) for name in COLUMNS}
    box = [values[name] for name in BOX]
    return {"family": values["family"], "indoor": values["indoor"], "seconds": values["seconds"],
            "detail": values["detail"], "overview": values["overview"],
            "bbox": None if values["south"] is None else box, "counts": values["counts"],
            "engine_version": values["engine_version"], "settings_version": values["settings_version"]}


def is_current(engine_version: str, settings_version: str) -> bool:
    """A stored line made by this engine with these settings (else the next update makes it again)."""
    return engine_version == ENGINE_VERSION and settings_version == ROUTE_SETTINGS.version()


def outdated_route() -> Q:
    """The activities (a filter on ``Activity``) whose route row is there but stale (the module's text): of
    another engine version or settings, or made for another family than the one its rows are worked out for
    (the override, else the file's: ``processing.worked_out_as``)."""
    return Q(route__isnull=False) & (
        ~Q(route__engine_version=ENGINE_VERSION) | ~Q(route__settings_version=ROUTE_SETTINGS.version())
        | ~Q(route__family=Coalesce(NullIf(F("edit__sport_override"), Value("")), F("family"))))


def stale_route() -> Q:
    """The activities whose route row is missing or stale: the one definition the version recompute
    (``recompute.stale_raw_files``) and the athlete's freshness answer (``freshness_read``) both read. Only a
    workout from a file has a route (``models.with_file``): one without a file never has a row, and that is
    never a missing one."""
    return with_file() & (Q(route__isnull=True) | outdated_route())


def store_route(activity: Activity, engine: EngineActivity, prepared: PreparedActivity,
                now: datetime) -> None:
    """The route of one activity, from the prepared activity ``processing.derive`` just made (the sport
    override applied). The caller holds the athlete's lock, in a transaction."""
    try:
        found = route_of(engine, ROUTE_SETTINGS, prepared=prepared)
    except EngineError as exc:
        # The activity keeps its other rows. Its old row (another sport, other streams) is gone: it would draw
        # the workout as it was. The version recompute tries again (a missing row is stale).
        LOGGER.warning("activity %s: route not worked out: %s", activity.pk, exc.code.value)
        ActivityRoute.objects.of(activity.athlete_id).filter(activity=activity).delete()
        return
    ActivityRoute.objects.update_or_create(athlete_id=activity.athlete_id, activity=activity,
                                           defaults={**route_columns(found), "computed_at": now,
                                                     **explored.columns(found.detail, now)})
