"""The label of a test site: on every page of it, never on the real copy, and no update buttons there."""

from __future__ import annotations

from pathlib import Path

import pytest
from api_helpers import SHELL_HTML, plant_build
from django.test import Client
from pytest_django.fixtures import Settings
from status_helpers import plant_state
from test_web_settings import GOOD_KEY, values

from trailden_web import testsite

LINE = "Test site: everything here is made up."


@pytest.fixture
def build(tmp_path: Path, settings: Settings) -> Path:
    settings.TRAILDEN_FRONTEND_ROOT = plant_build(tmp_path / "frontend")
    return tmp_path


@pytest.fixture
def test_site(settings: Settings) -> None:
    settings.TRAILDEN_TEST_SITE = True


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/", "/sleep", "/sleep/2026-12-31"])
def test_the_shell_of_a_test_site_carries_the_mark_once_in_its_head(build: Path, signed_in: dict[str, str],
                                                                    test_site: None, path: str) -> None:
    page = Client().get(path, headers=signed_in).content
    assert page.count(testsite.MARK) == 1
    assert page.index(testsite.MARK) < page.index(b"</head>")
    assert page.replace(testsite.MARK, b"") == SHELL_HTML.encode()


@pytest.mark.django_db
def test_the_shell_of_the_real_copy_is_the_built_one(build: Path, signed_in: dict[str, str]) -> None:
    assert Client().get("/", headers=signed_in).content == SHELL_HTML.encode()


@pytest.mark.django_db
def test_the_status_page_of_a_test_site_says_so_and_offers_no_updates(
        client: Client, signed_in: dict[str, str], tmp_path: Path, settings: Settings,
        test_site: None) -> None:
    plant_state(tmp_path, settings)
    page = client.get("/status", headers=signed_in).content.decode()
    assert page.index(LINE) < page.index("<h1>")
    assert "There is nothing to update here" in page
    assert "Check for updates" not in page
    assert "Running release" not in page
    assert "Report for pasting" in page


@pytest.mark.django_db
def test_the_status_page_of_the_real_copy_has_its_buttons_and_no_label(
        client: Client, signed_in: dict[str, str], tmp_path: Path, settings: Settings) -> None:
    plant_state(tmp_path, settings)
    page = client.get("/status", headers=signed_in).content.decode()
    assert "est site" not in page
    assert "Check for updates" in page
    assert "Running release" in page


@pytest.mark.django_db
def test_the_page_without_a_build_says_it_too(client: Client, signed_in: dict[str, str], tmp_path: Path,
                                              settings: Settings, test_site: None) -> None:
    settings.TRAILDEN_FRONTEND_ROOT = tmp_path / "none"
    assert LINE in client.get("/", headers=signed_in).content.decode()


def test_only_the_development_settings_read_the_variable() -> None:
    assert values("trailden_web.settings_dev", TRAILDEN_TEST_SITE="1")["TRAILDEN_TEST_SITE"] is True
    assert values("trailden_web.settings_dev")["TRAILDEN_TEST_SITE"] is False
    assert values("trailden_web.settings", TRAILDEN_SECRET_KEY=GOOD_KEY,
                  TRAILDEN_TEST_SITE="1")["TRAILDEN_TEST_SITE"] == "<undefined>"
