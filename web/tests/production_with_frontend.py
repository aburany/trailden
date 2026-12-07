"""The production settings, with the built pages read from ``TEST_FRONTEND_ROOT``: for the test that runs
``trailden-web migrate`` against a planted build (test_serving.py). Production itself has no variable for the
folder: the build is the one in the package."""

import os
from pathlib import Path

from trailden_web.settings import *  # noqa: F403 (the production settings, re-exported)

TRAILDEN_FRONTEND_ROOT = Path(os.environ["TEST_FRONTEND_ROOT"])
