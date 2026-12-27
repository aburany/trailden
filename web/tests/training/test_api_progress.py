"""``GET progress`` and Home's lines of it: what the page says is what the engine says of the same rows,
"can't say" and "too few" included; no word where the ranges aren't shown to fit; nothing while files are
read; whose it is; how much it asks the database. Then ``progress_check``: its counts, and nothing private in
it. Every value is made up."""

from __future__ import annotations

import io
import json
import logging
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from api_helpers import ApiClient
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from procrastinate.contrib.django.models import ProcrastinateJob
from test_api_home import body
from test_training_progress import METER, SERIAL, as_of_an_older_release, climb, power_ride, swim
from training_helpers import T0, days, plant_markers, store_and_process, without_row_ids

from trailden_engine.progress import (
    ActivityMarkers,
    SportAnswer,
    backtest,
    follow,
    reason_en,
    too_few,
    too_few_en,
    verdict_en,
    why_not_en,
)
from trailden_engine.testing.lives import make_life
from trailden_engine.version import ENGINE_VERSION
from trailden_web import clock
from trailden_web.core.models import Athlete
from trailden_web.report import Problem, problems, report_fields
from trailden_web.status import collect_status
from trailden_web.training import jobs, processing, progress, recompute
from trailden_web.training.models import (
    Activity,
    ActivityProgress,
    ProgressAnswers,
    RawFile,
    SourceRecord,
)

NOW = datetime(2026, 12, 31, 9, tzinfo=UTC)
MONDAY = datetime(2026, 12, 28, tzinfo=ZoneInfo("Europe/Budapest"))
Clock = Callable[[datetime], None]
UNCHECKED = "The range can't be checked on so few yet."
MISSED = "Your past workouts often fell outside the range. The true one is wider than drawn."


@pytest.fixture(scope="module")
def life() -> list[ActivityMarkers]:
    """Swims 6 % faster and rides 8 % better since early 2025, a few runs long ago."""
    return make_life("his_better", 3).markers


@pytest.fixture
def planted(owner: Athlete, life: list[ActivityMarkers], clock_at: Clock) -> list[int]:
    clock_at(NOW)
    ids = plant_markers(owner, life)
    assert progress.refresh(owner.pk)
    return ids


def fits(athlete: Athlete, family: str, ok: bool, *doubts: str) -> None:
    """Say of a sport's ranges that they fit, or why they don't, and make Home's lines anew."""
    row = ProgressAnswers.objects.of(athlete).get()
    for sport in row.data["sports"]:
        if sport["answer"]["family"] == family:
            sport["ranges_fit"], sport["doubts"] = ok, list(doubts)
    row.save()


