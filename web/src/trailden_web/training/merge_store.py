"""The merge on the stored rows (importer part 4a): the facts ``training.merge`` decides over, read from the
database, and what its answer changes there. The rule itself is ``merge.decide``; nothing here decides.

**Which source a file is**: its ``FileOrigin`` rows (one per connection whose export holds the content),
never ``RawFile.batch`` or ``RawFile.source_id`` (for bytes both exports hold, those are whichever import
came first). ``store.store_file`` writes the origin in the transaction that stores the file and saves its
job, so a job never runs before its file's source is known; an importer adds the origin of a content it
found stored already (``add_origins``), and **the same transaction saves the job that settles that file**
(``settle``: the rule is asked again for its group, now that the file has one more source). So an import
killed right after its origins are written still has its settle step: importing again finds every origin
there and adds none (review of part 4a, M2).

**A reread or a settle that never ran** (the worker killed in its job, the job failed once: Procrastinate
retries nothing) leaves a file the engine read in no workout, a workout whose primary by the rule is not
stored as such, or files stored in one workout that the rule now puts apart (importing again adds no origin,
so no new settle job). ``files_wanting_reading`` finds them all at once (the first two by the same
per-workout rule as ``wants_reading``); the recompute (``recompute.stale_raw_files``, both modes) reads them
again, and ``merge_entered.audit`` counts them (review of part 4a, M1 and S2).

**Files** (``place``, called by ``processing`` with the athlete's lock held, so twins are placed one after
the other): the file's group is every stored file the engine read with the same FIT file_id, and every file
stored in one workout with one of them. The rule is asked for that whole group as it is stored now:

- a file in no workout joins its twin's workout (the same ``Activity`` row), or starts one;
- the rule's primary is the workout's primary: when that is the file in hand, the caller rewrites the same
  row from it (``Placed.write``); when it is another file, that file is read again by a job (``reread``:
  every write of a workout happens in the processing of the file it is written from, under that file's
  lock);
- what is stored in one workout and is not one by the rule (a third file made the key ambiguous, a source
  turned out to hold two of them) is split: the file leaves and a job reads it again into a workout of its
  own. The workout keeps its row, its primary and the athlete's edit;
- two workouts that exist and should be one by the rule are **left as they are** and counted
  (``merge.NEEDS_MERGE``): part 4b. No ``Activity`` is ever deleted here.

Entries without a file, and the whole stored state against the rule: ``merge_entered``.

Nothing here logs a value: ids of rows and counts only.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.db.models import Count
from procrastinate.contrib.django import app
from procrastinate.exceptions import AlreadyEnqueued

from trailden_web.core.models import Athlete
from trailden_web.training import locks, merge
from trailden_web.training.codes import (
    SOURCE_FIELDS,
    TIER_ALONE,
    TIER_SAME_FILE_ID,
    ConnectionKind,
    RawFileStatus,
)
from trailden_web.training.merge import Member
from trailden_web.training.models import ActivitySource, FileOrigin, RawFile, SourceConnection

LOGGER = logging.getLogger("trailden_web.training")

# A file read again because the rule says so: it left a workout and makes its own, or it is its workout's
# primary now (``jobs.reread_raw_file``).
REREAD_TASK = "trailden.reread_raw_file"
# The rule asked again for a file's group, without reading a file (``jobs.settle_raw_file``).
SETTLE_TASK = "trailden.settle_raw_file"
_CHUNK = 1000
PROCESSED = RawFileStatus.PROCESSED.value
FAILED = RawFileStatus.FAILED.value


def _epoch(moment: datetime | None) -> float | None:
    return None if moment is None else moment.timestamp()


# ------------------------------------------------------------------ the facts of stored files


def sources_of(athlete_id: int, raw_file_ids: Iterable[int]) -> dict[int, list[str]]:
    """The connection kinds that hold each file (``FileOrigin``), sorted. A file with no origin row (none is
    stored so since migration 0009) falls back to its batch's connection."""
    ids = sorted(set(raw_file_ids))
    found: dict[int, set[str]] = {pk: set() for pk in ids}
    for start in range(0, len(ids), _CHUNK):
        chunk = ids[start:start + _CHUNK]
        for pk, kind in (FileOrigin.objects.of(athlete_id).filter(raw_file_id__in=chunk)
                         .values_list("raw_file_id", "connection__kind")):
            found[pk].add(kind)
    missing = [pk for pk, kinds in found.items() if not kinds]
    for start in range(0, len(missing), _CHUNK):
        for pk, kind in (RawFile.objects.of(athlete_id).filter(pk__in=missing[start:start + _CHUNK])
                         .values_list("id", "batch__connection__kind")):
            found[pk].add(kind)
    return {pk: sorted(kinds) for pk, kinds in found.items()}


