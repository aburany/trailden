from django.urls import path

from trailden_web import views

urlpatterns = [
    path("healthz", views.healthz, name="healthz"),
    path("", views.home, name="home"),
    path("status", views.status, name="status"),
    path("status/check-update", views.update_check, name="update_check"),
    path("status/update", views.update_run, name="update_run"),
]