@pytest.mark.django_db
def test_the_page_says_what_the_engine_says(api: ApiClient, planted: list[int],
                                            life: list[ActivityMarkers]) -> None:
    found = body(api.get("progress"))
    assert (found["files"], found["files_left"], found["state"], found["as_of"]) == (
        "read", 0, "current", "2026-12-28")
    before = [m for m in life if m.start < MONDAY]
    followed, report = follow(before), {c.family: c for c in backtest(before).sports}
    by_start = {(m.family, m.start): pk for m, pk in zip(life, planted, strict=True)}
    assert [s["sport"] for s in found["sports"]] == ["swim", "ride", "walk_hike"]
    words, links, silent = 0, 0, 0
    for sport in found["sports"]:
        answer: SportAnswer = followed.answer(sport["sport"], MONDAY)
        assert answer.level is not None
        assert sport["notes"] == [reason_en(note) for note in answer.notes]
        assert sport["notes"]
        count = len(sport["line"]["days"])
        assert count > 100
        line = followed.line(sport["sport"], MONDAY, [answer.level.now - days(14 * n)
                                                      for n in reversed(range(count))], as_years=True)
        told = [None if p.change is None else round(p.change, 2) for p in line]
        assert sport["line"]["changes"] == told
        for name in ("lows", "highs"):
            want = [getattr(p, name[:-1]) for p in line]
            assert sport["line"][name] == [None if v is None else round(v, 2) for v in want]
        assert sport["line"]["days"][-1] == sport["told_for"]
        if not report[sport["sport"]].ranges_fit:
            silent += 1
            assert (sport["comparisons"], sport["has_word"]) == ([], False)
            assert sport["no_words"] in (UNCHECKED, MISSED)
            continue
        assert sport["no_words"] is None
        assert len(sport["comparisons"]) == len(answer.comparisons)
        said: set[str | None] = set()
        for shown, asked in zip(sport["comparisons"], answer.comparisons, strict=True):
            assert (shown["against"], shown["words"]) == (asked.against, verdict_en(asked))
            why = None if asked.why_not is None else why_not_en(asked.why_not)
            assert shown["why_not"] == (why if why is None or why not in said else "For the same reason.")
            said.add(why)
            assert shown["has_word"] is (asked.why_not is None)
            assert shown["change"] == (None if asked.change is None else round(asked.change, 2))
            assert [r["text"] for r in shown["reasons"]] == [reason_en(r) for r in asked.reasons]
            words += shown["has_word"]
            for told_why, reason in zip(shown["reasons"], asked.reasons, strict=True):
                if reason.code == "workout":
                    links += 1
                    start = datetime.fromisoformat(str(reason.values["start"]))
                    assert told_why["workout_id"] == by_start[(sport["sport"], start)]
                    assert told_why["day"] == start.astimezone(MONDAY.tzinfo).date().isoformat()
                else:
                    assert (told_why["workout_id"], told_why["day"]) == (None, None)
    assert words >= 1  # the life was picked to have a word, a link and a sport without
    assert links >= 3
    swims = found["sports"][0]
    assert swims["pace"] is True
    assert swims["measured"] == "Your pace in a 25 m pool, front crawl."
    assert 60 < swims["pace_s_per_100m"] < 240
    assert found["sports"][1]["pace_s_per_100m"] is None
    assert {t["sport"]: t["text"] for t in found["too_few"]} == {
        f: too_few_en(f, too_few(before, f)) for f in ("run",) if any(m.family == f for m in before)}


@pytest.mark.django_db
def test_no_word_where_the_ranges_are_not_shown_to_fit(api: ApiClient, owner: Athlete, planted: list[int]
                                                       ) -> None:
    few, cant = "Too few {} to say {} yet.", "Can't say {}."
    for doubts, why, headline in ((("too_little",), UNCHECKED, few), (("next_missed",), MISSED, cant),
                                  (("few_missed",), MISSED, cant)):
        for sport in ("swim", "ride", "walk_hike"):
            fits(owner, sport, False, *doubts)
        swims, rides, hikes = body(api.get("progress"))["sports"]
        for found in (swims, rides, hikes):
            assert (found["no_words"], found["comparisons"], found["has_word"]) == (why, [], False)
            assert found["line"]["days"]  # the line stays
        # His other swims were in another pool, his other rides without a power meter.
        assert swims["headline"] == (headline.format("swims in this pool", "faster or slower")
                                     if headline is few else headline.format("faster or slower"))
        assert rides["headline"] == (headline.format("rides with a power meter", "better or worse")
                                     if headline is few else headline.format("better or worse"))
        # Hikes are never said to be better or worse, however many there are.
        assert hikes["headline"] == "How you walk uphill, over time."


@pytest.mark.django_db
def test_too_few_swims_in_this_pool_are_not_called_too_few_swims(
        api: ApiClient, owner: Athlete, life: list[ActivityMarkers], clock_at: Clock) -> None:
    """Another pool for some months: hundreds of swims, and too few of them to check the range on (T5)."""
    clock_at(NOW)
    since = NOW - timedelta(days=190)
    plant_markers(owner, [m if m.family != "swim" or m.start < since else replace(
        m, markers=tuple(replace(one, group="33.33|freestyle") for one in m.markers)) for m in life])
    assert progress.refresh(owner.pk)
    swims = body(api.get("progress"))["sports"][0]
    assert swims["headline"] == "Too few swims in this pool to say faster or slower yet."
    assert swims["measured"].startswith("Your pace in a 33.33 m pool")


