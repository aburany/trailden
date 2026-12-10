"""The importers' settle step under test (review of importer part 4a, S1): made-up exports in which a file's
group changes once its second source is noted (``build_settle_exports``); imported with the worker keeping up
(every job run as soon as a file is stored, before the importer writes its origins: how the NAS runs), and
**killed at every point between the importers' steps, then imported again**. The end state must always be the
one both plain imports make.

Since importer part 4b (the same workout twice in one export) two files of one export on one key are one
workout, so the cases of part 4a no longer split anything. What a source noted later still changes, and the
exports hold: **a split** (a chain: a run only Strava's export has, one both have 100 s later, one only
Garmin's has 100 s after that; each export alone joins its two, and once the middle one is known to be in
both, none is joined) and **a join** (a run both exports have and Strava's own second recording of it: when
that one was read first it has a workout of its own, and the two rows are made one). The same gate runs over
the exports of part 4b's own cases (``build_twice_exports``).

The settle step is the job ``merge_store.add_origins`` saves with each new origin, in the origins' own
transaction (review M2). Made-up data only; a comparison of two states shows field names and digests only.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from test_training_merge_exports import CLEAN, differences, state
from training_helpers import queued, run_jobs, run_jobs_with_rereads_lost, run_jobs_with_settles_lost

from trailden_engine.archive import unpack
from trailden_engine.testing.archives import CombinedExports, build_settle_exports, build_twice_exports
from trailden_web.core.models import Athlete
from trailden_web.training import batches, merge, merge_entered, merge_store, recompute, store
from trailden_web.training.importers import garmin, strava
from trailden_web.training.models import Activity, ImportBatch

# Garmin's export: the same bytes, the same file_id in other bytes, a swim, a simple workout both lists hold,
# the three files of the two keys (two workouts since part 4b), the chain's two and the pair's one; Strava's:
# those it shares, its own ride and row, its end of the chain and its second recording of the pair.
WORKOUTS = 8 + 3 + 1
# The contents both exports hold: what the second import notes as its own too.
SHARED = 5


class Killed(BaseException):
    """The import's process is killed here (a BaseException: nothing on its way catches it)."""


@dataclass(frozen=True)
class Settle:
    exports: CombinedExports
    strava_analysis: strava.Analysis
    garmin_analysis: garmin.Analysis

    def run(self, name: str, athlete: Athlete) -> dict[str, int]:
        if name == "strava":
            return strava.import_for_real(athlete, self.strava_analysis)
        return garmin.import_for_real(athlete, self.garmin_analysis)


def _read(exports: CombinedExports, tmp_path: Path) -> Settle:
    unpack(exports.garmin.path, tmp_path / "unpacked-garmin")
    unpack(exports.strava.path, tmp_path / "unpacked-strava")
    return Settle(exports, strava.analyse(tmp_path / "unpacked-strava"),
                  garmin.analyse(tmp_path / "unpacked-garmin"))


@pytest.fixture
def settle(tmp_path: Path) -> Settle:
    return _read(build_settle_exports(tmp_path / "garmin.zip", tmp_path / "strava.zip"), tmp_path)


@pytest.fixture(params=["settle", "twice"])
def either(request: pytest.FixtureRequest, tmp_path: Path) -> Settle:
    """The settle exports, and the exports of the same workout twice in one export (part 4b)."""
    build = build_settle_exports if request.param == "settle" else build_twice_exports
    return _read(build(tmp_path / "garmin.zip", tmp_path / "strava.zip"), tmp_path)


def plain(found: Settle, label: str, first: str = "strava") -> tuple[Athlete, dict[str, dict[str, str]]]:
    """Both imports, one after the other, every job run after each: the end every other way must reach."""
    athlete = Athlete.objects.create(email=f"plain{label}@example.invalid")
    for name in (first, "garmin" if first == "strava" else "strava"):
        found.run(name, athlete)
        run_jobs()
    assert queued() == []
    assert merge_entered.audit(athlete.pk) == CLEAN
    return athlete, state(athlete)


