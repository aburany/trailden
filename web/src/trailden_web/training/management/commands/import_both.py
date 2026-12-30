"""``trailden-web import_both --strava STRAVA-FOLDER --garmin GARMIN-FOLDER (--dry-run | --import-for-real)``:
both exports together (importer parts 4a and 4b, ``training/importers/both.py``).

The folders are the two exports as ``trailden-engine unpack`` unpacked them (``ops/import.sh both`` does both
steps on the NAS); they are named, so the order can't be mixed up. One of two modes, always named (without
one it is refused):

- ``--dry-run``: prints each export's own dry run (as ``import_strava`` and ``import_garmin --compare`` do),
  then the merge section: the merge's rule over both exports' records as the import would store them, as if
  both went into an empty database. **It writes nothing** (no row, no file).
- ``--import-for-real`` (the deliberate switch; Ákos: both archives go in together): **both exports are
  checked before the first write** (the kinds of the folders, then everything the importers' real paths
  refuse: a changed layout, a list file that didn't read, units the counts don't back; if either would be
  refused, nothing is written), then Strava's export is imported, then Garmin's (``both.import_for_real``).
  It prints each import's counts, and says so when nothing new was written (run again, it writes nothing).
  Then it **waits for the worker**: until no job of the athlete is waiting or running (``--wait-minutes``,
  default 60; a progress line every half minute; it also stops waiting when nothing has moved for ten
  minutes: the worker is not running). At the end (``after_the_jobs``): the files the engine refused and,
  apart, the files whose job failed; how many jobs of the athlete failed since the import began; the merge
  against the stored workouts (``merge_entered.audit_lines``) and the jobs left, running ones whose worker
  is gone counted apart; the stored totals in the dry run's own lines; the repair's command when something
  needs it; and last: **final** when nothing waits any more, else **provisional**, with the command that
  prints it again later (``ops/manage.sh merge_audit``).

The kinds are checked first, before anything is read: the Strava folder must look like Strava's export and
the Garmin folder like Garmin's, else the importers' fixed refusal ("archive #N: this looks like a Garmin
export", ...). ``--strava-number`` and ``--garmin-number`` are the archives' numbers in the inbox list, for
the report; ``--athlete-id`` as for the other two (the real mode needs an athlete).

Nothing it prints names a folder, a file, a workout's name, date, id or type: counts, fixed words, and for
an error a fixed code and a class name.
"""

from __future__ import annotations

import logging
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db.models import Q
from django.db.models.functions import Now
from procrastinate.contrib.django.models import ProcrastinateJob

from trailden_engine.errors import ErrorCode
from trailden_web.core.models import Athlete
from trailden_web.training import merge_entered
from trailden_web.training.codes import RawFileStatus
from trailden_web.training.importers import both, garmin, layout, strava
from trailden_web.training.importers.layout import ExportKind
from trailden_web.training.management.commands.import_strava import _whole_number
from trailden_web.training.models import Activity, RawFile

LOGGER = logging.getLogger("trailden_web.training")
NAME = "import_both"
REAL_SWITCH = "--import-for-real"
AUDIT_COMMAND = "ops/manage.sh merge_audit"
WAIT_MINUTES = 60
POLL_S = 5.0  # how often the queue is looked at
PROGRESS_S = 30.0  # how often a progress line is printed
STALLED_S = 600.0  # nothing moved for this long: the worker is not running

FINAL = "This check is final: no job of this athlete is waiting or running."
PROVISIONAL = ("This check is PROVISIONAL: jobs are still waiting or running, so the numbers above can still "
               f"change. Print it again when the worker is done: {AUDIT_COMMAND}")

# The repair (the final check's fix round): a plain recompute reads again every file still waiting, every file
# whose job failed (internal_error) and every file the merge's rule still wants read (recompute.py,
# ``stale_raw_files``); a second one does nothing. So it is named whenever one of those shows.
REPAIR_COMMAND = f"ops/manage.sh recompute (plain, no --all), wait for the worker, then {AUDIT_COMMAND}"
REPAIR = f"To repair: {REPAIR_COMMAND}"
REPAIR_IF_IT_STAYS = ("If this stays so once nothing moves any more (files still waiting, a count of the "
                      f"merge above 0, or files that failed in a job), repair it: {REPAIR_COMMAND}")