def members_of(athlete_id: int, raw_files: Sequence[RawFile]) -> dict[int, list[Member]]:
    """Each stored file as the rule's members: one per source that holds it. ``ref`` is the row's id."""
    sources = sources_of(athlete_id, (raw.pk for raw in raw_files))
    return {raw.pk: [
        Member(ref=str(raw.pk), source=source, fmt=raw.format, sha256=raw.sha256,
               fit_serial=raw.fit_serial_number, fit_created=_epoch(raw.fit_time_created),
               start=_epoch(raw.read_start), elapsed_s=raw.read_elapsed_s, family=raw.read_family or None,
               distance_m=raw.read_distance_m, read=raw.status == PROCESSED)
        for source in sources[raw.pk]] for raw in raw_files}


def _cluster(raw: RawFile) -> dict[int, RawFile]:
    """The file's group as stored now: the files the engine read with its FIT file_id, and the files stored in
    one workout with any of them."""
    athlete_id = raw.athlete_id
    found = {raw.pk: raw}
    if raw.status == PROCESSED and raw.fit_serial_number and raw.fit_time_created is not None:
        for twin in RawFile.objects.of(athlete_id).filter(
                fit_serial_number=raw.fit_serial_number, fit_time_created=raw.fit_time_created,
                status=PROCESSED).exclude(pk=raw.pk):
            found[twin.pk] = twin
    workouts = set(ActivitySource.objects.of(athlete_id).filter(raw_file_id__in=list(found))
                   .values_list("activity_id", flat=True))
    for link in (ActivitySource.objects.of(athlete_id).filter(activity_id__in=workouts)
                 .exclude(raw_file_id__in=list(found)).select_related("raw_file")):
        found[link.raw_file_id] = link.raw_file
    return found


# ------------------------------------------------------------------ jobs


def _defer(task: str, athlete_id: int, raw_file_id: int) -> None:
    """Save a job for one file, unless one is waiting for it already (Procrastinate's queueing lock). In the
    caller's transaction, except inside a worker job, where it is saved at once: both jobs look at the rows
    again under the athlete's lock, so one that runs early waits, and one whose reason was rolled back finds
    nothing to do."""
    lock = f"{task}:{raw_file_id}"
    if app.job_manager.list_jobs(queueing_lock=lock, status="todo"):
        return
    try:
        with transaction.atomic():
            app.configure_task(task, allow_unknown=False, queueing_lock=lock).defer(
                athlete_id=athlete_id, raw_file_id=raw_file_id)
    except AlreadyEnqueued:
        return


def defer_settle(athlete_id: int, raw_file_id: int) -> None:
    _defer(SETTLE_TASK, athlete_id, raw_file_id)


def defer_reread(athlete_id: int, raw_file_id: int) -> None:
    _defer(REREAD_TASK, athlete_id, raw_file_id)


# ------------------------------------------------------------------ files


@dataclass(frozen=True)
class Placed:
    """Where the file in hand belongs. ``activity_id``: the workout it is in now (None: it starts one of its
    own, which the caller makes, with the file as its primary). ``write``: the file is the workout's primary:
    the caller writes the workout from it. False: the workout is another file's; the caller leaves it."""

    activity_id: int | None
    write: bool


def best_file(members: dict[int, list[Member]], ids: Iterable[int]) -> int | None:
    """The best-ranked file the engine read among these (``merge.best``), by its row's id."""
    found = merge.best(member for pk in ids for member in members[pk])
    return None if found is None else int(found.ref)