@pytest.mark.django_db
def test_a_sport_that_never_gets_a_word_says_what_its_line_is(api: ApiClient, owner: Athlete,
                                                              planted: list[int]) -> None:
    fits(owner, "walk_hike", True)
    hikes = body(api.get("progress"))["sports"][2]
    assert (hikes["headline"], hikes["no_words"], hikes["comparisons"]) == (
        "How you walk uphill, over time.", None, [])
    assert hikes["notes"][-1].startswith("Better or worse is not said here: ")


@pytest.mark.django_db
def test_a_reason_that_holds_twice_is_said_once(api: ApiClient, owner: Athlete, planted: list[int]) -> None:
    fits(owner, "ride", True)
    row = ProgressAnswers.objects.of(owner).get()
    rides = row.data["sports"][1]["answer"]["comparisons"]
    assert len(rides) >= 2
    for one in rides:
        one["verdict"], one["why_not"] = "cant_say", "wide_sensor"
    row.save()
    shown = [c["why_not"] for c in body(api.get("progress"))["sports"][1]["comparisons"]]
    assert shown == [why_not_en("wide_sensor")] + ["For the same reason."] * (len(rides) - 1)


def test_home_has_no_word_of_a_sport_whose_ranges_do_not_fit(life: list[ActivityMarkers]) -> None:
    before = [m for m in life if m.start < MONDAY]
    report = backtest(before)
    assert progress.work_out(before, MONDAY, report)["home"]
    missed = replace(report, sports=tuple(
        replace(c, few_held=0, ranges_fit=False, doubts=("few_missed",)) for c in report.sports))
    assert progress.work_out(before, MONDAY, missed)["home"] == []


@pytest.mark.django_db
def test_home_names_the_sports_with_a_word_as_the_page_does(api: ApiClient, owner: Athlete,
                                                             planted: list[int], clock_at: Clock) -> None:
    page = body(api.get("progress"))
    lines = body(api.get("home"))["progress"]
    assert lines == [{"sport": s["sport"], "words": s["headline"]} for s in page["sports"] if s["has_word"]]
    assert lines  # the life has a word
    clock_at(MONDAY + timedelta(days=14))  # the worker made nothing new for two weeks
    assert body(api.get("home"))["progress"] == []
    clock_at(NOW)
    ActivityProgress.objects.filter(activity_id=planted[-1]).delete()  # a file is still to be read
    assert body(api.get("home"))["progress"] == []


@pytest.mark.django_db
def test_nothing_is_said_while_files_are_read(api: ApiClient, owner: Athlete, other_athlete: Athlete,
                                              planted: list[int]) -> None:
    ActivityProgress.objects.filter(activity_id__in=planted[-3:]).delete()
    found = body(api.get("progress"))
    assert found == {"files": "unread", "files_left": 3, "state": "waiting", "failing": False,
                     "as_of": None, "sports": [], "too_few": []}
    jobs.app.configure_task("trailden.recompute").defer(athlete_id=other_athlete.pk)
    assert body(api.get("progress"))["files"] == "unread"  # another athlete's
    jobs.app.configure_task("trailden.recompute").defer(athlete_id=owner.pk)
    assert body(api.get("progress"))["files"] == "reading"
    ProcrastinateJob.objects.all().delete()
    jobs.app.configure_task("trailden.read_old_files").defer(athlete_id=owner.pk)
    assert body(api.get("progress"))["files"] == "reading"