# The stored totals, in the dry run's own lines (its section "the merge: the rule over both exports").
STORED_TITLE = "the stored workouts"
STORED_RULE = "the merge: the rule over the stored workouts"
SO_FAR = ", so far"
# A worker whose last heartbeat is older than this is taken for gone (Procrastinate 3.11 beats every 10 s;
# a worker that starts deletes those silent for 30 s, and its running jobs keep no worker). Print only:
# whether the check is final does not depend on it.
LIVING_WORKER_S = 60


def jobs_left(athlete_id: int) -> int:
    """The athlete's jobs that are waiting or running, in one query (a job that saves another does so before
    it ends, so nothing is missed between the two)."""
    return ProcrastinateJob.objects.filter(status__in=["todo", "doing"], args__athlete_id=athlete_id).count()


def jobs_failed(athlete_id: int) -> int:
    return ProcrastinateJob.objects.filter(status="failed", args__athlete_id=athlete_id).count()


def jobs_by_state(athlete_id: int) -> tuple[int, int, int]:
    """The athlete's jobs not started yet (``todo``), running (``doing``), and of the running ones those with
    no living worker: its worker row is gone, or silent for over ``LIVING_WORKER_S``. Such a job is
    taken up again by the heartbeat of a worker that runs (``lost_jobs``)."""
    jobs = ProcrastinateJob.objects.filter(args__athlete_id=athlete_id)
    running = jobs.filter(status="doing")
    silent = Now() - timedelta(seconds=LIVING_WORKER_S)
    gone = running.filter(Q(worker__isnull=True) | Q(worker__last_heartbeat__lt=silent))
    return jobs.filter(status="todo").count(), running.count(), gone.count()


def after_the_jobs(athlete_id: int, failed_before: int | None) -> str:
    """What follows the worker's work: the files the engine refused and, apart, those whose job failed; the
    athlete's failed jobs; the merge against the stored workouts and the jobs left; the stored totals; the
    repair when something needs it; and whether that is final. ``failed_before``: the failed jobs there were
    before an import began (None: not after an import: every failed job the queue still holds is counted).

    The repair's line (print only; final or provisional is decided as before, by ``jobs_left``): when a file
    still waits, a file's job failed, or a count of the merge is above 0, and no job can still change that (no
    job waits to start and none runs with a living worker): ``REPAIR``. While one still can:
    ``REPAIR_IF_IT_STAYS``. Failed jobs stay in the queue for ever, and lost ones for a while, so they are not
    what asks for it: after the repair the line goes away."""
    failed = jobs_failed(athlete_id)
    failed_files = RawFile.objects.of(athlete_id).filter(status=RawFileStatus.FAILED.value)
    # Exactly the failed files a plain recompute reads again for this engine (recompute.stale_raw_files).
    in_a_job = failed_files.filter(error_code=ErrorCode.INTERNAL.value, stored_path__isnull=False).count()
    refused = failed_files.count() - in_a_job
    lines = ["", "after the worker",
             f"  files the engine refused (stored as failed, in no workout): {refused}",
             f"  files that failed in a job (internal_error: a plain recompute reads them again): {in_a_job}"]
    if failed_before is None:
        lines.append(f"  jobs of this athlete that failed (all the queue still holds): {failed}")
    else:
        since = max(0, failed - failed_before)
        lines.append(f"  jobs of this athlete that failed since this import began: {since}")
        lines.append(f"  jobs of this athlete that had failed before it: {failed_before}")
    # merge_entered.audit_text's lines, asked for once (the counts decide the repair's line too).
    audit = merge_entered.audit_lines(athlete_id)
    lines.extend(["", merge_entered.AUDIT_TITLE, *(f"  {label}: {value}" for label, value in audit)])
    todo, running, gone = jobs_by_state(athlete_id)
    lines.extend([f"  of these jobs, not started yet: {todo}", f"  of these jobs, running: {running}",
                  f"  of the running ones, with no living worker (lost: taken up again soon): {gone}"])
    found = dict(audit)
    damaged = (in_a_job > 0 or found["files waiting to be read"] > 0
               or any(found[code] > 0 for code in merge_entered.AUDIT_CODES))
    stored = Activity.objects.of(athlete_id).count()
    totals = merge_entered.stored_decision(athlete_id).summary()
    final = jobs_left(athlete_id) == 0
    so_far = "" if final else SO_FAR
    lines.extend(["", f"{STORED_TITLE}{so_far}", f"  workouts stored: {stored}",
                  "", f"{STORED_RULE}{so_far}", *(f"  {key}: {value}" for key, value in totals)])
    if damaged:
        moving = todo + running - gone
        lines.extend(["", REPAIR if moving == 0 else REPAIR_IF_IT_STAYS])
    lines.extend(["", FINAL if final else PROVISIONAL])
    return "\n".join(lines)


