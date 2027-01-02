"""The line about a night: worked out by hand here, and held to its promises on made-up nights."""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta

import pytest

from trailden_engine import sleep, unusual
from trailden_engine.sleep import Measured, Sleep
from trailden_engine.unusual import Far, Sign, Unusual, hard_days

TODAY = date(2026, 12, 20)
DAY = timedelta(days=1)


def night(days_ago: int, minutes: float = 420, heart: float | None = None, breaths: float | None = None
          ) -> Sleep:
    end = datetime(2026, 12, 20, 6, tzinfo=UTC) - days_ago * DAY
    return Sleep(end - timedelta(hours=9), end, Measured(int(minutes * 60), heart_rate=heart,
                                                         breathing=breaths))


def said(before: list[Sleep], last: Sleep) -> dict[str, int] | None:
    found = unusual.unusual([*before, last], last)
    assert found is not None
    return None if found.far is None else {far.sign.value: far.by for far in found.far}


def like(*values: float, sign: str = "minutes") -> list[Sleep]:
    """A night of each, oldest first, up to the one before last night."""
    return [night(len(values) - n, **{sign: value}) for n, value in enumerate(values)]


# 24 nights of 401 to 424 minutes: the edges are at place 1.25 and 23.75, 401.25 and 423.75; the middle 412.5.
EVEN = [401.0 + n for n in range(24)]


def test_far_off_and_far_enough() -> None:
    assert said(like(*EVEN), night(0, 383)) == {}  # beyond every night, and only 29.5 minutes from the middle
    assert said(like(*EVEN), night(0, 382)) == {"asleep_s": -31 * 60}  # the middle shows as 413
    assert said(like(*EVEN), night(0, 443)) == {"asleep_s": 30 * 60}
    wide = [300.0 + 10 * n for n in range(24)]  # the edges at 302.5 and 527.5
    assert said(like(*wide), night(0, 303)) == {}  # far from the middle, and no rarer than others
    assert said(like(*wide), night(0, 302)) == {"asleep_s": -113 * 60}


def test_each_sign_by_itself() -> None:
    before = [night(25 - n, 400 + n, 50 + n % 3, 14 + n % 2 / 2) for n in range(25)]
    assert said(before, night(0, 412, 51, 14)) == {}
    assert said(before, night(0, 300, 57, 16)) == {"asleep_s": -112 * 60, "heart_rate": 6, "breathing": 2}
    assert said(before, night(0, 412, 46)) == {"heart_rate": -5}  # the breathing wasn't measured
    assert said(before, night(0, 412, 53.9, 14)) == {}  # 2.9 beats
    found = unusual.unusual(before, before[-1])
    assert found is not None
    assert [one.value for one in unusual.SIGNS] == ["asleep_s", "heart_rate", "breathing"]
    assert set(unusual.SIGNS) <= set(sleep.NUMBERS)
    for sign, number in unusual.SIGNS.items():
        assert number(before[3]) == sleep.NUMBERS[sign](before[3])


@pytest.mark.parametrize(("sign", "number", "before", "far", "not_far", "by"), [
    # 24 nights, half at each of the two: these are the edges, and the middle is between them.
    ("minutes", "asleep_s", (410, 415), (382.5, 442.5), (22960 / 60, 26540 / 60), 1800),  # 29 min 50 s
    ("heart", "heart_rate", (50, 52), (48, 54), (48.1, 53.9), 3),
    ("breaths", "breathing", (13.9, 14.1), (13, 15), (13.1, 14.9), 1),  # the page shows 13 or 15, usually 14
])
def test_exactly_enough_is_far_and_a_little_less_is_not(
        sign: str, number: str, before: tuple[float, float], far: tuple[float, float],
        not_far: tuple[float, float], by: int) -> None:
    nights = like(*before * 12, sign=sign)
    assert [said(nights, night(0, **{sign: value})) for value in far] == [{number: -by}, {number: by}]
    assert [said(nights, night(0, **{sign: value})) for value in not_far] == [{}, {}]


