"""Every query is scoped to one athlete: a second athlete's rows never show up, and the database refuses a row
that mixes two athletes."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from training_helpers import T0, days, ride, run, run_jobs, store_all, store_and_process

import trailden_web
from trailden_web.core.models import Athlete
from trailden_web.training import files, jobs, processing, recompute, store, thresholds
from trailden_web.training.models import (
    Achievement,
    Activity,
    ActivityLoad,
    ActivityRoute,
    ActivitySource,
    BestEffort,
    ImportBatch,
    RawFile,
)


def loads(athlete: Athlete) -> dict[int, ActivityLoad]:
    return {row.activity_id: row for row in ActivityLoad.objects.of(athlete)}


@pytest.mark.django_db
def test_a_second_athletes_rows_never_show_up(athlete: Athlete, other_athlete: Athlete) -> None:
    thresholds.type_in(athlete, T0 - days(30), {"ride.ftp": 250.0, "ride.max_hr": 188.0})
    thresholds.type_in(other_athlete, T0 - days(30), {"ride.ftp": 200.0})
    same = [ride(T0, hard_watts=300), ride(T0 + days(2), hard_watts=300)]
    store_and_process(athlete, *same)
    store_and_process(other_athlete, *same, run(T0 + days(3)))
    # The same file for two athletes is two raw files, not a duplicate.
    assert RawFile.objects.of(athlete).count() == 2
    assert RawFile.objects.of(other_athlete).count() == 3
    assert Activity.objects.of(athlete).count() == 2
    assert Activity.objects.of(other_athlete).count() == 3
    # Each athlete's own thresholds: the same ride, different points.
    mine, theirs = sorted(r.picked_points for r in loads(athlete).values()), sorted(
        r.picked_points for r in loads(other_athlete).values() if r.family == "ride")
    assert all(a < b for a, b in zip(mine, theirs, strict=True))
    assert [e.value for e in thresholds.history_of(athlete).entries if e.key == "ride.ftp"] == [250.0]
    assert len(thresholds.stored_curves(athlete)) == 2
    # Suggestions from the athlete's own curves (the other has no max heart rate set: no hard effort is "hard"
    # by heart rate for them; ours is).
    as_of = T0 + days(9)
    assert {s.key for s in thresholds.open_suggestions(athlete, as_of)} >= {"ride.ftp"}

    # A change for one athlete recomputes only that athlete's load.
    theirs_before = loads(other_athlete)
    thresholds.type_in(athlete, T0, {"ride.ftp": 270.0})
    run_jobs()
    assert loads(other_athlete) == theirs_before
    assert all(row.computed_at == theirs_before[a].computed_at for a, row in loads(other_athlete).items())

    # A recompute of one athlete leaves the other alone.
    recompute.recompute_stale(athlete.pk, everything=True)
    assert all(row.computed_at == theirs_before[a].computed_at for a, row in loads(other_athlete).items())

    # The sweep looks at each athlete's own rows: every file of both stays.
    kept = sorted(p for p in files.data_dir().rglob("*") if p.is_file())
    call_command("sweep_files", "--minutes", "0")
    assert sorted(p for p in files.data_dir().rglob("*") if p.is_file()) == kept


@pytest.mark.django_db
def test_a_job_or_a_store_never_reaches_another_athletes_rows(athlete: Athlete,
                                                              other_athlete: Athlete) -> None:
    batch, outcomes = store_all(athlete, ride(T0))
    raw_id = outcomes[0].raw_file_id
    # The other athlete's id with this raw file: nothing is found, nothing is done.
    assert processing.process_raw_file(other_athlete.pk, raw_id) == processing.Outcome("not_found")
    jobs.process_raw_file(athlete_id=other_athlete.pk, raw_file_id=raw_id)
    assert not Activity.objects.exists()
    assert RawFile.objects.get(pk=raw_id).status == "waiting"
    with pytest.raises(ValueError, match="another athlete"):
        store.store_file(other_athlete, run(T0), ImportBatch.objects.of(athlete).get(pk=batch.pk))
    with pytest.raises(TypeError):
        RawFile.objects.of("1")  # type: ignore[arg-type]


def _refused_at_commit(make: object) -> None:
    def write_and_check() -> None:
        with transaction.atomic():
            make()  # type: ignore[operator]
            with connection.cursor() as cursor:  # the keys are checked at the commit: now
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    with pytest.raises(IntegrityError):
        write_and_check()


@pytest.mark.django_db
def test_the_database_refuses_a_row_that_mixes_two_athletes(athlete: Athlete, other_athlete: Athlete) -> None:
    store_and_process(athlete, ride(T0))
    store_and_process(other_athlete, run(T0))
    mine = Activity.objects.of(athlete).get()
    my_raw = RawFile.objects.of(athlete).get()
    their_raw = RawFile.objects.of(other_athlete).get()
    their_batch = ImportBatch.objects.of(other_athlete).get()
    _refused_at_commit(lambda: ActivitySource.objects.create(athlete=athlete, activity=mine,
                                                             raw_file=their_raw))
    _refused_at_commit(lambda: ActivityLoad.objects.filter(activity=mine).update(athlete=other_athlete))
    _refused_at_commit(lambda: RawFile.objects.filter(pk=my_raw.pk).update(batch=their_batch))
    _refused_at_commit(lambda: Activity.objects.filter(pk=mine.pk).update(athlete=other_athlete))
    # The records (step 5c): a best-efforts row and an entry are their activity's athlete's.
    _refused_at_commit(lambda: BestEffort.objects.filter(activity=mine).update(athlete=other_athlete))
    _refused_at_commit(lambda: Achievement.objects.filter(activity=mine).update(athlete=other_athlete))
    # The route line (step 7): its activity's athlete's.
    _refused_at_commit(lambda: ActivityRoute.objects.filter(activity=mine).update(athlete=other_athlete))
    # One raw file per sha256 per athlete, and one load row per activity.
    _refused_at_commit(lambda: RawFile.objects.create(
        athlete=athlete, batch=my_raw.batch, sha256=my_raw.sha256, size_bytes=1, format="fit", gzipped=False))
    _refused_at_commit(lambda: ActivityLoad.objects.create(
        athlete=athlete, activity=mine, family="ride", picked_method="fallback", picked_points=1.0,
        picked_confidence="low", data={}, engine_version="x"))


# --- every query names an athlete (a check of the code itself) ----------------------------------------------

# The only calls that may leave the athlete out: the list of athletes itself, and the Athlete table.
# (``switched_on``: whose Garmin sync is on, for the worker's job and the status page. An id, no more.
# ``due``: whose weights the worker fetches now; ``status``: the status page's one line about Withings;
# ``sealing.py`` ``athletes_in_the_clear`` is not found here (its tables are given to it): ids, no more.
# ``sleep.py`` ``forget_strays``: who has nights at all: ids, no more.
# ``longest_due``: since when the answers of the page "Progress" are due, for the status page: a moment.)
UNSCOPED_ALLOWED = {("recompute.py", "athletes_with_data"), ("garmin_sync_state.py", "switched_on"),
                    ("withings_sync.py", "due"), ("withings_state.py", "status"),
                    ("sleep.py", "forget_strays"), ("progress.py", "longest_due")}
# Tables that belong to no athlete (the athletes themselves, the worker's heartbeat, Procrastinate's jobs).
NOT_AN_ATHLETES = {"Athlete", "WorkerHeartbeat", "ProcrastinateJob"}


def _model_calls(tree: ast.AST) -> list[tuple[ast.Call, str, str]]:
    """Every ``<Model>.objects.<method>(...)`` call: (call, model name, method)."""
    found = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Attribute) and node.func.value.attr == "objects"
                and isinstance(node.func.value.value, ast.Name)):
            found.append((node, node.func.value.value.id, node.func.attr))
    return found


def _sources() -> list[Path]:
    """Every module of the web app (review M6: API code is outside the training app), but migrations and the
    model definitions."""
    root = Path(trailden_web.__file__).parent
    return sorted(p for p in root.rglob("*.py") if "migrations" not in p.parts and p.name != "models.py")


def test_every_query_of_the_web_app_names_one_athlete() -> None:
    from django.apps import apps

    owned = {model.__name__ for model in apps.get_models()
             if any(f.name == "athlete" for f in model._meta.get_fields())}
    sources = _sources()
    assert {p.parent.name for p in sources} >= {"trailden_web", "training", "api", "commands"}
    unscoped = []
    for path in sources:
        tree = ast.parse(path.read_text())
        owners = {id(inner): fn.name for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)
                  for inner in ast.walk(fn)}
        for call, model, method in _model_calls(tree):
            keywords = {k.arg for k in call.keywords}
            if model in NOT_AN_ATHLETES:
                assert model not in owned, model
                continue
            if model not in owned:
                unscoped.append(f"{path.name}:{call.lineno} {model}: a table without an athlete field")
                continue
            if method == "of" or keywords & {"athlete", "athlete_id"}:
                continue
            if (path.name, owners.get(id(call), "")) in UNSCOPED_ALLOWED:
                continue
            unscoped.append(f"{path.name}:{call.lineno} {model}.objects.{method}")
    assert unscoped == []
