"""A few made-up athletes from their seconds to the answer, at the rhythm of the athlete this is made for. The
full tables (many lives and athletes, and a second generator) are made by ``engine/scripts/progress_lives.py``
and stand in the README; this is the small, fast watch over them."""

from __future__ import annotations

import math
from collections import Counter
from datetime import timedelta

import pytest

from trailden_engine.progress.answer import Followed, TooFew, follow, too_few_en
from trailden_engine.testing.lives import HIS_YEARS, LIVES, MadeLife, make_life

UP, DOWN = {"better", "faster"}, {"worse", "slower"}


def _asked(made: MadeLife, followed: Followed, family: str) -> list[tuple[str, bool, float]]:
    """Every four weeks of the last two years: the word, whether the range held the truth, and the truth."""
    out = []
    truth = made.truth[family]
    for back, against in ((365, "a_year"), (1096, "three_years")):
        for day in range(made.days - 700, made.days, 28):
            found = followed.compare(family, made.first + timedelta(days=day), against, reasons=False)
            real = float(truth[day] - truth[day - back])
            if found.low is not None and found.high is not None:
                out.append((found.verdict, found.low <= 100 * math.expm1(real) <= found.high, real))
    return out


@pytest.mark.parametrize("name", ["his_flat", "his_to_crawl", "his_pool_set_wrong", "his_new_meter"])
def test_an_athlete_who_stays_the_same_is_hardly_ever_told_otherwise(name: str) -> None:
    asked = []
    for seed in (101, 102, 103):
        made = make_life(name, seed)
        followed = follow(made.markers)
        asked += [a for family in made.truth for a in _asked(made, followed, family)]
    assert len(asked) > 60
    assert sum(word in UP | DOWN for word, _, _ in asked) <= 0.05 * len(asked)
    assert sum(held for _, held, _ in asked) >= 0.75 * len(asked)


def test_a_real_six_percent_in_the_pool_is_found_and_never_turned_round() -> None:
    words: Counter[str] = Counter()
    for seed in (101, 102, 103, 104):
        made = make_life("his_better", seed)
        words += Counter(word for word, _, real in _asked(made, follow(made.markers), "swim") if real > 0.04)
    assert words["faster"] >= 0.2 * words.total()
    assert words["slower"] == 0


def test_an_illness_is_never_called_getting_slower() -> None:
    made = make_life("his_illness", 101)
    followed = follow(made.markers)
    sick = 3865
    back = 0
    for day in range(sick, made.days, 14):
        answer = followed.answer("swim", made.first + timedelta(days=day))
        assert all(c.verdict != "slower" for c in answer.comparisons)
        back += "back" in [n.code for n in answer.notes]
    assert back >= 4  # about two months of "You are back after ... weeks"


def test_his_runs_are_too_few_and_his_hikes_have_a_line_only() -> None:
    made = make_life("his_flat", 101)
    followed = follow(made.markers)
    end = made.first + timedelta(days=made.days - 1)
    runs = followed.answer("run", end)
    assert (runs.level, runs.comparisons) == (None, ())
    assert too_few_en("run", TooFew(5, 5)).startswith("Too few runs")
    hikes = followed.answer("walk_hike", end)
    assert hikes.level is not None
    assert hikes.comparisons == ()


def test_the_lives_have_his_number_of_workouts_a_year() -> None:
    made = make_life("his_flat", 101)
    count = Counter((m.start.year, m.family) for m in made.markers)
    for year, wanted in HIS_YEARS.items():
        assert tuple(count[year, f] for f in ("swim", "ride", "walk_hike", "run")) == wanted
    assert max(m.start for m in made.markers) < made.first + timedelta(days=4348)  # none in the last month


def test_the_same_life_and_seed_are_the_same_athlete() -> None:
    one, two = make_life("his_mix", 7), make_life("his_mix", 7)
    assert [m.to_dict() for m in one.markers] == [m.to_dict() for m in two.markers]
    assert len(LIVES) >= 12
