"""Settings for the web tests: like production (DEBUG off, a login check that is configured), made-up values.

The database is filled in by the throwaway PostgreSQL in conftest.py.
"""

from pathlib import Path

from trailden_web.settings_common import *  # noqa: F403 (the shared settings are meant to be re-exported)

DEBUG = False
SECRET_KEY = "a-made-up-key-for-tests-only-0123456789abcdef"
ALLOWED_HOSTS = ["testserver", "trailden.wolfsden.zone", "127.0.0.1", "localhost"]
CSRF_TRUSTED_ORIGINS = ["https://trailden.wolfsden.zone"]

# The tests never talk to a real PostgreSQL: conftest.py points this at its own throwaway server. Until
# then the database is a folder that doesn't exist, so a test that slipped past the fixture can only fail.
DATABASES = {"default": {**DATABASES["default"], "HOST": "/nonexistent/no-database-here"}}  # noqa: F405

TRAILDEN_ACCESS_TEAM_DOMAIN = "testteam.cloudflareaccess.com"
TRAILDEN_ACCESS_AUD = "f" * 64
TRAILDEN_ALLOWED_EMAILS = ("owner@example.invalid",)

# Never read the real data folder or release file of the machine the tests run on.
TRAILDEN_DATA_DIR = Path("/nonexistent/trailden-data")
TRAILDEN_RELEASE_FILE = Path("/nonexistent/trailden-release")