@pytest.mark.django_db
def test_answers_of_before_a_change_are_shown_and_said_to_change(api: ApiClient, owner: Athlete,
                                                                 planted: list[int], clock_at: Clock
                                                                 ) -> None:
    processing.set_not_training(owner.pk, planted[-1], True)
    found = body(api.get("progress"))
    assert (found["state"], len(found["sports"])) == ("updating", 3)
    assert progress.refresh(owner.pk)
    assert body(api.get("progress"))["state"] == "current"
    clock_at(NOW + timedelta(days=4))  # a new Monday
    found = body(api.get("progress"))
    assert (found["state"], found["as_of"]) == ("new_week", "2026-12-28")
    processing.set_not_training(owner.pk, planted[-2], True)
    assert body(api.get("progress"))["state"] == "updating"  # and something did change
    # Made with other settings or another engine: nothing of it is shown.
    ProgressAnswers.objects.of(owner).update(made_with="another")
    found = body(api.get("progress"))
    assert (found["state"], found["sports"], found["as_of"]) == ("waiting", [], None)
    assert body(api.get("home"))["progress"] == []


@pytest.mark.django_db
def test_a_reason_loses_its_link_with_its_workout(api: ApiClient, owner: Athlete, other_athlete: Athlete,
                                                  planted: list[int], life: list[ActivityMarkers]) -> None:
    plant_markers(other_athlete, life)  # the same workouts of another athlete: never linked

    def reasons() -> list[dict[str, Any]]:
        return [r for s in body(api.get("progress"))["sports"] for c in s["comparisons"]
                for r in c["reasons"]]

    before = reasons()
    linked = [r["workout_id"] for r in before if r["workout_id"] is not None]
    processing.set_not_training(owner.pk, linked[0], True)
    Activity.objects.filter(pk=linked[1]).delete()
    after = reasons()
    assert [r["text"] for r in after] == [r["text"] for r in before]
    assert {r["workout_id"] for r in after} == {None, *linked} - set(linked[:2])


@pytest.mark.django_db
def test_every_athlete_sees_their_own(api: ApiClient, owner: Athlete, other_athlete: Athlete,
                                      life: list[ActivityMarkers], clock_at: Clock) -> None:
    clock_at(NOW)
    plant_markers(other_athlete, life)
    progress.refresh(other_athlete.pk)
    nothing = {"files": "read", "files_left": 0, "state": "current", "failing": False, "as_of": None,
               "sports": [], "too_few": []}
    assert body(api.get("progress")) == nothing
    progress.refresh(owner.pk)
    assert body(api.get("progress")) == nothing | {"as_of": "2026-12-28"}
    assert body(api.get("home"))["progress"] == []


@pytest.mark.django_db
def test_the_page_asks_the_same_few_queries_for_a_long_history(api: ApiClient, owner: Athlete,
                                                               life: list[ActivityMarkers],
                                                               clock_at: Clock) -> None:
    clock_at(NOW)

    def asked() -> int:
        progress.refresh(owner.pk)
        with CaptureQueriesContext(connection) as queries:
            body(api.get("progress"))
        return len(queries.captured_queries)

    api.token()
    recent = [m for m in life if m.start > MONDAY - days(700)]
    plant_markers(owner, recent)
    few = asked()
    plant_markers(owner, [m for m in life if m.start <= MONDAY - days(700)])
    assert (few, asked()) == (QUERIES, QUERIES)


# Who is signed in, his home zone, the files left, since when answers are due, the answers, what they were
# made from, the reasons' workouts.
QUERIES = 7


