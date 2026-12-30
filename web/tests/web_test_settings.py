"""Settings for the web tests: like production (DEBUG off, a login check that is configured), made-up values.

The database is filled in by the throwaway PostgreSQL in conftest.py.
"""

from pathlib import Path

from trailden_web.settings_common import *  # noqa: F403 (the shared settings are meant to be re-exported)

DEBUG = False
SECRET_KEY = "a-made-up-key-for-tests-only-0123456789abcdef"
TRAILDEN_ENCRYPTION_KEY = "a-made-up-encryption-key-for-tests-only-0123456789"
ALLOWED_HOSTS = ["testserver", "trailden.wolfsden.zone", "127.0.0.1", "localhost"]
CSRF_TRUSTED_ORIGINS = ["https://trailden.wolfsden.zone"]
# Like production: the host-bound cookie name needs the Secure flag.
CSRF_COOKIE_NAME = "__Host-csrftoken"
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = True  # as production: a script gets the token from GET /api/v1/me, never the cookie

# The tests never talk to a real PostgreSQL: conftest.py points this at its own throwaway server. Until
# then the database is a folder that doesn't exist, so a test that slipped past the fixture can only fail.
DATABASES = {"default": {**DATABASES["default"], "HOST": "/nonexistent/no-database-here"}}  # noqa: F405

TRAILDEN_ACCESS_TEAM_DOMAIN = "testteam.cloudflareaccess.com"
TRAILDEN_ACCESS_AUD = "f" * 64
TRAILDEN_ALLOWED_EMAILS = ("owner@example.invalid",)

# Never read the real data folder or release file of the machine the tests run on.
TRAILDEN_DATA_DIR = Path("/nonexistent/trailden-data")
# Nor the build in the checkout: a test plants a build of its own (the "frontend" fixture in conftest.py).
TRAILDEN_FRONTEND_ROOT = Path("/nonexistent/trailden-frontend")
TRAILDEN_RESULT_DIR = Path("/nonexistent/trailden-results")
TRAILDEN_RELEASE_FILE = TRAILDEN_RESULT_DIR / "release"

# The state files ops/ leaves for the status page: never the real ones of the machine the tests run on, and a
# test that tries to write the update request can only fail unless it points the setting at a folder of
# its own.
TRAILDEN_UPDATE_AVAILABLE_FILE = TRAILDEN_RESULT_DIR / "update-available"
TRAILDEN_UPDATE_CHECK_FILE = TRAILDEN_RESULT_DIR / "update-check"
TRAILDEN_UPDATE_RESULT_FILE = TRAILDEN_RESULT_DIR / "update-result"
TRAILDEN_BACKUP_RESULT_FILE = TRAILDEN_RESULT_DIR / "backup-result"
TRAILDEN_RESTORE_TEST_FILE = TRAILDEN_RESULT_DIR / "restore-test-result"
TRAILDEN_BACKUP_MANIFEST = TRAILDEN_RESULT_DIR / "backups"
TRAILDEN_STATE_DIR = Path("/nonexistent/trailden-state")
TRAILDEN_UPDATE_REQUEST_FILE = TRAILDEN_STATE_DIR / "update-request"
TRAILDEN_BACKUP_DIR = Path("/nonexistent/trailden-data/backups")
# The gap between two presses of the update buttons is off here: many tests press twice in a row (check, then
# update), among them ops/tests/test_web_boundary.py, which runs the real update.sh in between. The tests of
# the gap set the real number (test_update_buttons.py); test_web_settings.py pins it in production and
# development.
TRAILDEN_UPDATE_PRESS_GAP_SECONDS = 0