@contextmanager
def worker_keeping_up(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Every queued job is run right after each file is stored, before the importer goes on (its records, its
    origins): what the worker does on the NAS while an import of hundreds of files runs."""
    original = store.store_file

    def storing(*args: Any, **kwargs: Any) -> store.StoreOutcome:
        outcome = original(*args, **kwargs)
        run_jobs()
        return outcome

    with monkeypatch.context() as patch:
        patch.setattr(store, "store_file", storing)
        yield


def other(name: str) -> str:
    return "garmin" if name == "strava" else "strava"


@pytest.mark.django_db
def test_the_settle_exports_hold_what_the_settle_step_is_for(settle: Settle) -> None:
    """Two keys with a content of both exports and another file of one export (one workout each, since part
    4b), a chain whose middle is in both exports (three workouts, counted) and a content of both with
    Strava's second recording of it (one); the rule over the two folders is what both imports store, in
    either order; neither import would be refused."""
    assert strava.refusal(settle.strava_analysis) is None
    assert garmin.refusal(settle.garmin_analysis) is None
    dry = merge.decide([*strava.merge_members(settle.strava_analysis),
                        *garmin.merge_members(settle.garmin_analysis)])
    counted = Counter(item.code for item in dry.counted)
    assert (counted[merge.SAME_SOURCE_CHAIN], counted[merge.FILE_ID_STARTS_DIFFER]) == (1, 0)
    tiers = Counter(group.tier for group in dry.groups)
    assert tiers == Counter({merge.TIER_ALONE: 5, merge.TIER_SAME_BYTES: 2, merge.TIER_SAME_FILE_ID: 3,
                             merge.TIER_SAME_SOURCE_TWICE: 1, merge.TIER_ENTERED_PAIR: 1})
    one, first = plain(settle, "s", "strava")
    two, second = plain(settle, "g", "garmin")
    assert differences(first, second) == []
    for athlete in (one, two):
        assert merge_entered.stored_decision(athlete.pk).summary() == dry.summary()
        assert Activity.objects.of(athlete).count() == len(dry.groups) == WORKOUTS


@pytest.mark.django_db
@pytest.mark.parametrize("first", ["strava", "garmin"])
def test_with_the_worker_keeping_up_both_imports_end_as_the_plain_ones(either: Settle,
                                                                      monkeypatch: pytest.MonkeyPatch,
                                                                      first: str) -> None:
    """A file of the second import is read before that import notes the content it shares with the first: it
    is placed by the rule as it stood (the chain's end joined to its middle; Strava's second recording in a
    workout of its own), and put right by the settle step once the second source is noted (the chain taken
    apart; the two rows made one). Without the settle step the end state differs (a mutation check)."""
    _, want = plain(either, "k")
    athlete = Athlete.objects.create(email=f"keeping{first}@example.invalid")
    with worker_keeping_up(monkeypatch):
        for name in (first, other(first)):
            counts = either.run(name, athlete)
            run_jobs()
    assert counts["files_stored_already_new_to_this_source"] >= 3
    assert queued() == []
    assert merge_entered.audit(athlete.pk) == CLEAN
    assert differences(want, state(athlete)) == []


# The points between the importers' steps (``import_for_real``): its files stored one by one, its records
# (``_keep_records``), its origins with their settle jobs (``merge_store.add_origins``), its entries without a
# file (``_keep_entered`` / ``_keep_simple``).
KILL_POINTS = ["after its first file", "after its files", "after its records", "after its origins",
               "after its entries without a file"]


def install_kill(patch: pytest.MonkeyPatch, name: str, point: str) -> list[bool]:
    """Kill the import ``name`` at ``point``; the list it returns says whether it was reached."""
    module = strava if name == "strava" else garmin
    reached: list[bool] = []

    def wrap(owner: Any, attribute: str, *, before: bool) -> None:
        original: Callable[..., Any] = getattr(owner, attribute)

        def killed(*args: Any, **kwargs: Any) -> Any:
            if before:
                reached.append(True)
                raise Killed
            original(*args, **kwargs)
            reached.append(True)
            raise Killed

        patch.setattr(owner, attribute, killed)

    if point == "after its first file":
        wrap(store, "store_file", before=False)
        # A killed process runs no ``finally``: its batch is never closed (the importer's ``close_batch``).
        closing = batches.close_batch

        def close_unless_killed(athlete: Athlete, batch: ImportBatch) -> ImportBatch:
            return batch if reached else closing(athlete, batch)

        patch.setattr(batches, "close_batch", close_unless_killed)
    elif point == "after its files":
        wrap(module, "_keep_records", before=True)
    elif point == "after its records":
        wrap(module, "_keep_records", before=False)
    elif point == "after its origins":
        wrap(merge_store, "add_origins", before=False)
    else:
        wrap(module, "_keep_entered" if name == "strava" else "_keep_simple", before=False)
    return reached


@pytest.mark.django_db
@pytest.mark.parametrize("point", KILL_POINTS)
def test_an_import_killed_between_its_steps_and_imported_again_ends_as_the_plain_ones(
        either: Settle, monkeypatch: pytest.MonkeyPatch, point: str) -> None:
    """Each import killed at ``point`` (the worker keeping up, and going on after the kill), as the first of
    the two and as the second, in both orders; then the killed one imported again (the documented way back),
    the other one if it had not run yet, and every job run."""
    _, want = plain(either, "k")
    bad: list[str] = []
    for killed in ("strava", "garmin"):
        for killed_first in (True, False):
            athlete = Athlete.objects.create(email=f"k{killed}{int(killed_first)}@example.invalid")
            if not killed_first:
                either.run(other(killed), athlete)
                run_jobs()
            with worker_keeping_up(monkeypatch), monkeypatch.context() as patch:
                reached = install_kill(patch, killed, point)
                with pytest.raises(Killed):
                    either.run(killed, athlete)
            assert reached == [True], (killed, killed_first)
            if point == "after its first file":  # its batch stays open, as a killed import leaves it
                assert ImportBatch.objects.of(athlete).filter(status="storing").count() == 1
            run_jobs()  # the worker goes on
            either.run(killed, athlete)
            if killed_first:
                either.run(other(killed), athlete)
            run_jobs()
            audit = merge_entered.audit(athlete.pk)
            diff = differences(want, state(athlete))
            if queued() or audit != CLEAN or diff:
                bad.append(f"{killed} killed {'first' if killed_first else 'second'}: audit {audit}, "
                           f"differences {diff[:6]}")
    assert not bad, "\n".join(bad)


@pytest.mark.django_db
@pytest.mark.parametrize("first", ["strava", "garmin"])
def test_rereads_lost_by_the_worker_are_put_right_by_a_plain_recompute(settle: Settle,
                                                                       monkeypatch: pytest.MonkeyPatch,
                                                                       first: str) -> None:
    """The settle step splits what the worker joined before the second source was noted; the file that leaves
    is read again by a job. That job lost: a file the engine read is in no workout, the audit says so, and a
    plain ``recompute`` (the one every update runs) puts it right (review M1)."""
    _, want = plain(settle, "r")
    athlete = Athlete.objects.create(email=f"lost{first}@example.invalid")
    with worker_keeping_up(monkeypatch):
        settle.run(first, athlete)
        run_jobs()
        settle.run(other(first), athlete)  # its settle jobs wait: the worker runs them next
    assert run_jobs_with_rereads_lost(monkeypatch) >= 1
    assert merge_entered.audit(athlete.pk)["read_files_in_no_workout"] >= 1
    counts = recompute.recompute_stale(athlete.pk)
    assert counts.retried >= 1
    run_jobs()
    assert merge_entered.audit(athlete.pk) == CLEAN
    assert differences(want, state(athlete)) == []


@pytest.mark.django_db
@pytest.mark.parametrize("first", ["strava", "garmin"])
def test_a_settle_lost_by_the_worker_is_put_right_by_a_plain_recompute(settle: Settle,
                                                                      monkeypatch: pytest.MonkeyPatch,
                                                                      first: str) -> None:
    """The settle job itself lost (the worker killed in it): two files of one export stay in one workout.
    Importing again adds no origin, so no job; a plain ``recompute`` reads a file outside the primary's group,
    whose processing splits the workout."""
    _, want = plain(settle, "l")
    athlete = Athlete.objects.create(email=f"settle{first}@example.invalid")
    with worker_keeping_up(monkeypatch):
        settle.run(first, athlete)
        run_jobs()
        settle.run(other(first), athlete)
    assert run_jobs_with_settles_lost(monkeypatch) == SHARED  # one per content the second export holds too
    # The chain's two files of the second export are still one workout; and when Strava's export came
    # second, its second recording of the pair is still a workout of its own.
    audit = merge_entered.audit(athlete.pk)
    assert (audit["stored_together_against_the_rule"], audit[merge.NEEDS_MERGE]) == (
        1, 1 if first == "garmin" else 0)
    for name in (first, other(first)):
        assert settle.run(name, athlete)["files_stored_already_new_to_this_source"] == 0
    assert queued() == []
    counts = recompute.recompute_stale(athlete.pk)
    assert (counts.retried, counts.failed) == (0, 0)
    run_jobs()
    assert merge_entered.audit(athlete.pk) == CLEAN
    assert differences(want, state(athlete)) == []
