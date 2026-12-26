"""``trailden-web sweep_files``: delete stored files that no row refers to.

A transaction that rolls back deletes the file it wrote at once. A process killed between writing a file and
committing its row can leave one behind: this finds and deletes those. Files younger than ``--minutes``
(default 60) are left alone. A file that is being stored or read at this moment is safe with any
``--minutes``: each file is looked at again under its own lock, which its writer holds until its row is saved
(``files.sweep``). Prints a count only.

The streams file of a workout's **former primary** (the merge, importer part 4a: Garmin's copy took over from
Strava's) is such a file too: the workout's ``streams_path`` is the new primary's, no row names the old one,
and it is deleted here. Should that file become the primary again, its processing writes its streams again.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from trailden_web.training import files
from trailden_web.training.models import Activity, RawFile


def referenced(athlete_id: int) -> set[str]:
    """Every path the database knows for one athlete: raw files and streams (a workout without a file has
    none)."""
    raw = RawFile.objects.of(athlete_id).exclude(stored_path=None).values_list("stored_path", flat=True)
    streams = Activity.objects.of(athlete_id).filter(has_file=True).values_list("streams_path", flat=True)
    return {path for path in raw if path is not None} | set(streams)


def named(athlete_id: int, relative: str) -> bool:
    """Does a row name this one path (now)?"""
    return (RawFile.objects.of(athlete_id).filter(stored_path=relative).exists()
            or Activity.objects.of(athlete_id).filter(has_file=True, streams_path=relative).exists())


class Command(BaseCommand):
    help = "Delete stored files no row refers to (older than --minutes, default 60). Prints a count only."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--minutes", type=int, default=60)

    def handle(self, *args: Any, **options: Any) -> None:
        minutes = max(0, int(options["minutes"]))
        removed = files.sweep(referenced, named, timedelta(minutes=minutes))
        self.stdout.write(f"files deleted: {removed}")