def _reconcile(raw: RawFile, *, in_hand: bool) -> Placed:
    """Ask the rule for the file's group as stored now and do what it says (the module's text). ``in_hand``:
    the caller has just read ``raw`` with the engine and stored its facts. The caller holds the athlete's
    lock, in a transaction."""
    athlete_id = raw.athlete_id
    files = _cluster(raw)
    read = sorted(pk for pk, file in files.items() if file.status == PROCESSED)
    members = members_of(athlete_id, [files[pk] for pk in read])
    decision = merge.decide(member for found in members.values() for member in found)
    group_of = {int(ref): group for group in decision.groups for ref in group.refs}
    links = {link.raw_file_id: link
             for link in ActivitySource.objects.of(athlete_id).filter(raw_file_id__in=list(files))}
    reread: set[int] = set()

    def by_workout() -> dict[int, list[ActivitySource]]:
        found: dict[int, list[ActivitySource]] = defaultdict(list)
        for link in sorted(links.values(), key=lambda link: link.raw_file_id):
            found[link.activity_id].append(link)
        return dict(sorted(found.items()))

    # 1. What is stored in one workout and is not one by the rule is split; a file that no longer reads
    #    leaves (the primary only once another file has been read in its place: step 3).
    for attached in by_workout().values():
        readable = [link.raw_file_id for link in attached if link.raw_file_id in group_of]
        if not readable:
            continue  # nothing of this workout reads now (its only file was refused): it stays as it is
        primary = next((link for link in attached if link.primary), None)
        keeper = primary.raw_file_id if primary is not None and primary.raw_file_id in group_of else None
        if keeper is None:
            keeper = best_file(members, readable)
        assert keeper is not None
        for link in attached:
            pk = link.raw_file_id
            if pk in group_of and group_of[pk] is group_of[keeper]:
                continue
            if pk not in group_of and link.primary:
                continue
            link.delete()
            del links[pk]
            if pk in group_of and not (in_hand and pk == raw.pk):
                reread.add(pk)  # read, and in no workout now: it makes its own

    # 2. The file in hand, when it is in no workout: its twin's workout, or one of its own (the caller's).
    if in_hand and raw.pk not in links:
        others = [int(ref) for ref in group_of[raw.pk].refs if int(ref) != raw.pk and int(ref) in links]
        twin = best_file(members, others)
        if twin is not None:
            links[raw.pk] = ActivitySource.objects.create(
                athlete_id=athlete_id, activity_id=links[twin].activity_id, raw_file=raw, fields=[],
                primary=False, tier=TIER_SAME_FILE_ID)

    # 3. Each workout's primary, and why its files are together.
    write = in_hand and raw.pk not in links
    for attached in by_workout().values():
        readable = [link.raw_file_id for link in attached if link.raw_file_id in group_of]
        best = best_file(members, readable)
        if best is None:
            continue
        stored = next((link for link in attached if link.primary), None)
        if in_hand and best == raw.pk:
            write = True
            if stored is not None and stored.raw_file_id != raw.pk:
                if stored.raw_file_id in group_of:
                    stored.primary = False
                    stored.fields = []
                    stored.save(update_fields=["primary", "fields"])
                else:  # the refused primary leaves now: the workout has a file that reads
                    stored.delete()
                    del links[stored.raw_file_id]
                    attached = [link for link in attached if link is not stored]
            mine = links[raw.pk]
            if not mine.primary or mine.fields != list(SOURCE_FIELDS):
                mine.primary = True
                mine.fields = list(SOURCE_FIELDS)
                mine.save(update_fields=["primary", "fields"])
        elif stored is None or stored.raw_file_id != best:
            reread.add(best)  # it is the primary by the rule: its own processing writes the workout
        tier = TIER_SAME_FILE_ID if len(readable) > 1 else TIER_ALONE
        for link in attached:
            if link.tier != tier:
                link.tier = tier
                link.save(update_fields=["tier"])

    apart = sum(1 for group in decision.groups
                if len({links[int(ref)].activity_id for ref in group.refs if int(ref) in links}) > 1)
    if apart:
        LOGGER.info("raw file %s: %s (%s), left as they are", raw.pk, merge.NEEDS_MERGE, apart)
    if in_hand:
        reread.discard(raw.pk)  # it is being read now: never a job that reads it again from its own reading
    for pk in sorted(reread):
        _defer(REREAD_TASK, athlete_id, pk)
    own = links.get(raw.pk) if in_hand else None
    return Placed(own.activity_id if own is not None else None, write)