def test_it_needs_twenty_nights_that_have_the_number() -> None:
    assert unusual.unusual([], night(0)) == Unusual(0, None)
    assert unusual.unusual(like(*EVEN[:19]), night(0, 200)) == Unusual(19, None)
    assert unusual.unusual(like(*EVEN[:20]), night(0, 200)) == Unusual(20, (Far(Sign.ASLEEP, -211 * 60),))
    # The heart rate is known of 19: nothing is said of it.
    before = [night(25 - n, 400 + n, None if n < 6 else 50) for n in range(25)]
    assert said(before, night(0, 412, 80)) == {}
    assert said([*before[:5], *(night(20 - n, 412, 50) for n in range(20))], night(0, 412, 80)) == {
        "heart_rate": 30}
    nothing = Sleep(night(0).start, night(0).end, Measured(0))
    object.__setattr__(nothing, "measured", Measured(None))  # type: ignore[arg-type]
    assert unusual.unusual(before, nothing) is None


def test_it_is_compared_with_the_nights_that_make_usual() -> None:
    """The last 28 of the 90 days before it: not with itself, nor with later ones or older ones."""
    last = night(10, 300)
    before = [night(11 + n, 400 + n) for n in range(28)][::-1]
    others = [night(39 + n, 250) for n in range(40)][::-1]
    later = [night(n, 250) for n in range(1, 10)][::-1]
    assert said([*others, *before, last, *later], last) == {"asleep_s": -114 * 60}
    usual = sleep.usual([*others, *before, last, *later], last.day)["asleep_s"]
    assert (usual.middle / 60, usual.nights) == (413.5, 28)
    old = [night(91 + n, 400 + n) for n in range(28)][::-1]
    assert unusual.unusual(old, night(0, 200)) == Unusual(0, None)
    assert unusual.unusual([night(90), *like(*EVEN[:19])], night(0, 200)).far  # type: ignore[union-attr]
    assert unusual.unusual([night(91), *like(*EVEN[:19])], night(0, 200)) == Unusual(19, None)


def made_up(seed: int, whole: bool) -> list[Sleep]:
    """Nights that hang together, with a level that drifts, and now and then a wild one."""
    rng = random.Random(seed)  # noqa: S311 (made-up nights)
    off, out = [0.0, 0.0, 0.0], []
    for n in range(300):
        off = [0.4 * one + rng.gauss(0, 0.9) for one in off]
        wild = 2.5 if rng.random() < 0.05 else 1.0
        heart, breaths = 51 + 2.6 * wild * off[1] + n / 60, 14 + 0.7 * wild * off[2]
        out.append(night(300 - n, round(425 + 45 * wild * off[0]), round(heart, 0 if whole else 1),
                         round(breaths, 0 if whole else 1)))
    return out


@pytest.mark.parametrize("whole", [False, True])
def test_it_never_contradicts_the_usual_range_as_shown(whole: bool) -> None:
    """What the page does with the same numbers (``sleepText.ts``: one decimal from the server, then whole
    minutes, beats, breaths): outside the range it shows, on the same side, and the same difference."""
    checked = 0
    for seed in range(4):
        nights = made_up(seed, whole)
        for n in range(20, len(nights)):
            last = nights[n]
            found, usual = unusual.unusual(nights, last), sleep.usual(nights, last.day)
            assert found is not None
            assert found.far is not None
            for far in found.far:
                step = 60 if far.sign is Sign.ASLEEP else 1
                value = unusual.SIGNS[far.sign](last)
                of = usual[far.sign.value]
                assert value is not None
                now, low, middle, high = (int(round(one, 1) / step + 0.5 + 1e-9) for one in (
                    value, of.low, of.middle, of.high))
                assert (now < low) if far.by < 0 else (now > high)
                assert far.by == (now - middle) * step
                assert abs(value - of.middle) >= unusual.ENOUGH[far.sign] - 1e-6
                checked += 1
    assert checked > 100


