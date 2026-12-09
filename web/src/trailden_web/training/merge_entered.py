"""The merge on the stored rows, part two (importer part 4a): entries without a file, and the whole stored
state against the rule. (``merge_store`` is the files' part; this one is apart because it needs
``training.entered``, which ``processing`` must not import through ``merge_store``.)

**Entries without a file** (``keep_entered``, called by the importers under the athlete's lock): the rule
(``merge.decide``) is asked over every stored entry with a simple workout and every new entry of the import at
once, so "the only candidate" does not depend on which export came first. A new entry joins the other
source's simple workout (``entered.join``: one workout, Garmin's list values shown in either order, the same
row rewritten when Garmin's entry comes second; Strava's name and rating by the readers' rule) or makes its
own. A stored pair the rule no longer pairs (a later export brought a second candidate) is taken apart again:
the better-ranked entry keeps the workout, the other gets its own back from what its list said
(``SourceRecord.entered``). Two simple workouts that exist and are a pair by the rule are left and counted
(``merge.NEEDS_MERGE``: part 4b).

``stored_decision`` and ``audit``: the rule asked over everything stored, for part 4b's review list and for
checking that the stored workouts are what the rule says.

Nothing here logs a value.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from procrastinate.contrib.django.models import ProcrastinateJob

from trailden_web.training import entered, merge
from trailden_web.training.codes import TIER_ALONE, TIER_ENTERED_PAIR, RawFileStatus
from trailden_web.training.entered import EnteredWorkout
from trailden_web.training.importers.compare import WorkoutSpan
from trailden_web.training.merge import Member
from trailden_web.training.merge_store import members_of, wanted_in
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
                fit_id: tuple[int, float] | None, span: WorkoutSpan | None) -> Member:
    """A file an import stores, as the rule's member, with the facts the stored row will hold
    (``merge_store.members_of``) once its job has run: the format the loader reads the bytes as
    (``store.identify``, never the file's name); when the engine reads the file, its file_id and its span as
    ``processing`` writes them (a distance that is not a finite number is none); when it refuses it, none of
    them (a refused file's row keeps none). For the combined dry run of both archives."""
    if not read:
        return Member(ref=ref, source=source, fmt=fmt, sha256=sha256, read=False)
    distance = span.distance_m if span is not None else None
    return Member(ref=ref, source=source, fmt=fmt, sha256=sha256,
                  fit_serial=fit_id[0] if fit_id else None, fit_created=fit_id[1] if fit_id else None,
                  start=span.start if span else None, elapsed_s=span.elapsed_s if span else None,
                  family=span.family if span else None,
                  distance_m=distance if distance is not None and math.isfinite(distance) else None)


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


def keep_entered(connection: SourceConnection, items: Sequence[EnteredItem]) -> Counter[str]:
    """Make the simple workouts of an import's new entries, each joined to the other source's simple workout
    when the rule pairs them (the module's text). Returns counts: ``new`` (a workout of its own), ``joined``,
    ``unpaired`` (a stored pair the rule no longer pairs: the worse-ranked entry got its own workout back) and
    ``merge.NEEDS_MERGE`` (two stored workouts the rule pairs: left). The caller holds the athlete's lock, in
    a transaction."""
    athlete_id = connection.athlete_id
    counts: Counter[str] = Counter({"new": 0, "joined": 0, "unpaired": 0, merge.NEEDS_MERGE: 0})
    stored, by_ref = stored_entered(athlete_id)
    fresh = {f"n{index}": item for index, item in enumerate(items)}
    decision = merge.decide([*stored, *(entered_member(ref, connection.kind, item.workout)
                                        for ref, item in fresh.items())])
    group_of = {ref: group for group in decision.groups for ref in group.refs}

    # A stored pair the rule no longer pairs (a new entry is a second candidate): the better-ranked entry
    # keeps the workout, the other gets one of its own from what its list said.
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
            if ref == keeper.ref or workout is None:
                continue
            record.activity = None
            record.save(update_fields=["activity"])
            entered.create(record.connection, record.source_id, record.name, workout, record=record)
            counts["unpaired"] += 1
        _retier(athlete_id, activity_id, TIER_ALONE)
        entered.show(Activity.objects.of(athlete_id).get(pk=activity_id))

    for ref, item in fresh.items():
        group = group_of[ref]
        partner = next((by_ref[other] for other in group.refs if other in by_ref), None)
        if group.tier != TIER_ENTERED_PAIR or partner is None or partner.activity is None:
            entered.create(connection, item.source_id, item.name, item.workout, record=item.record)
            counts["new"] += 1
            continue
        activity = partner.activity
        entered.join(connection, item.source_id, item.name, item.workout, activity, TIER_ENTERED_PAIR,
                     record=item.record)
        _retier(athlete_id, activity.pk, TIER_ENTERED_PAIR)
        # The better-ranked source's values show: the same row is rewritten when its entry came second.
        entered.show(activity, item.workout if group.primary.ref == ref else None)
        counts["joined"] += 1

    for group in decision.groups:
        workouts = {by_ref[ref].activity_id for ref in group.refs if ref in by_ref}
        if len(workouts) > 1:
            counts[merge.NEEDS_MERGE] += 1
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


AUDIT_TITLE = "the merge against the stored workouts (all 0 once no job waits, but two_existing_workouts)"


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
