"""Development settings: for the developer's own machine, never for the NAS.

Starts without any environment variable. Set TRAILDEN_DEV_LOGIN_EMAIL to be logged in as that address
without a Cloudflare token. Only this module defines the setting, and the login check also requires
DEBUG, so the production settings cannot reach that path.
"""

import os

from django.core.exceptions import ImproperlyConfigured

from trailden_web.envconf import THROWAWAY_SECRET_KEY, normalize_email
from trailden_web.settings_common import *  # noqa: F403 (the shared settings are meant to be re-exported)

DEBUG = True
SECRET_KEY = THROWAWAY_SECRET_KEY
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
# The development server (port 8000) sends these origins; the origin check (origin.py) refuses any other POST.
CSRF_TRUSTED_ORIGINS = ["http://localhost:8000", "http://127.0.0.1:8000"]
CSRF_COOKIE_SECURE = False
SESSION_COOKIE_SECURE = False

_dev_login = os.environ.get("TRAILDEN_DEV_LOGIN_EMAIL", "").strip()
TRAILDEN_DEV_LOGIN_EMAIL = normalize_email(_dev_login) if _dev_login else None
if _dev_login and TRAILDEN_DEV_LOGIN_EMAIL is None:
    raise ImproperlyConfigured("TRAILDEN_DEV_LOGIN_EMAIL is not an email address")