@pytest.mark.django_db
def test_answers_that_do_not_come_for_a_day_are_said_on_the_page_and_on_status(
        api: ApiClient, owner: Athlete, other_athlete: Athlete, planted: list[int], clock_at: Clock,
        monkeypatch: pytest.MonkeyPatch) -> None:
    def page() -> tuple[bool, str, int]:
        found = body(api.get("progress"))
        return found["failing"], found["state"], len(found["sports"])

    def status(now: datetime) -> tuple[str, bool]:
        found = collect_status(now=now)
        return dict(report_fields(found))["progress_answers"], Problem.PROGRESS_FAILING in problems(found)

    def fails(*_: Any) -> None:
        raise MemoryError("ZZVALUEZZ")

    assert (page(), status(NOW)) == ((False, "current", 3), ("up to date", False))
    processing.set_not_training(owner.pk, planted[-1], True)
    with monkeypatch.context() as patch:
        patch.setattr(progress, "work_out", fails)
        for hours in (0, 1, 24):
            clock_at(NOW + timedelta(hours=hours))
            with pytest.raises(jobs.JobFailed):
                jobs.progress_look(timestamp=0)
            assert (page(), status(clock.now())) == (
                (False, "updating", 3), (f"due for {hours} h", False))
        clock_at(NOW + timedelta(hours=25))
        assert (page(), status(clock.now())) == ((True, "updating", 3), ("due for 25 h", True))
    assert "more than a day" in checked("--athlete-id", str(owner.pk))
    jobs.progress_look(timestamp=0)
    assert (page(), status(clock.now())) == ((False, "current", 3), ("up to date", False))


@pytest.mark.django_db
def test_files_that_can_not_be_read_for_a_day_are_said_too(api: ApiClient, owner: Athlete,
                                                           planted: list[int], clock_at: Clock) -> None:
    ActivityProgress.objects.filter(activity_id=planted[-1]).delete()
    progress.refresh(owner.pk)
    clock_at(NOW + timedelta(hours=26))
    progress.refresh(owner.pk)  # it stays due since the first time
    found = body(api.get("progress"))
    assert (found["files"], found["files_left"], found["failing"]) == ("unread", 1, True)


@pytest.mark.django_db
def test_a_first_workout_waits_for_the_worker(api: ApiClient, owner: Athlete, clock_at: Clock) -> None:
    clock_at(NOW)
    plant_markers(owner, [ActivityMarkers(MONDAY - days(1), 60, "swim", "?", (), {})])
    found = body(api.get("progress"))
    assert (found["files"], found["state"], found["sports"]) == ("read", "waiting", [])


# ------------------------------------------------------------------ progress_check


