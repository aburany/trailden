from django.urls import path

from trailden_web import views, withings_return
from trailden_web.api import api
from trailden_web.api.core import url_patterns

# The server's routes first; then the API; then the pages' shell for every other path (views.app_shell), which
# also answers 404 for an unknown path under status, healthz, api (JSON) and assets.
urlpatterns = [
    path("healthz", views.healthz, name="healthz"),
    path("status", views.status, name="status"),
    path("status/check-update", views.update_check, name="update_check"),
    path("status/update", views.update_run, name="update_run"),
    path("withings/return", withings_return.withings_return, name="withings_return"),
    path("api/v1/", url_patterns(api)),
    path("", views.app_shell, name="home"),
    path("<path:rest>", views.app_shell, name="app_route"),
]