def athlete_of(command: str, athlete_id: int | None, *, required: bool) -> Athlete | None:
    """The athlete an import is for: the one named, else the only one. Refused with a fixed word."""
    if athlete_id is not None:
        found = Athlete.objects.filter(pk=athlete_id).first()
        if found is None:
            raise CommandError(f"{command}: refused: no_such_athlete")
        return found
    athletes = list(Athlete.objects.order_by("pk")[:2])
    if len(athletes) > 1:
        raise CommandError(f"{command}: refused: athlete_ambiguous (give --athlete-id)")
    if not athletes and required:
        raise CommandError(f"{command}: refused: no_athlete")
    return athletes[0] if athletes else None


class Command(BaseCommand):
    help = ("Both exports together (Strava's and Garmin's, each unpacked by 'trailden-engine unpack'). "
            "--dry-run: each export's own dry run, then the merge; writes nothing. "
            f"{REAL_SWITCH}: checks both, imports Strava's then Garmin's, waits for the worker and prints "
            "the merge's check. Prints counts only.")

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--strava", type=Path, required=True, help="the unpacked Strava export")
        parser.add_argument("--garmin", type=Path, required=True, help="the unpacked Garmin export")
        parser.add_argument("--dry-run", action="store_true",
                            help="write nothing; print counts and codes only")
        parser.add_argument(REAL_SWITCH, action="store_true", dest="real",
                            help="import both exports for real (both are checked before the first write)")
        parser.add_argument("--athlete-id", type=_whole_number, default=None)
        parser.add_argument("--strava-number", type=_whole_number, default=1,
                            help="the Strava archive's number in the report")
        parser.add_argument("--garmin-number", type=_whole_number, default=2,
                            help="the Garmin archive's number in the report")
        parser.add_argument("--wait-minutes", type=_whole_number, default=WAIT_MINUTES,
                            help="how long the real import waits for the worker at most")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            self._handle(options)
        except CommandError:
            raise
        except both.BothRefused as refused:
            raise CommandError(f"{NAME}: refused before anything was written: "
                               f"{', '.join(refused.found)}") from None
        except strava.ImportRefused as refused:
            raise CommandError(f"{NAME}: refused: {refused.code}") from None
        except Exception as exc:  # noqa: BLE001 - the last line of defence: a fixed code and the class name
            # An exception's text can quote a path or a value from the files (a file name holds an e-mail).
            LOGGER.error("import of both failed: %s", type(exc).__name__)
            raise CommandError(f"{NAME}: internal_error ({type(exc).__name__})") from None

    def _handle(self, options: dict[str, Any]) -> None:
        if options["dry_run"] == options["real"]:
            raise CommandError(f"{NAME}: refused: one_mode_is_needed (--dry-run, which writes nothing, or "
                               f"{REAL_SWITCH})")
        strava_number, garmin_number = options["strava_number"], options["garmin_number"]
        # The kinds first: the inbox numbers shift when a ZIP is added, so a wrong number is refused before
        # the long reading (and, in the real mode, before anything is written).
        folders = ((Path(options["strava"]), strava_number, ExportKind.STRAVA, "strava_folder_missing"),
                   (Path(options["garmin"]), garmin_number, ExportKind.GARMIN, "garmin_folder_missing"))
        for folder, number, wanted, missing in folders:
            if folder.is_symlink() or not folder.is_dir():
                raise strava.ImportRefused(missing)
            found = layout.kind_of(folder)
            if found is not wanted:
                raise CommandError(f"{NAME}: refused: {layout.refusal(number, found)}")
        athlete = athlete_of(NAME, options["athlete_id"], required=bool(options["real"]))
        strava_analysis = strava.analyse(folders[0][0])
        garmin_analysis = garmin.analyse(folders[1][0])
        if options["real"]:
            assert athlete is not None  # athlete_of refuses none for the real mode
            self._import(athlete, strava_analysis, garmin_analysis, strava_number, garmin_number,
                         options["wait_minutes"])
            return
        self.stdout.write(both.dry_run_text(
            strava_analysis, garmin_analysis,
            strava_matched=strava.match_stored(athlete.pk, strava_analysis) if athlete is not None else None,
            garmin_matched=garmin.match_stored(athlete.pk, garmin_analysis) if athlete is not None else None,
            strava_number=strava_number, garmin_number=garmin_number))

    def _import(self, athlete: Athlete, strava_analysis: strava.Analysis, garmin_analysis: garmin.Analysis,
                strava_number: int, garmin_number: int, wait_minutes: int) -> None:
        failed_before = jobs_failed(athlete.pk)
        from_strava, from_garmin = both.import_for_real(athlete, strava_analysis, garmin_analysis)
        self.stdout.write(both.real_title(strava_number, garmin_number))
        self.stdout.write("Both exports were checked before the first write: neither is refused.")
        self.stdout.write("")
        self.stdout.write(both.counts_text(f"Strava's export (archive #{strava_number})", from_strava))
        self.stdout.write("")
        self.stdout.write(both.counts_text(f"Garmin's export (archive #{garmin_number})", from_garmin))
        self.stdout.write("")
        if both.wrote_nothing(from_strava, from_garmin):
            self.stdout.write("Nothing new: every file and every entry of both exports was stored already. "
                              "This run wrote nothing.")
        else:
            self.stdout.write("Both exports are stored. The worker reads the files now.")
        self._wait(athlete.pk, wait_minutes * 60.0)
        self.stdout.write(after_the_jobs(athlete.pk, failed_before))

    def _wait(self, athlete_id: int, limit_s: float) -> None:
        """Wait until no job of the athlete is waiting or running: at most ``limit_s``, and not while nothing
        moves (``STALLED_S``). Prints a line now and then, and how it ended."""
        self.stdout.write("")
        began = last_move = next_line = time.monotonic()
        seen: tuple[int, int] | None = None
        while True:
            left = jobs_left(athlete_id)
            waiting = RawFile.objects.of(athlete_id).filter(status=RawFileStatus.WAITING.value).count()
            now = time.monotonic()
            spent = round(now - began)
            if left == 0:
                self.stdout.write(f"waiting for the worker: done after {spent} s (no job of this athlete is "
                                  "waiting or running)")
                return
            if (left, waiting) != seen:
                seen, last_move = (left, waiting), now
            if now - began >= limit_s:
                self.stdout.write(f"waiting for the worker: stopped after {spent} s (the limit): {left} jobs "
                                  "still waiting or running")
                return
            if now - last_move >= STALLED_S:
                self.stdout.write(f"waiting for the worker: stopped after {spent} s: nothing has moved for "
                                  f"{round(STALLED_S / 60)} minutes ({left} jobs waiting or running). Is "
                                  "trailden-worker running? (ops/manage.sh status-report)")
                return
            if now >= next_line:
                self.stdout.write(f"waiting for the worker: {left} jobs waiting or running, {waiting} files "
                                  f"not read yet ({spent} s)")
                self.stdout.flush()
                next_line = now + PROGRESS_S
            time.sleep(POLL_S)
