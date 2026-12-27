"""``climb_check``: which rule would let the hikes and rides in, in counts; it writes nothing, and nothing
private is in what it prints or logs. Every value is made up."""

from __future__ import annotations

import io
import logging
import re
from datetime import datetime
from typing import Any

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from test_training_progress import METER, SERIAL, climb, power_ride, swim
from training_helpers import T0, days, store_and_process

from trailden_engine.testing.synth import Leg, Scenario, to_fit
from trailden_web.core.models import Athlete
from trailden_web.training import climb_check, files, progress, streams
from trailden_web.training.models import Activity, ActivityEdit

LAT, LON = 11.11223344, 22.33445566


def checked(*args: str) -> str:
    out = io.StringIO()
    call_command("climb_check", *args, stdout=out)
    return out.getvalue()


def told(text: str, family: str, rule: str) -> str:
    """What one rule's line says, in one sport's part."""
    part = text.split(f"\n{family}: ")[1].split("\n\n")[0]
    return next(line for line in part.splitlines() if line.strip().startswith(f"{rule}: ")).split(": ", 1)[1]


def real_hike(start: datetime, sport: str = "hiking", **extra: Any) -> bytes:
    """Two hours up as people walk: a slope, a nearly level bit, a short stop, and again."""
    turn = (Leg(200, 0.9, 126, climb_m=27.0), Leg(60, 1.2, 118, climb_m=1.0), Leg(40, 0.0, 110))
    return to_fit(Scenario((Leg(600, 1.2, 105), *turn * 22), sport, start=start, serial_number=SERIAL,
                           **extra))


@pytest.mark.django_db
def test_it_says_which_rule_lets_a_real_hike_in(owner: Athlete) -> None:
    store_and_process(owner, climb(T0), real_hike(T0 + days(1)), real_hike(T0 + days(2), "walking"),
                      power_ride(T0 + days(3)), swim(T0 + days(4)))
    text = checked()
    hikes = "Hikes and walks"
    assert f"{hikes}: 3 workouts; a climb could be looked for in 3 (hiking 2, walking 1)" in text
    assert told(text, hikes, "today's rule").startswith("1 can be compared (hiking 1);")
    assert told(text, hikes, "ten minutes as they are, 5 % uphill").startswith(
        "3 can be compared (hiking 2, walking 1);")
    assert "minutes uphill in each: under 10: 0, 10 to 20: 0, 20 to 40: 0, 40 or more: 3" in text
    # A ride with a power meter is followed by that: no rule about climbs is asked, and no swim is looked at.
    assert "Rides: 1 workouts; a climb could be looked for in 0 (none)" in text
    assert "no file 0, has_power 1" in text


@pytest.mark.django_db
def test_todays_rule_counts_what_the_page_counts(owner: Athlete) -> None:
    store_and_process(owner, climb(T0), climb(T0 + days(1)), real_hike(T0 + days(2)))
    rows = progress.markers_before(owner, T0 + days(9))
    assert sum(bool(m.markers) for m in rows) == 2
    assert told(checked(), "Hikes and walks", "today's rule").startswith("2 can be compared")


@pytest.mark.django_db
def test_his_own_sport_and_not_training_count_as_on_the_page(owner: Athlete) -> None:
    store_and_process(owner, climb(T0), climb(T0 + days(1)), climb(T0 + days(2)))
    first, second, _ = Activity.objects.of(owner).order_by("start_time")
    ActivityEdit.objects.create(athlete=owner, activity=first, not_training=True)
    ActivityEdit.objects.create(athlete=owner, activity=second, sport_override="run")
    assert "Hikes and walks: 1 workouts" in checked()


@pytest.mark.django_db
def test_it_writes_nothing_and_goes_on_past_a_broken_workout(owner: Athlete, monkeypatch: pytest.MonkeyPatch,
                                                             caplog: pytest.LogCaptureFixture) -> None:
    store_and_process(owner, climb(T0), climb(T0 + days(1)), climb(T0 + days(2)))
    gone, odd, _ = Activity.objects.of(owner).order_by("start_time").values_list("streams_path", flat=True)
    real = streams.read

    def read(path: str) -> Any:
        if path == odd:
            raise RuntimeError("PLANTEDBOOMq7")
        if path == gone:
            raise files.StorageError("streams_missing")
        return real(path)

    monkeypatch.setattr(climb_check.streams, "read", read)
    with CaptureQueriesContext(connection) as queries, caplog.at_level(logging.DEBUG):
        text = checked()
    assert not [q for q in queries.captured_queries if q["sql"].startswith(("INSERT", "UPDATE", "DELETE"))]
    assert "a climb could be looked for in 1 (hiking 1)" in text
    assert "no file 0, internal_error 1, streams_missing 1" in text
    assert "climb_check: a workout was not read: internal_error (cause RuntimeError)" in caplog.text
    assert "PLANTEDBOOMq7" not in caplog.text + text


@pytest.mark.django_db
def test_nothing_private_is_printed_or_logged(owner: Athlete, other_athlete: Athlete,
                                              caplog: pytest.LogCaptureFixture) -> None:
    def made() -> list[bytes]:
        return [*(real_hike(T0 + days(3 * n), origin=(LAT, LON)) for n in range(9)), power_ride(T0 + days(1))]

    store_and_process(owner, *made())
    with caplog.at_level(logging.DEBUG):
        caplog.clear()
        mine = checked("--athlete-id", str(owner.pk))
        logged = caplog.text
    for secret in (str(SERIAL), str(METER), "example.invalid", "11.11", "22.33"):
        assert secret not in mine + logged
    # Counts, shares and fixed words: no day, no decimal number, no beats, metres or watts.
    assert re.findall(r"\d{4}|\d+\.\d|\d:\d{2}|bpm|beats|\bm\b|\bW\b", mine) == []
    # The same workouts of another athlete print the same.
    store_and_process(other_athlete, *made())
    assert checked("--athlete-id", str(other_athlete.pk)) == mine


@pytest.mark.django_db
def test_nobody_and_nothing(owner: Athlete) -> None:
    text = checked()
    assert "Hikes and walks: 0 workouts" in text
    with pytest.raises(CommandError, match="no_such_athlete"):
        checked("--athlete-id", "999999")
    Athlete.objects.create(email="three@example.invalid")
    with pytest.raises(CommandError, match="athlete_ambiguous"):
        checked()


def test_the_scatter_is_a_word() -> None:
    assert climb_check._scatter([0.0] * 7) == "too few to say"
    assert climb_check._scatter([0.0] * 8) == "very small"
    assert climb_check._scatter([0.0, 1.0] * 4) == "very large"
    names = [rule.name for rule in climb_check.RULES]
    assert len(set(names)) == len(names)