def place(raw: RawFile) -> Placed:
    """Where the file the caller has just read belongs (its facts and its ``processed`` status are stored).
    The caller holds the athlete's lock, in a transaction."""
    return _reconcile(raw, in_hand=True)


def settle_locked(raw: RawFile) -> None:
    """Ask the rule again for a file's group without reading a file: after it got one more source, or was
    refused by a recompute. The caller holds the athlete's lock, in a transaction."""
    _reconcile(raw, in_hand=False)


def settle(athlete_id: int, raw_file_id: int) -> None:
    """``settle_locked`` in a transaction of its own, under the athlete's lock."""
    with transaction.atomic():
        locks.lock_athlete(athlete_id)
        raw = RawFile.objects.of(athlete_id).filter(pk=raw_file_id).first()
        if raw is not None:
            settle_locked(raw)


def sole_reader(raw: RawFile) -> bool:
    """Whether ``raw`` is in a workout none of whose other files the engine read: a refusal of ``raw`` then
    changes nothing (the workout keeps what it has). The caller holds the athlete's lock."""
    link = ActivitySource.objects.of(raw.athlete_id).filter(raw_file=raw).first()
    if link is None:
        return False
    return not (ActivitySource.objects.of(raw.athlete_id).filter(activity_id=link.activity_id)
                .exclude(raw_file=raw).filter(raw_file__status=PROCESSED).exists())


def wanted_in(members: dict[int, list[Member]], attached: Sequence[RawFile],
              primary_id: int | None) -> int | None:
    """Of one workout's files (``attached``; ``primary_id``: its stored primary): the one a reread has
    something to do for, if any (None: the workout is as the rule says). ``members``: the facts of its files
    the engine read (``members_of``).

    - The best-ranked file the engine read (``merge.best``), when it is not the stored primary: its own
      processing makes it the primary and writes the workout from it.
    - When none of its files reads now and its stored primary is a file the engine refused (it was marked
      failed while another file of the workout still read, and that one was refused too), that primary: its
      own processing puts it back (``processing``): **a workout none of whose files reads keeps what it has,
      with one primary**, whichever of its files was refused first (review of part 4a, C1)."""
    best = best_file(members, (file.pk for file in attached if file.status == PROCESSED))
    if best is not None:
        return None if best == primary_id else best
    primary = next((file for file in attached if file.pk == primary_id), None)
    return primary.pk if primary is not None and primary.status == FAILED else None


def _workout_files(athlete_id: int, activity_id: int) -> tuple[list[RawFile], int | None]:
    links = list(ActivitySource.objects.of(athlete_id).filter(activity_id=activity_id)
                 .select_related("raw_file"))
    return [link.raw_file for link in links], next((link.raw_file_id for link in links if link.primary), None)


def wants_reading(athlete_id: int, raw_file_id: int) -> bool:
    """Whether a reread job has something to do: the file is read and in no workout (it left one: it makes its
    own), or it is the file of its workout ``wanted_in`` names (the primary by the rule and not stored as
    such; or a refused primary of a workout none of whose files reads). Looked at under the athlete's lock, in
    a transaction of its own."""
    with transaction.atomic():
        locks.lock_athlete(athlete_id)
        raw = RawFile.objects.of(athlete_id).filter(pk=raw_file_id).first()
        if raw is None or raw.stored_path is None:
            return False
        link = ActivitySource.objects.of(athlete_id).filter(raw_file=raw).first()
        if link is None:
            return raw.status == PROCESSED
        attached, primary = _workout_files(athlete_id, link.activity_id)
        members = members_of(athlete_id, [file for file in attached if file.status == PROCESSED])
        return wanted_in(members, attached, primary) == raw.pk


