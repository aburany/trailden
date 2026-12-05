"""What the inventory tests share: the two made-up exports, built and described once per test run."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from trailden_engine.inventory import Inventory, inventory_archive
from trailden_engine.testing.archives import PERSONA, Built, build_garmin_archive, build_strava_archive


@dataclass(frozen=True)
class Described:
    built: Built
    unpacked: Path
    inventory: Inventory
    text: str
    json_text: str


def describe(root: Path, builder: object, number: int) -> Described:
    folder = root / "run"
    folder.mkdir()
    archive = folder / "export.zip"
    built = builder(archive, PERSONA)  # type: ignore[operator]
    inventory = inventory_archive(archive, folder / "unpacked", number=number)
    return Described(built, folder / "unpacked", inventory, inventory.to_text(), inventory.to_json())


def strava_described(root: Path) -> Described:
    return describe(root, build_strava_archive, 1)


def garmin_described(root: Path) -> Described:
    return describe(root, build_garmin_archive, 2)
