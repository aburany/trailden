"""Forty simulated days of a household with everything that can go wrong, then eleven quiet ones: what is
stored must then be exactly the made-up Withings' own weights of his, and every typed one as typed."""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import pytest
from fake_withings import Answer
from withings_world import START, World

from trailden_connectors.withings import HIS, WithingsClient
from trailden_connectors.withings_login import LoginFile
from trailden_web.core.models import Athlete
from trailden_web.training import weight, withings_state, withings_sync
from trailden_web.training.models import BodyMeasurement

FAULTS = (Answer(number=601), Answer(number=503), Answer(number=401), Answer(number=522), Answer(status=500),
          Answer(status=429, retry_after="7200"), Answer(cut=True), Answer(status=302), Answer(number=99999),
          Answer(body=b'{"status":0,"body":{"measuregrps":[]}}'), Answer(body=b"<html>"),
          Answer(body=b'{"status":0,"body":[]}'))


class Killed(BaseException):
    """The worker is gone at this step."""


class Bomb:
    """Kills at the n-th step from now, a step being one call's beginning or end."""

    def __init__(self) -> None:
        self.left: int | None = None

    def tick(self) -> None:
        if self.left is not None:
            self.left -= 1
            if self.left <= 0:
                self.left = None
                raise Killed

    def around(self, real: Callable[..., Any]) -> Callable[..., Any]:
        def call(*args: Any, **kwargs: Any) -> Any:
            self.tick()
            found = real(*args, **kwargs)
            self.tick()
            return found

        return call


@pytest.mark.django_db
@pytest.mark.parametrize("seed", range(2))
def test_forty_bad_days_and_the_quiet_ones_after(world: World, athlete: Athlete,
                                                 monkeypatch: pytest.MonkeyPatch, seed: int) -> None:
    rnd, server, bomb = random.Random(seed), world.server, Bomb()  # noqa: S311 (a test's dice)
    server.page_size = rnd.choice([3, 7, 1000])
    numbers = iter(range(1, 10**6))

    def kilograms() -> float:
        return round(rnd.uniform(68, 74), 3)

    def weigh(hours_ago: float) -> None:
        at = (world.now - timedelta(hours=hours_ago)).replace(microsecond=0)
        server.weigh(next(numbers), at, kilograms(), origin=rnd.choice([0] * 8 + [1, 2, 4, 8, 7, 5, 15]))

    for _ in range(80):
        weigh(rnd.uniform(1, 900 * 24))
    typed: dict[date | None, float] = {}
    for _ in range(12):
        day = (START - timedelta(days=rnd.randrange(300))).date()
        typed[day] = round(rnd.uniform(68, 74), 1)
        weight.type_in(athlete, day, float(str(typed[day])))
    for owner, name in ((WithingsClient, "weights"), (WithingsClient, "refresh"), (LoginFile, "replace"),
                        (LoginFile, "try_out"), (weight, "keep"), (weight, "compare")):
        monkeypatch.setattr(owner, name, bomb.around(getattr(owner, name)))
    world.connect(athlete)
    ended: Counter[str | None] = Counter()

    def change() -> None:
        there = [number for number, group in server.groups.items() if "measures" not in group.more]
        if rnd.random() < 0.06:
            weigh(rnd.uniform(0, 10))
        if rnd.random() < 0.02:
            server.correct(rnd.choice(there), kilograms=kilograms())
        if rnd.random() < 0.02:
            server.correct(rnd.choice(there), origin=rnd.choice([0, 1, 7]))
        if rnd.random() < 0.02:  # deleted: the group goes, or stays without the weight
            number = rnd.choice(there)
            if rnd.random() < 0.5:
                del server.groups[number]
            else:
                server.correct(number, more={"measures": []})
        if rnd.random() < 0.05:
            server.plan[rnd.choice(["nonce", "token", "list", "list", "list"])].append(rnd.choice(FAULTS))
        if rnd.random() < 0.04:
            bomb.left = rnd.randrange(1, 30)

    def half_hours(count: int, happens: Callable[[], None]) -> None:
        for _ in range(count):
            world.pass_time(minutes=30)
            happens()
            if athlete.pk in withings_sync.due(world.now):
                try:
                    ended[world.fetch(athlete)] += 1
                except Killed:
                    ended["killed"] += 1

    half_hours(48 * 40, change)
    server.plan.clear()
    bomb.left = None
    half_hours(48 * 2, lambda: None)  # a wait may still have to end before a dead login shows
    if withings_state.state_of(athlete, world.now).result == "token_rejected":
        world.connect(athlete)  # as he would
    half_hours(48 * 9, lambda: None)
    assert withings_state.state_of(athlete, world.now).result == "ok"

    rows = BodyMeasurement.objects.of(athlete)
    ours = {row.source_id: (float(row.kilograms), row.measured_at) for row in rows.filter(source="withings")}
    assert ours == {number: (group.kilograms, group.at) for number, group in server.groups.items()
                    if group.origin in HIS and "measures" not in group.more}, ended
    assert {row.day: float(row.kilograms) for row in rows.filter(source="typed")} == typed
    assert ended["killed"] > 5
    assert len(ended) > 5, ended
