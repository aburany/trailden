"""The WSGI entry point for gunicorn: ``gunicorn trailden_web.wsgi:application``."""

import os

from django.core.wsgi import get_wsgi_application

# systemd hands every service the same secrets file. Only the worker talks to Garmin, so the web process
# doesn't keep Garmin's key (``training/garmin_sync.py``).
os.environ.pop("GARMIN_API_KEY", None)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "trailden_web.settings")

application = get_wsgi_application()
