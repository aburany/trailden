"""Files: an import writes under TRAILDEN_DATA_DIR and nowhere else.

Python's audit hooks see every file the process opens for writing, renames, deletes, makes or chmods. While a
FIT, a GPX and a TCX file are stored and processed, a threshold change recomputes, the recompute command reads
every file again and the sweep runs, each such path must be inside the data folder.
"""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings as django_settings
from django.core.management import call_command
from training_helpers import T0, days, ride, run, run_jobs, store_and_process

from trailden_web.core.models import Athlete
from trailden_web.training import thresholds

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_SEEN: dict[str, Any] = {"active": False, "paths": []}


def _watch(event: str, args: tuple[Any, ...]) -> None:
    if not _SEEN["active"]:
        return
    paths: list[object] = []
    if event == "open":
        path, mode, flags = args
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            isinstance(flags, int) and flags & _WRITE_FLAGS)
        if writing:
            paths.append(path)
    elif event == "os.rename":
        paths.extend(args[:2])
    elif event in ("os.mkdir", "os.remove", "os.rmdir", "os.chmod", "os.truncate", "os.symlink", "os.link",
                   "shutil.rmtree", "shutil.move", "shutil.copyfile"):
        paths.append(args[0])
    for path in paths:
        if isinstance(path, (str, bytes, os.PathLike)):
            _SEEN["paths"].append(os.fsdecode(path))


_installed = False


def _install() -> None:
    global _installed  # an audit hook can't be removed: it is added once per process
    if not _installed:
        sys.addaudithook(_watch)
        _installed = True


@pytest.mark.django_db
def test_an_import_writes_inside_the_data_folder_and_nowhere_else(athlete: Athlete, data_dir: Path) -> None:
    _install()
    thresholds.type_in(athlete, T0 - days(30), {"ride.ftp": 250.0, "run.critical_speed": 3.5})
    files_in = [ride(T0), run(T0 + days(1), fmt="gpx"), run(T0 + days(2), fmt="tcx")]
    _SEEN["active"], _SEEN["paths"] = True, []
    try:
        store_and_process(athlete, *files_in)
        thresholds.type_in(athlete, T0, {"ride.ftp": 260.0})
        run_jobs()
        call_command("recompute", "--all", stdout=io.StringIO())
        call_command("sweep_files", "--minutes", "0", stdout=io.StringIO())
    finally:
        _SEEN["active"] = False
    written = [p for p in _SEEN["paths"] if "__pycache__" not in p]
    assert written, "the hook saw nothing: it is not watching"
    root = str(data_dir.resolve()) + os.sep
    outside = [p for p in written if not (str(Path(p).resolve()) + os.sep).startswith(root)]
    assert outside == []
    assert {Path(p).suffix for p in written} >= {".fit", ".gpx", ".tcx", ".npz", ".tmp"}


def test_the_test_settings_own_data_folder_does_not_exist() -> None:
    """Without the fixture of conftest.py a test could only fail: the folder of the settings is not there."""
    from web_test_settings import TRAILDEN_DATA_DIR

    assert not TRAILDEN_DATA_DIR.exists()
    assert str(django_settings.TRAILDEN_DATA_DIR) != str(TRAILDEN_DATA_DIR)  # the fixture's own folder
