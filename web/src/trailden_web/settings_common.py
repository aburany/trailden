"""Settings shared by production and development. Nothing here refuses to start.

``settings`` (production) and ``settings_dev`` star-import this and add their own rules. The values are
plain module-level assignments, so the type checker can see them.
"""

import os
from pathlib import Path

from trailden_web.envconf import parse_audience, parse_emails, parse_team_domain

BASE_DIR = Path(__file__).resolve().parent

# procrastinate.contrib.django comes first: the app must be ready before ours use it.
# The training app (workouts, load, thresholds) registers its background tasks itself when Django starts.
INSTALLED_APPS = ["procrastinate.contrib.django", "trailden_web.core", "trailden_web.training"]

# Background jobs: Procrastinate keeps its queue in the same PostgreSQL database. The worker imports
# trailden_web.jobs by itself. No automatic search for "tasks" modules: one place, named here.
PROCRASTINATE_IMPORT_PATHS = ["trailden_web.jobs"]
PROCRASTINATE_AUTODISCOVER_MODULE_NAME = ""
# A finished job is deleted, a failed one stays (the status page counts them). When the worker is stopped, a
# job still running after 5 seconds is told so (``should_abort``): the Garmin sync then ends before its next
# request. The other jobs don't ask, and are waited for as before (the unit's TimeoutStopSec is the limit). An
# ``async def`` task would be cancelled in the middle instead: we have none.
PROCRASTINATE_WORKER_DEFAULTS = {"delete_jobs": "successful", "shutdown_graceful_timeout": 5}

# The login check is first: nothing else runs for a request before it has been checked. Then the origin check
# (every unsafe request), then our headers (headers.py: the two content policies, no-store by default), then
# Django's security headers. WhiteNoise (serving.AssetsMiddleware) answers a built file under /assets/ before
# anything below it runs, so everything above it sees its answers, and the login check guards the files too.
MIDDLEWARE = [
    "trailden_web.access.AccessMiddleware",
    "trailden_web.origin.TrustedOriginMiddleware",
    "trailden_web.headers.SecurityHeadersMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "trailden_web.serving.AssetsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# A refused CSRF token under /api/ is the API's JSON 403; Django's own page elsewhere (views.csrf_failure).
CSRF_FAILURE_VIEW = "trailden_web.views.csrf_failure"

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

# The built pages (Vite's output from ui/): index.html, .vite/manifest.json and assets/. In the package, so
# the wheel the NAS installs carries them; never from the environment. Only assets/ is served (serving.py).
TRAILDEN_FRONTEND_ROOT = BASE_DIR / "frontend"

# The small files ops/ leaves for the status page (see ops/lib.sh, and statefiles.py for how they are read)
# are in a folder only root can write, so this app can read them and can never change or replace one. The
# one file the app writes itself is the update request, in its own folder. The backups are on the data
# dataset.
TRAILDEN_RESULT_DIR = Path(os.environ.get("TRAILDEN_RESULT_DIR") or "/var/lib/trailden-state")
# One line, the release tag, written by ops/bootstrap.sh. The status page shows it.
TRAILDEN_RELEASE_FILE = Path(os.environ.get("TRAILDEN_RELEASE_FILE") or TRAILDEN_RESULT_DIR / "release")
TRAILDEN_UPDATE_AVAILABLE_FILE = TRAILDEN_RESULT_DIR / "update-available"
TRAILDEN_UPDATE_CHECK_FILE = TRAILDEN_RESULT_DIR / "update-check"
TRAILDEN_UPDATE_RESULT_FILE = TRAILDEN_RESULT_DIR / "update-result"
TRAILDEN_BACKUP_RESULT_FILE = TRAILDEN_RESULT_DIR / "backup-result"
TRAILDEN_RESTORE_TEST_FILE = TRAILDEN_RESULT_DIR / "restore-test-result"
# Which dumps ops/backup.sh made (name, size, sha256): only those count as backups.
TRAILDEN_BACKUP_MANIFEST = TRAILDEN_RESULT_DIR / "backups"
TRAILDEN_STATE_DIR = Path(os.environ.get("TRAILDEN_STATE_DIR") or "/var/lib/training")
TRAILDEN_UPDATE_REQUEST_FILE = TRAILDEN_STATE_DIR / "update-request"
TRAILDEN_BACKUP_DIR = TRAILDEN_DATA_DIR / "backups"
# After a request the page has sent, both update buttons refuse a press (409) for this long (views._busy),
# also when root has already taken the request. 15 s: at most 5 requests in any minute, so the page alone
# never starts trailden-update.service more often than its old limit (5 a minute) or systemd's default start
# limit (5 in 10 seconds), and the path unit's limit (100 a minute) is far away. A check (a git fetch of a
# second or two) is long done by then.
TRAILDEN_UPDATE_PRESS_GAP_SECONDS = 15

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

# Two of Django's loggers are made quieter (access.py, review 3, A6): Django's line about an answer the login
# check gave ("Forbidden: /<path>", with whatever path the caller chose) is dropped, as the refusal's reason
# code is logged already; and a bad Host header is logged without its text and without the traceback. After
# the login Django still logs the path of every 4xx and 5xx (web/README.md, "The API").
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "refusals_once": {"()": "trailden_web.access.RefusedRequestLogFilter"},
        "host_without_its_text": {"()": "trailden_web.access.DisallowedHostLogFilter"},
    },
    "formatters": {"plain": {"format": "%(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "loggers": {
        "django.request": {"filters": ["refusals_once"]},
        "django.security.DisallowedHost": {"filters": ["host_without_its_text"]},
    },
    "root": {"handlers": ["console"], "level": "WARNING"},
}
