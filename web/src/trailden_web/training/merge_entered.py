"""The merge on the stored rows, part two (importer parts 4a and 4b): entries without a file, and the whole
stored state against the rule. (``merge_store`` is the files' part; this one is apart because it needs
``training.entered``, which ``processing`` must not import through ``merge_store``.)

**Entries without a file** (``keep_entered``, called by the importers under the athlete's lock): the rule
(``merge.decide``) is asked over every stored entry with a simple workout and every new entry of the import at
once, so "the only candidate" does not depend on which export came first. What it says is done:

- a new entry joins the simple workout of the entries it is one workout with (``entered.join``): the other
  source's (``entered_pair``) or one of its own list's (the same workout entered twice: ``same_source_twice``,
  part 4b); else it makes its own;
- the workout shows the values of the rule's primary (Garmin's list before Strava's; inside one list the
  rule's fixed order), in either order of the imports: the same row is rewritten when the primary's entry came
  second (``entered.show``). Its name and rating are the readers' rule (Strava's first);
- stored entries the rule no longer puts together (a later export brought a second candidate, or made a
  chain) are taken apart: the better-ranked entry keeps the workout, the others get one of their own back
  from what their lists said (``SourceRecord.entered``);
- two simple workouts that exist and are one by the rule are made one (``merge_store.absorb``: the entries
  of one move to the other, the emptied row is deleted); never when both carry the athlete's edit: those
  are left and counted (``merge.NEEDS_MERGE``).

``stored_decision`` and ``audit``: the rule asked over everything stored, for checking that the stored
workouts are what the rule says.

Nothing here logs a value.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from procrastinate.contrib.django.models import ProcrastinateJob

from trailden_web.training import entered, merge
from trailden_web.training.codes import RawFileStatus
from trailden_web.training.entered import EnteredWorkout
from trailden_web.training.importers.compare import WorkoutSpan
from trailden_web.training.merge import Member
from trailden_web.training.merge_store import absorb, keeper_of, members_of, wanted_in
from trailden_web.training.models import Activity, ActivitySource, RawFile, SourceConnection, SourceRecord

PROCESSED = RawFileStatus.PROCESSED.value
WAITING = RawFileStatus.WAITING.value


@dataclass(frozen=True)
class EnteredItem:
    """An entry of an import that would make a simple workout. ``record``: the connection's entry with this
    id that has neither a file nor a workout (its workout was deleted), if any."""

    source_id: str
    name: str
    workout: EnteredWorkout
    record: SourceRecord | None = None


def entered_member(ref: str, source: str, workout: EnteredWorkout) -> Member:
    """An entry without a file as the rule's member: its start, its time (the elapsed one, else the moving
    one), its family and its distance."""
    return Member(ref=ref, source=source, entered=True, start=workout.start.timestamp(),
                  elapsed_s=workout.elapsed_s or workout.moving_s or 0.0, family=workout.family,
                  distance_m=workout.distance_m)


def file_member(ref: str, source: str, *, fmt: str, sha256: str, read: bool,
                fit_id: tuple[int, float] | None, span: WorkoutSpan | None, samples: int | None) -> Member:
    """A file an import stores, as the rule's member, with the facts the stored row will hold
    (``merge_store.members_of``) once its job has run: the format the loader reads the bytes as
    (``store.identify``, never the file's name); when the engine reads the file, its file_id and its span as
    ``processing`` writes them (a distance that is not a finite number is none); when it refuses it, none of
    them (a refused file's row keeps none). ``samples``: the engine's sample count of the file. For the
    combined dry run of both archives."""
    if not read:
        return Member(ref=ref, source=source, fmt=fmt, sha256=sha256, read=False)
    distance = span.distance_m if span is not None else None
    return Member(ref=ref, source=source, fmt=fmt, sha256=sha256,
                  fit_serial=fit_id[0] if fit_id else None, fit_created=fit_id[1] if fit_id else None,
                  start=span.start if span else None, elapsed_s=span.elapsed_s if span else None,
                  family=span.family if span else None,
                  distance_m=distance if distance is not None and math.isfinite(distance) else None,
                  samples=samples)


def _of_activity(activity: Activity, rating: float | None) -> EnteredWorkout | None:
    """A simple workout's own row as an entry's values: for an entry stored before entries kept theirs."""
    try:
        return EnteredWorkout(start=activity.start_time, family=activity.family, sport=activity.sport,
                              indoor=activity.indoor, elapsed_s=activity.elapsed_s, moving_s=activity.timer_s,
                              distance_m=activity.distance_m, climb_m=activity.ascent_m, rating=rating)
    except ValueError:
        return None


def workout_of(record: SourceRecord) -> EnteredWorkout | None:
    """What an entry's own list said of its simple workout (None: it has none, or nothing that reads)."""
    found = entered.from_stored(record.entered, record.perceived_exertion)
    if found is None and record.activity is not None and not record.activity.has_file:
        found = _of_activity(record.activity, record.perceived_exertion)
    return found


def stored_entered(athlete_id: int) -> tuple[list[Member], dict[str, SourceRecord]]:
    """Every stored entry that has a simple workout, as the rule's members (``ref``: ``r<id>``), and the
    entries by that ref."""
    members: list[Member] = []
    by_ref: dict[str, SourceRecord] = {}
    for record in (SourceRecord.objects.of(athlete_id).filter(activity__isnull=False)
                   .select_related("connection", "activity").order_by("id")):
        workout = workout_of(record)
        if workout is None:
            continue
        ref = f"r{record.pk}"
        by_ref[ref] = record
        members.append(entered_member(ref, record.connection.kind, workout))
    return members, by_ref


def _retier(athlete_id: int, activity_id: int, tier: str) -> None:
    SourceRecord.objects.of(athlete_id).filter(activity_id=activity_id).exclude(tier=tier).update(tier=tier)


@dataclass
class _Placing:
    """An entry that has no workout now: a new one of the import, or a stored one that left its workout."""

    connection: SourceConnection
    source_id: str
    name: str
    workout: EnteredWorkout
    record: SourceRecord | None
    new: bool


def _shows(activity: Activity, workout: EnteredWorkout) -> bool:
    """Whether a simple workout's row holds this entry's values already."""
    return all(getattr(activity, name) == value for name, value in entered.activity_values(workout).items()
               if name != "engine_version")


def keep_entered(connection: SourceConnection, items: Sequence[EnteredItem]) -> Counter[str]:
    """Make the simple workouts of an import's new entries, each joined to the simple workout of the entries
    the rule makes it one workout with (the module's text). Returns counts: ``new`` (a workout of its own),
    ``joined``, ``unpaired`` (a stored entry the rule no longer keeps in its workout: it got its own back),
    ``merged`` (a simple workout that existed, made one with another: its row deleted) and
    ``merge.NEEDS_MERGE`` (workouts that are one by the rule and each carry an edit: left). The caller
    holds the athlete's lock, in a transaction."""
    athlete_id = connection.athlete_id
    counts: Counter[str] = Counter({"new": 0, "joined": 0, "unpaired": 0, "merged": 0, merge.NEEDS_MERGE: 0})
    stored, by_ref = stored_entered(athlete_id)
    fresh = {f"n{index}": item for index, item in enumerate(items)}
    decision = merge.decide([*stored, *(entered_member(ref, connection.kind, item.workout)
                                        for ref, item in fresh.items())])
    group_of = {ref: group for group in decision.groups for ref in group.refs}
    placing = {ref: _Placing(connection, item.source_id, item.name, item.workout, item.record, True)
               for ref, item in fresh.items()}
    changed: set[int] = set()  # workouts whose entries changed: their rows are worked out again

    # 1. Stored entries the rule no longer keeps in one workout: the better-ranked one keeps the workout,
    #    the others leave (and are placed below, like new ones).
    together: dict[int, list[str]] = defaultdict(list)
    for ref, record in by_ref.items():
        if record.activity_id is not None:
            together[record.activity_id].append(ref)
    for activity_id, refs in sorted(together.items()):
        if len(refs) < 2 or len({id(group_of[ref]) for ref in refs}) == 1:
            continue
        keeper = merge.best(member for member in stored if member.ref in refs)
        assert keeper is not None
        for ref in refs:
            record = by_ref[ref]
            workout = workout_of(record)
            if group_of[ref] is group_of[keeper.ref] or workout is None:
                continue
            record.activity = None
            record.save(update_fields=["activity"])
            placing[ref] = _Placing(record.connection, record.source_id, record.name, workout, record, False)
            counts["unpaired"] += 1
        changed.add(activity_id)

    for group in decision.groups:
        if not group.entered:
            continue  # pragma: no cover - only entries without a file are asked about here
        waiting = [ref for ref in group.refs if ref in placing]
        workouts = {by_ref[ref].activity_id for ref in group.refs
                    if ref in by_ref and ref not in placing and by_ref[ref].activity_id is not None}
        # 2. Two simple workouts that exist and are one by the rule are made one, unless both carry an edit.
        if len(workouts) > 1:
            first = by_ref.get(group.primary.ref)
            row = keeper_of(athlete_id, [pk for pk in workouts if pk is not None],
                            first.activity_id if first is not None and group.primary.ref not in placing
                            else None)
            if row is None:
                counts[merge.NEEDS_MERGE] += 1
            else:
                for other in sorted(pk for pk in workouts if pk is not None and pk != row):
                    absorb(athlete_id, row, other)
                    counts["merged"] += 1
                workouts = {row}
                changed.add(row)
        if not waiting and not workouts & changed:
            continue
        # 3. The entries without a workout join the group's workout, or the first of them makes it.
        activity: Activity | None = None
        if workouts:
            # (When edited rows were left apart: the row of the best-ranked stored entry.)
            best = merge.best(member for member in stored if member.ref in group.refs
                              and member.ref not in placing and by_ref[member.ref].activity_id in workouts)
            assert best is not None
            row = by_ref[best.ref].activity_id
            assert row is not None
            activity = Activity.objects.of(athlete_id).get(pk=row)
        for ref in sorted(waiting, key=lambda ref: group.refs.index(ref)):
            item = placing[ref]
            if activity is None:
                activity = entered.create(item.connection, item.source_id, item.name, item.workout,
                                          record=item.record)
                counts["new"] += item.new
            else:
                entered.join(item.connection, item.source_id, item.name, item.workout, activity,
                             group.link_tier, record=item.record)
                counts["joined"] += item.new
        assert activity is not None
        if len(group.refs) == 1 and not workouts:
            continue  # one entry, its workout just made from it: nothing more to work out
        _retier(athlete_id, activity.pk, group.link_tier)
        # The values of the rule's primary show: the same row is rewritten when its entry came later.
        primary = group.primary.ref
        shown = placing[primary].workout if primary in placing else workout_of(by_ref[primary])
        if len(workouts) > 1:
            shown = None  # edited rows left apart: each keeps what it shows
        entered.show(activity, shown if shown is not None and not _shows(activity, shown) else None)
    return counts


# ------------------------------------------------------------------ the stored state against the rule


def stored_decision(athlete_id: int) -> merge.Decision:
    """The rule asked over everything stored for the athlete: every file (by its row's id) and every entry
    with a simple workout (``r<id>``). For part 4b's review list, and for ``audit``."""
    files = list(RawFile.objects.of(athlete_id).order_by("id"))
    members = [member for found in members_of(athlete_id, files).values() for member in found]
    return merge.decide([*members, *stored_entered(athlete_id)[0]])


AUDIT_CODES = (merge.NEEDS_MERGE, "stored_together_against_the_rule", "primary_not_the_rules",
               "workouts_with_files_and_no_primary", "read_files_in_no_workout")


def audit(athlete_id: int) -> dict[str, int]:
    """How the stored workouts differ from what the rule says of the stored records, in counts
    (``AUDIT_CODES``): all 0 once every job has run, but ``merge.NEEDS_MERGE`` (two workouts that exist and
    are one by the rule: part 4b's). ``primary_not_the_rules``: a workout whose file ``merge_store.wanted_in``
    names (its primary by the rule is not stored as such, or none of its files reads and its stored primary
    is a refused one); ``read_files_in_no_workout``: files the engine read that are in no workout (a reread
    that never ran: ``recompute`` reads them again)."""
    files = list(RawFile.objects.of(athlete_id).order_by("id"))
    by_pk = {file.pk: file for file in files}
    members = members_of(athlete_id, files)
    entries, by_ref = stored_entered(athlete_id)
    decision = merge.decide([*(member for found in members.values() for member in found), *entries])
    group_of = {ref: index for index, group in enumerate(decision.groups) for ref in group.refs}
    workout_of_ref: dict[str, int] = {}
    files_of: dict[int, list[int]] = defaultdict(list)
    stored_primary: dict[int, int] = {}
    for link in ActivitySource.objects.of(athlete_id):
        workout_of_ref[str(link.raw_file_id)] = link.activity_id
        files_of[link.activity_id].append(link.raw_file_id)
        if link.primary:
            stored_primary[link.activity_id] = link.raw_file_id
    for ref, record in by_ref.items():
        workout_of_ref[ref] = record.activity_id or 0
    groups_of_workout: dict[int, set[int]] = defaultdict(set)
    workouts_of_group: dict[int, set[int]] = defaultdict(set)
    for ref, workout in workout_of_ref.items():
        if ref in group_of:
            groups_of_workout[workout].add(group_of[ref])
            workouts_of_group[group_of[ref]].add(workout)
    wrong_primary = sum(1 for workout, attached in files_of.items()
                        if wanted_in(members, [by_pk[pk] for pk in attached], stored_primary.get(workout))
                        is not None)
    linked = {pk for attached in files_of.values() for pk in attached}
    in_none = sum(1 for file in files if file.status == PROCESSED and file.pk not in linked)
    return {
        merge.NEEDS_MERGE: sum(1 for workouts in workouts_of_group.values() if len(workouts) > 1),
        "stored_together_against_the_rule": sum(1 for found in groups_of_workout.values() if len(found) > 1),
        "primary_not_the_rules": wrong_primary,
        "workouts_with_files_and_no_primary": len(set(files_of) - set(stored_primary)),
        "read_files_in_no_workout": in_none,
    }


AUDIT_TITLE = ("the merge against the stored workouts (all 0 once no job waits. Above 0 then: a job stopped, "
               "and a plain recompute repairs it. If two_existing_workouts stays above 0 after that, both "
               "workouts carry an edit of yours: they are left for you)")


def audit_lines(athlete_id: int) -> tuple[tuple[str, int], ...]:
    """What the real imports print at their end (importer part 4a; part 4b's real import of both reuses it):
    ``audit`` under its fixed codes, then what still waits for the worker (until nothing does, a file not read
    yet is in no group, and a settle or reread job may still change the counts). Counts only."""
    found = audit(athlete_id)
    waiting = ProcrastinateJob.objects.filter(status__in=["todo", "doing"], args__athlete_id=athlete_id)
    return (*((code, found[code]) for code in AUDIT_CODES),
            ("files waiting to be read", RawFile.objects.of(athlete_id).filter(status=WAITING).count()),
            ("jobs of this athlete waiting for the worker", waiting.count()))


def audit_text(athlete_id: int) -> str:
    """``audit_lines`` as the real imports print them: a blank line, the title, then ``  label: count``."""
    return "\n".join(["", AUDIT_TITLE, *(f"  {label}: {value}" for label, value in audit_lines(athlete_id))])
