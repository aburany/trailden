"""Development settings: for the developer's own machine, never for the NAS.

Starts without any environment variable. Set TRAILDEN_DEV_LOGIN_EMAIL to be logged in as that address
without a Cloudflare token. Only this module defines the setting, and the login check also requires
DEBUG, so the production settings cannot reach that path.
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from trailden_web.envconf import (
    DEV_ORIGINS,
    THROWAWAY_ENCRYPTION_KEY,
    THROWAWAY_SECRET_KEY,
    normalize_email,
    parse_dev_origins,
)
from trailden_web.settings_common import *  # noqa: F403 (the shared settings are meant to be re-exported)

# The NAS keeps its configuration in this folder (ops/bootstrap.sh makes it). These settings switch DEBUG and
# the developer's login on, so they refuse to load where it is: a stray
# DJANGO_SETTINGS_MODULE=trailden_web.settings_dev in an env file of the NAS must not open the app (review 3,
# N1). A link counts too. Fixed on purpose: a variable to move it would sit in the same env files.
NAS_CONFIG_DIR = "/etc/training"
if os.path.lexists(NAS_CONFIG_DIR):
    raise ImproperlyConfigured(
        f"{NAS_CONFIG_DIR} exists, so this is the NAS: the development settings refuse to load")

DEBUG = True
SECRET_KEY = THROWAWAY_SECRET_KEY
TRAILDEN_ENCRYPTION_KEY: str | None = THROWAWAY_ENCRYPTION_KEY
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
# The origins the origin check (origin.py) and Django's CSRF check trust for an unsafe request, from one
# variable, TRAILDEN_DEV_ORIGINS (comma separated). The default: the development server on 8000 and on 8102
# (web/README.md), and Vite's dev server on 5173 (it proxies /api and /status here, and the browser sends
# Vite's origin), each by both names.
CSRF_TRUSTED_ORIGINS = parse_dev_origins(os.environ.get("TRAILDEN_DEV_ORIGINS") or DEV_ORIGINS)
CSRF_COOKIE_SECURE = False
SESSION_COOKIE_SECURE = False

# Workout files of a developer's machine: a folder of the checkout that git ignores (".gitignore": /data/),
# never the NAS path. The made-up athlete (trailden-web made_up_athlete) may be created only where this is
# True.
_REPO = BASE_DIR.parents[2]  # noqa: F405 (BASE_DIR comes from settings_common)
TRAILDEN_DATA_DIR = Path(os.environ.get("TRAILDEN_DATA_DIR") or _REPO / "data" / "dev")
TRAILDEN_MADE_UP_DATA_ALLOWED = True

# TRAILDEN_TEST_SITE=1: this copy is a test site, and every page says so (testsite.py). Only read here: the
# real copy can't be labelled by a variable.
TRAILDEN_TEST_SITE = os.environ.get("TRAILDEN_TEST_SITE", "").strip() == "1"

_dev_login = os.environ.get("TRAILDEN_DEV_LOGIN_EMAIL", "").strip()
TRAILDEN_DEV_LOGIN_EMAIL = normalize_email(_dev_login) if _dev_login else None
if _dev_login and TRAILDEN_DEV_LOGIN_EMAIL is None:
    raise ImproperlyConfigured("TRAILDEN_DEV_LOGIN_EMAIL is not an email address")
