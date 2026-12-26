"""Fixtures of the training tests: a data folder of their own for every test, and an athlete.

Every test gets ``TRAILDEN_DATA_DIR`` pointed at a fresh temporary folder (the test settings' own value is a
folder that doesn't exist, so a test that slipped past this could only fail).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pytest_django.fixtures import Settings
from withings_world import withings_server, world  # noqa: F401 (fixtures: a made-up Withings)

from trailden_web.core.models import Athlete


@pytest.fixture(autouse=True)
def data_dir(settings: Settings, tmp_path: Path) -> Path:
    folder = tmp_path / "data"
    folder.mkdir(mode=0o700)
    settings.TRAILDEN_DATA_DIR = folder
    return folder


@pytest.fixture
def athlete(db: None) -> Athlete:
    return Athlete.objects.create(email="one@example.invalid")


@pytest.fixture
def other_athlete(db: None) -> Athlete:
    return Athlete.objects.create(email="two@example.invalid")
