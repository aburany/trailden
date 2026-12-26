"""What the records page reads besides ``family_records`` (step 7c, phase B): every family's records at once,
which families have records of which years, whether an entry is new, and the server's list of the last weeks,
months or years. The season is planted (``training_helpers.plant_workouts``: workouts with their best-efforts
and load rows, the records worked out by the real pass). Every value is made up.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from training_helpers import Planted, plant_workouts

from trailden_web.core.models import Athlete
from trailden_web.training import records, records_read
from trailden_web.training.models import Achievement

D0 = date(2025, 11, 3)  # a Monday: the season runs into 2026
DAYS = 100


def season() -> list[Planted]:
    """Runs on Tuesdays, Thursdays and Sundays (longer every time), a ride on Saturdays, strength on
    Mondays."""
    found: list[Planted] = []
    for n in range(DAYS):
        weekday = (D0 + timedelta(days=n)).weekday()
        if weekday in (1, 3, 6):
            found.append((n, "run", 60.0, 8000.0 + 40 * n, 2700 + 10 * n, 30.0 + n % 7))
        elif weekday == 5:
            found.append((n, "ride", 110.0, 50000.0 + 100 * n, 7200, 400.0))
        elif weekday == 0:
            found.append((n, "strength", 30.0, None, 2400, 0.0))
    return found


NOW = datetime.combine(D0 + timedelta(days=DAYS - 1), datetime.min.time(), UTC).replace(hour=20)


@pytest.fixture
def planted(athlete: Athlete) -> dict[int, tuple[int, str]]:
    return plant_workouts(athlete, D0, season(), now=NOW)


@pytest.mark.django_db
@pytest.mark.parametrize("year", [None, 2025, 2026, 2024])
def test_every_familys_records_at_once_are_family_records_of_each(
        athlete: Athlete, planted: dict[int, tuple[int, str]], year: int | None) -> None:
    found, fresh = records_read.records_by_family(athlete, year)
    expected = [records_read.family_records(athlete, family, year)
                for family in ("ride", "run", "swim", "walk_hike", "ski", "row", "other", "multisport",
                               "strength")]
    assert list(found) == [one for one in expected if one.efforts]
    assert fresh == expected[0].freshness
    if year == 2024:
        assert found == ()  # no workout that year
    else:
        assert [one.family for one in found] == ["ride", "run", "strength"]  # the engine's order of families
    with pytest.raises(ValueError, match="year"):
        records_read.records_by_family(athlete, 0)


@pytest.mark.django_db
def test_which_families_have_records_of_which_years(athlete: Athlete,
                                                    planted: dict[int, tuple[int, str]]) -> None:
    index = records_read.record_years(athlete)
    assert [(item.family, item.years) for item in index] == [
        ("ride", (2026, 2025)), ("run", (2026, 2025)), ("strength", (2026, 2025))]
    Achievement.objects.of(athlete).filter(family="ride", period="year:2025").update(retired_at=NOW)
    assert records_read.record_years(athlete)[0].years == (2026,)  # a retired entry is not shown: not listed


@pytest.mark.django_db
def test_an_entry_is_new_by_the_rule_of_the_new_entries(athlete: Athlete,
                                                        planted: dict[int, tuple[int, str]]) -> None:
    found, _ = records_read.records_by_family(athlete)
    listed = [r for family in found for effort in family.efforts for r in effort.records]
    new = {r.entry.key for r in records_read.new_entries(athlete, now=NOW).records}
    assert new  # the last week's workouts were found within a week of their start: announced
    assert {r.entry.key for r in listed if records_read.is_new(r, NOW)} == new & {r.entry.key for r in listed}
    later = NOW + records.FRESH_WITHIN + timedelta(seconds=1)
    assert not [r for r in listed if records_read.is_new(r, later)]


@pytest.mark.parametrize(("period", "last", "count", "expected"), [
    ("week", date(2026, 3, 4), 3, (date(2026, 2, 16), date(2026, 2, 23), date(2026, 3, 2))),
    ("month", date(2026, 3, 4), 4, (date(2025, 12, 1), date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1))),
    ("year", date(2026, 3, 4), 3, (date(2024, 1, 1), date(2025, 1, 1), date(2026, 1, 1))),
    ("month", date(2024, 3, 31), 2, (date(2024, 2, 1), date(2024, 3, 1))),
    ("week", date(2026, 3, 2), 1, (date(2026, 3, 2),)),
    ("year", date(1, 6, 1), 3, (date(1, 1, 1),)),  # nothing before the calendar's first day
])
def test_the_last_periods_up_to_a_day(period: str, last: date, count: int,
                                      expected: tuple[date, ...]) -> None:
    assert records_read.last_periods(period, last, count) == expected


def test_the_last_periods_refuse_a_wrong_question() -> None:
    with pytest.raises(ValueError, match="count"):
        records_read.last_periods("week", date(2026, 3, 4), 0)
    with pytest.raises(ValueError, match="period"):
        records_read.last_periods("decade", date(2026, 3, 4), 2)


@pytest.mark.django_db
@pytest.mark.parametrize("period", ["week", "month"])
def test_the_totals_paged_back_leave_no_period_out(athlete: Athlete, planted: dict[int, tuple[int, str]],
                                                   period: str) -> None:
    """Page fixes, S5: pages of 5 periods, each one skipping the ones before it, are the same periods and the
    same totals as one long answer."""
    today = NOW.date()
    long, all_of_it = records_read.recent_totals(athlete, period, today, 20)
    pages = [records_read.recent_totals(athlete, period, today, 5, skip=skip) for skip in (15, 10, 5, 0)]
    assert tuple(day for starts, _ in pages for day in starts) == long
    assert tuple(t for _, found in pages for t in found.totals) == all_of_it.totals
    assert all_of_it.totals


@pytest.mark.django_db
def test_the_week_after_todays_is_on_the_newest_page_only(athlete: Athlete,
                                                          planted: dict[int, tuple[int, str]]) -> None:
    """A workout dated after home's today (review of 7c, C2) is listed once: never again on an older page,
    whose next period is one the page before it shows."""
    last = max(D0 + timedelta(days=day) for day, _ in planted.values())
    before = last - timedelta(days=7)
    newest, _ = records_read.recent_totals(athlete, "week", before, 3)
    older, _ = records_read.recent_totals(athlete, "week", before, 3, skip=3)
    assert (len(newest), len(older)) == (4, 3)
    assert not set(newest) & set(older)


@pytest.mark.django_db
def test_totals_paged_past_the_calendars_first_day(athlete: Athlete) -> None:
    for period in ("week", "month", "year"):
        starts, found = records_read.recent_totals(athlete, period, date(2026, 3, 4), 12,
                                                   skip=records_read.SKIP_MAX)
        assert 1 <= len(starts) <= 12
        assert found.totals == ()
    for skip in (-1, True, records_read.SKIP_MAX + 1):
        with pytest.raises(ValueError, match="periods to skip"):
            records_read.recent_totals(athlete, "week", date(2026, 3, 4), 12, skip=skip)
