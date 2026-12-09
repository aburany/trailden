"""Which export an unpacked folder looks like: Garmin's, Strava's, or neither (importer part 3).

The inbox numbers archives by file name, so they shift when a ZIP is added: today Garmin's export is #1 and
Strava's #2, tomorrow they may not be. Each importer checks the kind before it reads anything, and refuses the
wrong one with a fixed sentence (``refusal``). ``ops/import.sh`` makes the same check right after unpacking
(the same rule, in the shell), so a wrong number fails before a second archive is unpacked.

- **Garmin**: a ``DI_CONNECT`` folder with an uploaded-files folder (``DI-Connect-*Uploaded-Files``) and at
  least one ``DI-Connect-Fitness/*_summarizedActivities.json``.
- **Strava**: an ``activities.csv`` at the top.
- Garmin's marks win when a folder has both; neither: neither.

Only fixed names are looked for; nothing found is ever printed (a file name of the export holds an e-mail
address). Links are not followed.
"""

from __future__ import annotations

import os
from enum import StrEnum
from pathlib import Path

DI_CONNECT = "DI_CONNECT"
FITNESS = "DI-Connect-Fitness"
LIST_SUFFIX = "_summarizedActivities.json"
UPLOADED_PREFIX = "DI-Connect-"
UPLOADED_SUFFIX = "Uploaded-Files"
STRAVA_CSV = "activities.csv"


class ExportKind(StrEnum):
    GARMIN = "garmin"
    STRAVA = "strava"
    NEITHER = "neither"


# What a refusal says: these sentences and nothing else (the brief of importer part 3).
_LOOKS_LIKE = {
    ExportKind.GARMIN: "this looks like a Garmin export",
    ExportKind.STRAVA: "this looks like a Strava export",
    ExportKind.NEITHER: "this looks like neither a Garmin nor a Strava export",
}
REFUSED_CODE = "wrong_export"


def _entries(folder: Path) -> list[os.DirEntry[str]]:
    try:
        if folder.is_symlink() or not folder.is_dir():
            return []
        with os.scandir(folder) as found:
            return list(found)
    except OSError:
        return []


def is_uploaded_folder(name: str) -> bool:
    return name.startswith(UPLOADED_PREFIX) and name.endswith(UPLOADED_SUFFIX)


def kind_of(folder: Path) -> ExportKind:
    """The kind of export the unpacked ``folder`` looks like (the module's rule)."""
    root = folder / DI_CONNECT
    top = _entries(root)
    uploaded = any(entry.is_dir(follow_symlinks=False) and is_uploaded_folder(entry.name) for entry in top)
    listed = any(entry.is_file(follow_symlinks=False) and entry.name.endswith(LIST_SUFFIX)
                 for entry in _entries(root / FITNESS))
    if uploaded and listed:
        return ExportKind.GARMIN
    csv = folder / STRAVA_CSV
    if not csv.is_symlink() and csv.is_file():
        return ExportKind.STRAVA
    return ExportKind.NEITHER


def refusal(number: int, kind: ExportKind) -> str:
    """The fixed refusal of archive ``number`` that looks like ``kind``."""
    return f"{REFUSED_CODE}: archive #{number}: {_LOOKS_LIKE[kind]}"