def files_wanting_reading(athlete_id: int) -> list[int]:
    """The files whose forced read puts the merge right where a job of it never ran, oldest first. For the
    recompute's list (``recompute.stale_raw_files``, both modes): read without the athlete's lock, as the rest
    of that list; each file's processing looks again under the lock. Only files that have their stored file.

    - Every file ``wants_reading`` holds for (a reread that never ran): each file the engine read that is in
      no workout, and per workout the file ``wanted_in`` names (only workouts with several files, or whose
      primary the engine refused, can have one).
    - A settle that never ran (its job lost: the worker killed in it, or it failed once; importing again adds
      no origin, so no job): a workout whose read files the rule puts in **more than one group**, as stored
      now (a file got one more source and its group changed). The first of its files outside its primary's
      group: its processing (``place``) splits the workout as the settle job would have."""
    files = RawFile.objects.of(athlete_id)
    wanting = set(files.filter(status=PROCESSED, stored_path__isnull=False, source__isnull=True)
                  .values_list("id", flat=True))
    links = ActivitySource.objects.of(athlete_id)
    workouts = set(links.order_by().values("activity_id").annotate(files=Count("id")).filter(files__gt=1)
                   .values_list("activity_id", flat=True))
    workouts |= set(links.filter(primary=True).exclude(raw_file__status=PROCESSED)
                    .values_list("activity_id", flat=True))
    ids = sorted(workouts)
    by_workout: dict[int, list[ActivitySource]] = defaultdict(list)
    for start in range(0, len(ids), _CHUNK):
        for link in links.filter(activity_id__in=ids[start:start + _CHUNK]).select_related("raw_file"):
            by_workout[link.activity_id].append(link)
    # The rule over every file the engine read: a group can reach files of other workouts (the same key).
    members = members_of(athlete_id, list(files.filter(status=PROCESSED).order_by("id")))
    decision = merge.decide(member for found in members.values() for member in found)
    group_of = {int(ref): index for index, group in enumerate(decision.groups) for ref in group.refs}
    for found in by_workout.values():
        primary = next((link.raw_file_id for link in found if link.primary), None)
        stored = {link.raw_file_id: link.raw_file for link in found}
        wanted = wanted_in(members, list(stored.values()), primary)
        read = [pk for pk in sorted(stored) if pk in group_of]
        if wanted is None and len({group_of[pk] for pk in read}) > 1:
            keeper = primary if primary in group_of else best_file(members, read)
            assert keeper is not None
            wanted = next(pk for pk in read if group_of[pk] != group_of[keeper])
        if wanted is not None and stored[wanted].stored_path is not None:
            wanting.add(wanted)
    return sorted(wanting)


def add_origins(athlete: Athlete, kind: ConnectionKind, raw_file_ids: Iterable[int]) -> list[int]:
    """Note that the export of ``kind`` holds these stored files (``FileOrigin``), and save, **in the same
    transaction**, a job per file whose origin is new that asks the rule again for its group (``settle``):
    a process killed right after this commit still has its settle step (review of part 4a, M2). Not under
    the athlete's lock: it needs none (the job takes it), and a worker holds a file's row while it waits for
    that lock (``processing``: ``FOR NO KEY UPDATE``, which a row pointing at the file does not wait for;
    review S3). Returns the files whose origin is new; writes nothing when every one is there."""
    ids = sorted(set(raw_file_ids))
    connection = SourceConnection.objects.of(athlete).filter(kind=kind.value).first()
    have: set[int] = set()
    if connection is not None:
        for start in range(0, len(ids), _CHUNK):
            have.update(FileOrigin.objects.of(athlete).filter(
                connection=connection, raw_file_id__in=ids[start:start + _CHUNK])
                .values_list("raw_file_id", flat=True))
    missing = [pk for pk in ids if pk not in have]
    if not missing:
        return []
    with transaction.atomic():
        connection, _ = SourceConnection.objects.of(athlete).get_or_create(athlete=athlete, kind=kind.value)
        FileOrigin.objects.of(athlete).bulk_create(
            [FileOrigin(athlete=athlete, raw_file_id=pk, connection=connection) for pk in missing],
            ignore_conflicts=True)
        for pk in missing:
            defer_settle(athlete.pk, pk)
    return missing


def note_origin(athlete_id: int, raw_file_id: int, connection_id: int) -> bool:
    """One file's origin, in the caller's transaction (``store.store_file``). True: it is new."""
    _, created = FileOrigin.objects.of(athlete_id).get_or_create(
        athlete_id=athlete_id, raw_file_id=raw_file_id, connection_id=connection_id)
    return created
