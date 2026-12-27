"""A few made-up athletes from their seconds to the answer. The full table (many lives and athletes)
is made by ``engine/scripts/progress_lives.py`` and stands in the README; this is the small, fast watch
over it."""

from __future__ import annotations

import math
from datetime import timedelta

import pytest

from trailden_engine.progress.answer import AGAINST, follow
from trailden_engine.testing.lives import LIVES, make_life


def _asked(name: str, seed: int) -> list[tuple[str, bool, float]]:
    """Every four weeks, both comparisons: the word, whether the range held the truth, and the truth."""
    made = make_life(name, seed)
    followed = follow(made.markers)
    out = []
    for family, truth in made.truth.items():
        for against, back in AGAINST.items():
            for day in range(back + 40, made.days, 28):
                found = followed.compare(family, made.first + timedelta(days=day), against, reasons=False)
                real = float(truth[day] - truth[day - back])
                if found.low is not None and found.high is not None:
                    held = found.low <= 100 * math.expm1(real) <= found.high
                    out.append((found.verdict, held, real))
    return out


@pytest.mark.parametrize("name", ["swim_flat", "swim_new_pool", "ride_flat", "hike_flat", "new_watch"])
def test_an_athlete_who_stays_the_same_is_hardly_ever_told_otherwise(name: str) -> None:
    asked = [a for seed in (101, 102, 103) for a in _asked(name, seed)]
    assert len(asked) > 100
    assert sum(word in {"better", "worse"} for word, _, _ in asked) <= 0.05 * len(asked)
    assert sum(held for _, held, _ in asked) >= 0.70 * len(asked)


def test_a_real_five_percent_is_found_and_never_turned_round() -> None:
    asked = _asked("run_five_percent", 102)
    assert any(word == "better" for word, _, real in asked if real > 0.04)
    assert not any(word == "worse" for word, _, real in asked if real > 0.01)


def test_the_same_life_and_seed_are_the_same_athlete() -> None:
    one, two = make_life("his_mix", 7), make_life("his_mix", 7)
    assert [m.to_dict() for m in one.markers] == [m.to_dict() for m in two.markers]
    assert len(LIVES) >= 12
