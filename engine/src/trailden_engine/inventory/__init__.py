"""The inventory of an export ZIP: what is in it, without any personal value.

``inventory_archive`` unpacks the ZIP (``trailden_engine.archive``) into a new folder and describes the
result; ``build_inventory`` describes a folder that is already unpacked. The report is plain data with a
text and a JSON rendering (``report.py``); name patterns come from ``masking.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from trailden_engine.archive import DEFAULT_LIMITS, ArchiveError, ArchiveErrorCode, ArchiveLimits, unpack
from trailden_engine.inventory.report import Inventory
from trailden_engine.inventory.scan import build_inventory

__all__ = ["Inventory", "build_inventory", "inventory_archive", "report_paths"]


def inventory_archive(archive: Path, into: Path, *, number: int = 1, limits: ArchiveLimits = DEFAULT_LIMITS,
                      after_unpack: Callable[[], None] | None = None) -> Inventory:
    """Unpack ``archive`` into the new, empty folder ``into`` and describe it. Raises ``ArchiveError``.

    ``after_unpack`` is called once the unpacked tree is in place, before it is described: a caller that wants
    to say "the files were kept" when the description then fails (or the run is stopped) sets a flag there."""
    try:
        size = archive.stat().st_size
    except OSError as exc:
        raise ArchiveError(ArchiveErrorCode.ARCHIVE_UNREADABLE, cause=exc) from exc
    unpacked = unpack(archive, into, limits)
    if after_unpack is not None:
        after_unpack()
    return build_inventory(into, number=number, archive_size=size, unpacked=unpacked, limits=limits)


def report_paths(into: Path) -> tuple[Path, Path]:
    """Where the report is saved: next to the unpacked folder, never inside it."""
    return into.with_name(into.name + ".inventory.txt"), into.with_name(into.name + ".inventory.json")
