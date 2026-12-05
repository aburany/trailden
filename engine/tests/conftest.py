"""Shared fixtures: the two made-up export archives are built and described once per test run."""

from __future__ import annotations

import pytest
from inventory_fixtures import Described, garmin_described, strava_described


@pytest.fixture(scope="session")
def strava(tmp_path_factory: pytest.TempPathFactory) -> Described:
    return strava_described(tmp_path_factory.mktemp("strava"))


@pytest.fixture(scope="session")
def garmin(tmp_path_factory: pytest.TempPathFactory) -> Described:
    return garmin_described(tmp_path_factory.mktemp("garmin"))