def checked(*args: str) -> str:
    out = io.StringIO()
    call_command("progress_check", *args, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_the_check_prints_the_back_test_and_a_line_per_sport(owner: Athlete, planted: list[int],
                                                             life: list[ActivityMarkers]) -> None:
    before = [m for m in life if m.start < MONDAY]
    with CaptureQueriesContext(connection) as queries:
        text = checked()
    assert not [q for q in queries.captured_queries if q["sql"].startswith(("INSERT", "UPDATE", "DELETE"))]
    report = backtest(before)
    assert "\n".join(report.lines()) in text
    by_hand = sum(set(m.reasons.values()) == {"by_hand"} for m in life)
    assert text.startswith(f"Workouts: {len(life)}, without a file {by_hand}, marked Not training 0, "
                           "called an e-bike ride by a list 0\n")
    names = {"run": "Runs", "ride": "Rides", "swim": "Swims", "walk_hike": "Hikes and walks"}
    for sport in report.sports:
        told = next(line for line in text.splitlines() if line.startswith(f"{names[sport.family]}: "))
        if follow(before).answer(sport.family, MONDAY).level is None:
            assert "too few to follow" in told
        else:
            assert ("the ranges fit your data" in told) is sport.ranges_fit
    assert text.endswith("The page: its answers are of these workouts.\n")


@pytest.mark.django_db
def test_the_check_before_the_files_are_read_and_with_nothing(owner: Athlete, planted: list[int]) -> None:
    ActivityProgress.objects.filter(activity_id__in=planted[-2:]).delete()
    text = checked()
    assert "Files still to be read for this: 2." in text
    assert len(text.splitlines()) == 2
    Activity.objects.all().delete()
    assert checked().endswith("No runs, rides, swims, hikes or walks yet.\n")
    with pytest.raises(CommandError, match="no_such_athlete"):
        checked("--athlete-id", "999999")
    Athlete.objects.create(email="three@example.invalid")
    with pytest.raises(CommandError, match="athlete_ambiguous"):
        checked()
    ProgressAnswers.objects.all().delete()
    Athlete.objects.all().delete()
    with pytest.raises(CommandError, match="no_athlete"):
        checked()


@pytest.mark.django_db
def test_the_check_counts_the_files_that_were_given_up(owner: Athlete, clock_at: Clock) -> None:
    clock_at(NOW)
    store_and_process(owner, swim(T0), swim(T0 + days(1)))
    assert "could not be read" not in checked()
    for raw, tries in zip(RawFile.objects.of(owner).order_by("id"), (3, 2), strict=True):
        RawFile.objects.filter(pk=raw.pk).update(look_tries=tries)
    assert "Files that could not be read once more, several times: 1." in checked()


@pytest.mark.django_db
def test_the_check_and_the_page_log_and_print_nothing_private(api: ApiClient, owner: Athlete,
                                                              other_athlete: Athlete, clock_at: Clock,
                                                              life: list[ActivityMarkers],
                                                              caplog: pytest.LogCaptureFixture) -> None:
    clock_at(NOW)
    secret_life = [replace(m, start=m.start + timedelta(minutes=7),
                           sensor=m.sensor and f"5ecre7{m.sensor}", meter=m.meter and f"5ecre7{m.meter}")
                   for m in life]
    with caplog.at_level(logging.DEBUG):
        store_and_process(owner, swim(T0), power_ride(T0 + days(1)), climb(T0 + days(2)))
        plant_markers(owner, secret_life)
        progress.refresh(owner.pk)
        text = checked("--athlete-id", str(owner.pk))
        body(api.get("progress"))
    words = {w for pair in RawFile.objects.values_list("sensor_word", "meter_word") for w in pair} - {"", "?"}
    words |= {"5ecre7"}
    told = json.loads(json.dumps(ProgressAnswers.objects.of(owner).get().data))
    values = {f"{c[name]:.1f}" for s in told["sports"] for c in s["answer"]["comparisons"]
              for name in ("change", "low", "high") if c[name] is not None}
    for secret in (*words, str(SERIAL), str(METER), "example.invalid"):
        assert secret not in text
        assert secret not in caplog.text
    # Counts, shares and fixed words: no day, no decimal number, no per cent of a change, no beats or watts.
    assert re.findall(r"\d{4}-\d{2}|\d+\.\d|\d:\d{2}|bpm|beats|\bW\b",
                      text.replace(ENGINE_VERSION, "")) == []
    assert values
    for value in values:
        assert value not in without_row_ids(caplog.text)
    # The same workouts of another athlete print the same.
    plant_markers(other_athlete, secret_life)
    mine = checked("--athlete-id", str(other_athlete.pk))
    Activity.objects.of(owner).delete()
    plant_markers(owner, secret_life)
    assert checked("--athlete-id", str(owner.pk)).splitlines()[:-1] == mine.splitlines()[:-1]


@pytest.mark.django_db
def test_the_page_waits_until_the_update_has_read_the_files(api: ApiClient, owner: Athlete,
                                                            clock_at: Clock) -> None:
    clock_at(NOW)
    store_and_process(owner, swim(T0), power_ride(T0 + days(1)))
    as_of_an_older_release(owner)
    assert (body(api.get("progress"))["files"], body(api.get("progress"))["files_left"]) == ("unread", 2)
    recompute.recompute_stale(owner.pk)
    found = body(api.get("progress"))
    assert (found["files"], found["state"], found["sports"]) == ("read", "current", [])
    assert {t["sport"] for t in found["too_few"]} == {"swim", "ride"}
    assert SourceRecord.objects.of(owner).filter(e_bike=True).count() == 0
    assert found["as_of"] == date(2026, 12, 28).isoformat()
