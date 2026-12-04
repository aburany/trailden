"""The WSGI entry point for gunicorn: ``gunicorn trailden_web.wsgi:application``."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "trailden_web.settings")

application = get_wsgi_application()
