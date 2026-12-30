"""Production settings. Everything comes from environment variables (see web/README.md)."""

import os

from django.core.exceptions import ImproperlyConfigured

from trailden_web.envconf import DEFAULT_HOSTS, csrf_trusted_origins, encryption_key, parse_hosts, secret_key
from trailden_web.settings_common import *  # noqa: F403 (the shared settings are meant to be re-exported)

if "TRAILDEN_DEV_LOGIN_EMAIL" in os.environ:
    # Not even an empty value: the dev login must never be near production.
    raise ImproperlyConfigured("TRAILDEN_DEV_LOGIN_EMAIL must not be set in production")

DEBUG = False
SECRET_KEY = secret_key(os.environ)
TRAILDEN_ENCRYPTION_KEY = encryption_key(os.environ)

ALLOWED_HOSTS = parse_hosts(os.environ.get("TRAILDEN_ALLOWED_HOSTS") or DEFAULT_HOSTS)
CSRF_TRUSTED_ORIGINS = csrf_trusted_origins(ALLOWED_HOSTS)
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = True
# The "__Host-" prefix makes the browser keep the cookie for this exact host only, over https, for the whole
# site, and refuses one set by a sibling host or a sub-domain. It needs the Secure flag, so only production
# has it.
CSRF_COOKIE_NAME = "__Host-csrftoken"
SESSION_COOKIE_SECURE = True
