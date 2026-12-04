"""Production settings. Everything comes from environment variables (see web/README.md)."""

import os

from django.core.exceptions import ImproperlyConfigured

from trailden_web.envconf import DEFAULT_HOSTS, csrf_trusted_origins, parse_hosts, secret_key
from trailden_web.settings_common import *  # noqa: F403 (the shared settings are meant to be re-exported)

if "TRAILDEN_DEV_LOGIN_EMAIL" in os.environ:
    # Not even an empty value: the dev login must never be near production.
    raise ImproperlyConfigured("TRAILDEN_DEV_LOGIN_EMAIL must not be set in production")

DEBUG = False
SECRET_KEY = secret_key(os.environ)

ALLOWED_HOSTS = parse_hosts(os.environ.get("TRAILDEN_ALLOWED_HOSTS") or DEFAULT_HOSTS)
CSRF_TRUSTED_ORIGINS = csrf_trusted_origins(ALLOWED_HOSTS)
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = True
