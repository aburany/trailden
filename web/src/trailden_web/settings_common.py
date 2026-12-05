"""Settings shared by production and development. Nothing here refuses to start.

``settings`` (production) and ``settings_dev`` star-import this and add their own rules. The values are
plain module-level assignments, so the type checker can see them.
"""

import os
from pathlib import Path

from trailden_web.envconf import parse_audience, parse_emails, parse_team_domain

BASE_DIR = Path(__file__).resolve().parent

# procrastinate.contrib.django comes first: the app must be ready before ours use it.
INSTALLED_APPS = ["procrastinate.contrib.django", "trailden_web.core"]

# Background jobs: Procrastinate keeps its queue in the same PostgreSQL database. The worker imports
# trailden_web.jobs by itself. No automatic search for "tasks" modules: one place, named here.
PROCRASTINATE_IMPORT_PATHS = ["trailden_web.jobs"]
PROCRASTINATE_AUTODISCOVER_MODULE_NAME = ""
# A finished job is deleted, a failed one stays (the status page counts them).
PROCRASTINATE_WORKER_DEFAULTS = {"delete_jobs": "successful"}

# The login check is first: nothing else runs for a request before it has been checked.
MIDDLEWARE = [
    "trailden_web.access.AccessMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "trailden_web.urls"
WSGI_APPLICATION = "trailden_web.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": False,
        "OPTIONS": {"context_processors": []},
    }
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("TRAILDEN_DB_NAME") or "training",
        "USER": os.environ.get("TRAILDEN_DB_USER") or "training",
        # A folder means a unix socket (peer login, no password).
        "HOST": os.environ.get("TRAILDEN_DB_HOST") or "/var/run/postgresql",
        "PORT": os.environ.get("TRAILDEN_DB_PORT") or "",
        "OPTIONS": {"connect_timeout": 5},
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

TRAILDEN_DATA_DIR = Path(os.environ.get("TRAILDEN_DATA_DIR") or "/srv/training/data")
# One line, the release tag, written by ops/bootstrap.sh. The status page shows it.
TRAILDEN_RELEASE_FILE = Path(os.environ.get("TRAILDEN_RELEASE_FILE") or "/var/lib/training/release")

# Cloudflare Access. All three must be set, or every request except /healthz gets a 503.
TRAILDEN_ACCESS_TEAM_DOMAIN = parse_team_domain(os.environ.get("TRAILDEN_ACCESS_TEAM_DOMAIN", ""))
TRAILDEN_ACCESS_AUD = parse_audience(os.environ.get("TRAILDEN_ACCESS_AUD", ""))
TRAILDEN_ALLOWED_EMAILS = parse_emails(os.environ.get("TRAILDEN_ALLOWED_EMAILS", ""))

USE_TZ = True
TIME_ZONE = "UTC"
USE_I18N = False
APPEND_SLASH = False

X_FRAME_OPTIONS = "DENY"
# No SECURE_SSL_REDIRECT and no SECURE_PROXY_SSL_HEADER: Cloudflare ends TLS and the app never trusts
# a forwarded "https" claim.

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
}
