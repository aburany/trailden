"""The JSON API (Django Ninja), mounted at ``api/v1/`` (``urls.py``). Its rules: ``core.py`` and
``web/README.md``, "The API". Endpoints call the readers (``training/*_read.py``, ``training/days.py``) and
never the ORM: a test reads this package's code to check.
"""

from trailden_web.api import (
    explored,
    fitness,
    freshness,
    garmin_sync,
    health,
    heatmap,
    home,
    me,
    progress,
    records,
    sleep,
    thresholds,
    weight,
    withings,
    workout,
    workouts,
)
from trailden_web.api.core import make_api

PREFIX = "/api/v1/"

api = make_api("api-1", [("", me.router), ("", workouts.router), ("", workout.router),
                          ("", freshness.router), ("", fitness.router), ("", records.router),
                           ("", heatmap.router), ("", thresholds.router), ("", garmin_sync.router),
                           ("", home.router), ("", weight.router), ("", withings.router),
                           ("", progress.router), ("", sleep.router),
                           ("", health.router), ("", explored.router)])