def test_a_number_that_looks_usual_is_not_unusual() -> None:
    """54.4 beats, usually up to 53.6: the page shows 54 and 54, and says "as usual"."""
    beats = [*(49 + n / 10 for n in range(14)), 50.4, 50.5, 50.6, 50.7, 50.8, 50.9,
             *(53.6 + n / 100 for n in range(8))]
    before = [night(28 - n, 420, one) for n, one in enumerate(beats)]
    assert sleep.usual(before, TODAY)["heart_rate"].high == pytest.approx(53.6, abs=0.06)
    assert said(before, night(0, 420, 54.4)) == {}
    assert said(before, night(0, 420, 54.5)) == {"heart_rate": 55 - 50}


def test_about_one_night_in_ten_or_fewer_by_each_sign() -> None:
    """The promise is for a new night. (The common way to place the edge gives 16 in 100 here.)"""
    far = dict.fromkeys(Sign, 0)
    judged = some = 0
    for seed in range(12):
        rng = random.Random(f"independent {seed}")  # noqa: S311 (made-up nights)
        nights = [night(300 - n, rng.gauss(425, 45), rng.gauss(51, 2.6), rng.gauss(14, 0.7))
                  for n in range(300)]
        for n in range(28, 300):
            found = unusual.unusual(nights[n - 28:n + 1], nights[n])
            assert found is not None
            assert found.far is not None
            judged, some = judged + 1, some + bool(found.far)
            for one in found.far:
                far[one.sign] += 1
    assert all(0.05 < count / judged < 0.105 for count in far.values()), far
    assert some / judged < 0.27


def test_no_number_of_a_night_is_in_what_prints_it() -> None:
    found = unusual.unusual(like(*EVEN), night(0, 200))
    assert found is not None
    assert found.far
    assert "212" not in f"{found!r} {found.far[0]!r} {found.far}"
    assert "12720" not in f"{found!r} {found.far[0]!r} {found.far}"


# ------------------------------------------------------------------ hard days


def loads(**by_days_ago: float) -> dict[date, float]:
    """Twelve training days of 10 to 21, a while ago; and the ones named, "d1" the day before."""
    base = {TODAY - (20 + n) * DAY: 10.0 + n for n in range(12)}
    return base | {TODAY - int(name[1:]) * DAY: load for name, load in by_days_ago.items()}


def test_hard_days_are_the_top_quarter_of_his_training_days() -> None:
    assert hard_days(loads(), TODAY) == 0
    assert hard_days(loads(d1=80), TODAY) == 1
    assert hard_days(loads(d2=80), TODAY) == 1
    assert hard_days(loads(d1=80, d2=50), TODAY) == 2
    assert hard_days(loads(d1=15), TODAY) == 0
    assert hard_days(loads(d1=19.5), TODAY) == 1  # the third of 13: three are within a quarter
    assert hard_days(loads(d1=18.5), TODAY) == 0
    assert hard_days(loads(d0=90, d3=90), TODAY) == 0  # the day itself comes after the night
    assert hard_days(loads(d1=0, d2=0), TODAY) == 0


def test_hard_days_need_ten_training_days_of_the_last_ninety() -> None:
    def of(count: int, first: int = 3) -> dict[date, float]:
        return {TODAY - DAY: 90.0} | {TODAY - (first + n) * DAY: 10.0 for n in range(count - 1)}

    assert [hard_days(of(count), TODAY) for count in (1, 9, 10)] == [0, 0, 1]
    assert hard_days(of(10, 90), TODAY) == 0  # all but one are older
    assert hard_days(of(9) | {TODAY - 90 * DAY: 10.0}, TODAY) == 1
    assert hard_days(of(9) | {TODAY - 50 * DAY: 0.0, TODAY: 10.0}, TODAY) == 0


def test_who_always_does_the_same_has_no_hard_day() -> None:
    assert hard_days({TODAY - n * DAY: 40.0 for n in range(1, 60, 2)}, TODAY) == 0
