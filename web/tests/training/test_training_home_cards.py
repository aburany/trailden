"""The cards on Home and the suggestion about them (``training/home_cards.py``): the rule as a table, the
numbers against the readers of the pages they come from, what he says about a card, and migration 0020.
Every value is made up.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, time, timedelta

import pytest
from django.db import IntegrityError, connection, transaction
from training_helpers import plant_workouts

from trailden_web.core.models import Athlete
from trailden_web.training import activities_read, calendar_read, home_cards, home_read, records_read, weight
from trailden_web.training.codes import FAMILIES, HOME_CARD_KEYS, SPORT_FAMILIES
from trailden_web.training.home_cards import SportCard, Suggestion, WeightCard
from trailden_web.training.models import (
    Activity,
    ActivityEdit,
    ActivityLoad,
    BestEffort,
    BodyMeasurement,
    GarminSync,
    HomeCard,
    HomeSnooze,
    RecordsRecomputeMark,
    WithingsLink,
)

TODAY = date(2026, 4, 30)  # a Thursday
MONDAY = TODAY - timedelta(days=3)
NOW = datetime.combine(TODAY, time(18), tzinfo=UTC)
WEEK = timedelta(days=7)


def test_every_sport_but_other_has_a_card_and_so_have_the_weight_and_the_sleep() -> None:
    assert (*(f for f in FAMILIES if f != "other"), "weight", "sleep") == HOME_CARD_KEYS
    assert set(HOME_CARD_KEYS) - {"weight", "sleep"} < set(SPORT_FAMILIES)


# ------------------------------------------------------------------ the rule, as a table


def in_weeks(sport: str, *weeks: int, day: int = 1) -> list[tuple[str, date]]:
    """A workout of ``sport`` in each of these weeks (0: this one, 1: the one before), on its Tuesday."""
    return [(sport, MONDAY - n * WEEK + timedelta(days=day)) for n in weeks]


def weights_on(*days_ago: int) -> list[date]:
    return [TODAY - timedelta(days=n) for n in days_ago]


NOTHING: list[date] = []
SWIM, HIKE = "swim", "walk_hike"
SIX = (1, 2, 3, 4, 5, 6)  # the full weeks before this one

TABLE: dict[str, tuple[list[tuple[str, date]], list[date], tuple[str, ...], tuple[str, ...],
                       Suggestion | None]] = {
    # trained, weighed, his cards, quiet: what is suggested
    "nothing at all": ([], [], (), (), None),
    "a swim in five weeks of six": (in_weeks(SWIM, 0, 1, 2, 4, 5), [], (), (), Suggestion(SWIM, True, 5)),
    "three weeks are enough": (in_weeks(SWIM, 0, 3, 5), [], (), (), Suggestion(SWIM, True, 3)),
    "two are not": (in_weeks(SWIM, 0, 5), [], (), (), None),
    "many swims in two weeks are not": (in_weeks(SWIM, 0, 1) + in_weeks(SWIM, 0, 1, day=2), [], (), (), None),
    "the seventh week doesn't count": (in_weeks(SWIM, 0, 5, 6), [], (), (), None),
    "it has a card": (in_weeks(SWIM, 0, 1, 2, 3), [], (SWIM,), (), None),
    "not now": (in_weeks(SWIM, 0, 1, 2, 3), [], (), (SWIM,), None),
    "not now to one, then the other": (in_weeks(SWIM, 0, 1, 2, 3) + in_weeks("run", 0, 1, 2), [], (), (SWIM,),
                                       Suggestion("run", True, 3)),
    "the most weeks first": (in_weeks("run", 0, 1, 2) + in_weeks(SWIM, 0, 1, 2, 3), [], (), (),
                             Suggestion(SWIM, True, 4)),
    "then the most workouts": (in_weeks("ride", 0, 1, 2) + in_weeks(SWIM, 0, 1, 2) + in_weeks(SWIM, 0, day=2),
                               [], (), (), Suggestion(SWIM, True, 3)),
    "then the app's order": (in_weeks(SWIM, 0, 1, 2) + in_weeks("ride", 0, 1, 2), [], (), (),
                             Suggestion("ride", True, 3)),
    "no card for other": (in_weeks("other", 0, 1, 2, 3, 4, 5), [], (), (), None),
    "one dated next week (a trip) is not in the six": (in_weeks(SWIM, -1, 0, 1), [], (), (), None),
    # To hide.
    "no hike in the six weeks, and he swam": (in_weeks(SWIM, *SIX) + in_weeks(HIKE, 7), [], (SWIM, HIKE),
                                              (), Suggestion(HIKE, False, 0)),
    "a hike in the sixth full week": (in_weeks(SWIM, *SIX) + in_weeks(HIKE, 6), [], (SWIM, HIKE), (), None),
    "a hike this week": (in_weeks(SWIM, *SIX) + in_weeks(HIKE, 0), [], (SWIM, HIKE), (), None),
    "ill: nothing at all for months": ([], [], (SWIM, HIKE, "weight"), (), None),
    "a week off among them": (in_weeks(SWIM, 0, 1, 2, 3, 5, 6), [], (SWIM, HIKE), (), None),
    "something else is any sport": (in_weeks("other", 1, 3, 6) + in_weeks(SWIM, 2, 4, 5), [], (SWIM, HIKE),
                                    (), Suggestion(HIKE, False, 0)),
    "not now to hiding it": (in_weeks(SWIM, *SIX), [], (SWIM, HIKE), (HIKE,), None),
    "to show comes before to hide": (in_weeks(SWIM, *SIX), [], (HIKE,), (), Suggestion(SWIM, True, 5)),
    # The weight.
    "three days with a weight": ([], weights_on(0, 10, 30), (), (), Suggestion("weight", True, 3)),
    "two days are too few": ([], weights_on(0, 10), (), (), None),
    "one before the six weeks doesn't count": ([], weights_on(0, 10, 39), (), (), None),
    "a sport before the weight": (in_weeks(SWIM, 0, 1, 2), weights_on(0, 1, 2, 3, 4), (), (),
                                  Suggestion(SWIM, True, 3)),
    "no weight, and he trained": (in_weeks(SWIM, *SIX), weights_on(60), (SWIM, "weight"), (),
                                  Suggestion("weight", False, 0)),
    "no weight, and he did nothing": (in_weeks(SWIM, 1), weights_on(60), (SWIM, "weight"), (), None),
    "a weight in the sixth full week": (in_weeks(SWIM, *SIX), weights_on(45), (SWIM, "weight"), (), None),
    "not now to hiding the weight": (in_weeks(SWIM, *SIX), weights_on(60), (SWIM, "weight"), ("weight",),
                                     None),
    "a sport to hide before the weight": (in_weeks(SWIM, *SIX), weights_on(60), (SWIM, "weight", HIKE), (),
                                          Suggestion(HIKE, False, 0)),
}


@pytest.mark.parametrize("case", TABLE)
def test_what_is_suggested(case: str) -> None:
    trained, weighed, shown, quiet, wanted = TABLE[case]
    assert wanted == home_cards.suggest(today=TODAY, trained=trained, weighed=weighed, shown=shown,
                                        quiet=quiet)


@pytest.mark.parametrize("case", [name for name, (trained, *_) in TABLE.items() if TABLE[name][1]])
def test_the_sleep_is_suggested_as_the_weight_is(case: str) -> None:
    trained, weighed, shown, quiet, wanted = TABLE[case]

    def of_sleep(keys: Iterable[str]) -> list[str]:
        return ["sleep" if key == "weight" else key for key in keys]

    assert home_cards.suggest(today=TODAY, trained=trained, weighed=NOTHING, slept=weighed,
                              shown=of_sleep(shown), quiet=of_sleep(quiet)) == (
        dataclasses.replace(wanted, key="sleep") if wanted is not None and wanted.key == "weight" else wanted)


def test_the_weight_comes_before_the_sleep() -> None:
    def asked(shown: tuple[str, ...], quiet: tuple[str, ...] = (), sure: bool = True) -> Suggestion | None:
        return home_cards.suggest(today=TODAY, trained=[], weighed=weights_on(0, 1, 2), shown=shown,
                                  slept=weights_on(0, 1, 2, 3), quiet=quiet, sure_of_sleep=sure)

    assert asked(()) == Suggestion("weight", True, 3)
    assert asked(("weight",)) == Suggestion("sleep", True, 4) == asked((), ("weight",))
    assert asked(("weight",), sure=False) is None
    old = home_cards.suggest(today=TODAY, trained=in_weeks(SWIM, *SIX), weighed=weights_on(60),
                             slept=weights_on(60), shown=(SWIM, "weight", "sleep"), quiet=("weight",))
    assert old == Suggestion("sleep", False, 0)


def test_a_gap_of_six_weeks_is_never_shorter_than_six_weeks() -> None:
    """"No hike for 6 weeks" is true on whatever weekday it is said."""
    trained = [("swim", TODAY - timedelta(days=n)) for n in range(0, 90, 2)]
    for later in range(7):
        today = TODAY + timedelta(days=later)
        for ago in range(1, 60):
            found = home_cards.suggest(today=today, trained=[*trained, (HIKE, today - timedelta(days=ago))],
                                       weighed=NOTHING, shown=("swim", HIKE), quiet=())
            assert found is None or ago > 42


def test_nothing_is_said_about_what_may_be_wrong() -> None:
    trained, weighed = in_weeks(SWIM, 0, 1, 2), weights_on(0, 1, 2)

    def asked(sports: bool, scale: bool) -> str | None:
        found = home_cards.suggest(today=TODAY, trained=trained, weighed=weighed, shown=(), quiet=(),
                                   sure_of_sports=sports, sure_of_weight=scale)
        return None if found is None else found.key

    assert (asked(True, True), asked(False, True), asked(True, False), asked(False, False)) == (
        SWIM, "weight", SWIM, None)
    for sure, wanted in ((True, Suggestion(HIKE, False, 0)), (False, None)):
        assert wanted == home_cards.suggest(today=TODAY, trained=in_weeks(SWIM, *SIX), weighed=[],
                                            shown=(SWIM, HIKE), quiet=(), sure_of_sports=sure)


def test_a_break_of_everything_never_hides_a_card_nor_do_the_weeks_after_it() -> None:
    """He swims and hikes, is ill, and comes back swimming: until he has swum in six full weeks, no word."""
    for ill in range(1, 13):
        for back in range(16):  # full weeks since he is back
            both = range(back + ill + 1, back + ill + 9)
            found = home_cards.suggest(
                today=TODAY, trained=in_weeks(SWIM, *range(back + 1), *both) + in_weeks(HIKE, *both),
                weighed=[], shown=(SWIM, HIKE), quiet=())
            assert found == (Suggestion(HIKE, False, 0) if back >= 6 else None), (ill, back)


@pytest.mark.django_db
@pytest.mark.parametrize("which", ["marked", "next Monday"])
def test_a_workout_on_the_page_is_never_said_to_be_none(athlete: Athlete, which: str) -> None:
    """A hike of two weeks ago marked "Not training", or one already dated next Monday (a trip east): it is in
    none of the weeks that count, but he sees it."""
    swims = [((MONDAY - n * WEEK - FIRST).days + 1, "swim", 20.0, 1500.0, 1800, 0.0) for n in range(8)]
    long_ago = ((MONDAY - 9 * WEEK - FIRST).days, HIKE, 20.0, 9000.0, 7200, 400.0)
    plant_workouts(athlete, FIRST, [*swims, long_ago])
    show(athlete, "swim", HIKE)
    HomeSnooze.objects.of(athlete).update(at=NOW - timedelta(days=home_cards.QUIET_DAYS))
    assert cards_of(athlete).suggestion == Suggestion(HIKE, False, 0)
    day = MONDAY - 2 * WEEK if which == "marked" else MONDAY + WEEK
    plant_workouts(athlete, FIRST, [((day - FIRST).days, HIKE, 20.0, 9000.0, 7200, 400.0)])
    if which == "marked":
        newest = Activity.objects.of(athlete).filter(family=HIKE).order_by("-start_time").first()
        assert newest is not None
        ActivityEdit.objects.create(athlete=athlete, activity=newest, not_training=True)
    assert cards_of(athlete).suggestion is None


def test_a_word_is_kept_for_ninety_days() -> None:
    said = {"swim": NOW}
    for days, quiet in ((0, True), (89, True), (90, False), (400, False)):
        assert home_cards.quiet_keys(said, NOW + timedelta(days=days)) == ({"swim"} if quiet else set())
    assert home_cards.quiet_keys(said, NOW - timedelta(days=90)) == set()  # a clock that was wrong


@pytest.mark.parametrize(("day", "wanted"), [
    (date(2026, 4, 30), date(2025, 4, 30)), (date(2028, 2, 29), date(2027, 2, 28)),
    (date(2029, 2, 28), date(2028, 2, 28)), (date(2026, 1, 1), date(2025, 1, 1))])
def test_the_same_day_last_year(day: date, wanted: date) -> None:
    assert home_cards.same_day_last_year(day) == wanted


# ------------------------------------------------------------------ the numbers are the pages'

FIRST = date(2025, 1, 6)  # a Monday
LAST_DAY = (TODAY - FIRST).days


def two_years() -> list[tuple[int, str, float, float | None, int, float]]:
    """A run every fifth day, a swim every fourth, gym on every sixth: from January last year to today."""
    found: list[tuple[int, str, float, float | None, int, float]] = []
    for n in range(LAST_DAY + 1):
        if n % 5 == 0:
            found.append((n, "run", 30.0, 5000.3 + n, 1500 + n, 10.0))
        if n % 4 == 0:
            found.append((n, "swim", 20.0, 1500.7 + n, 1800 + n, 0.0))
        if n % 6 == 0:
            found.append((n, "strength", 15.0, None, 2400 + n, 0.0))
    return found


def show(athlete: Athlete, *keys: str) -> None:
    for key in keys:
        home_cards.set_card(athlete, key, True, now=NOW)


def cards_of(athlete: Athlete, now: datetime = NOW) -> home_cards.Cards:
    return home_read.home(athlete, now=now).cards


@pytest.mark.django_db
def test_the_numbers_of_a_sport_are_those_of_calendar_records_and_the_list(athlete: Athlete) -> None:
    plant_workouts(athlete, FIRST, two_years())
    marked = Activity.objects.of(athlete).filter(family="run").order_by("-start_time").first()
    assert marked is not None
    ActivityEdit.objects.create(athlete=athlete, activity=marked, not_training=True)
    show(athlete, "strength", "swim", "run", "ride")
    found = cards_of(athlete)
    assert [card.sport for card in found.cards if isinstance(card, SportCard)] == ["strength", "swim", "run"]
    assert found.choices == (("ride", True), ("run", True), ("swim", True), ("strength", True))
    weeks: dict[date, calendar_read.CalendarWeek] = {}
    for month in range(2, 5):
        weeks |= {w.start: w for w in calendar_read.month_grid(athlete, (2026, month), now=NOW).weeks}
    for card in found.cards:
        assert isinstance(card, SportCard)
        assert card.measure == ("moving_time" if card.sport == "strength" else "distance")
        # The bars: the Calendar's weeks, their workouts of the sport.
        assert [start for start, _ in card.weeks] == [MONDAY - n * WEEK for n in range(11, -1, -1)]
        for start, totals in card.weeks:
            listed = [w for d in weeks[start].days for w in d.workouts
                      if w.sport == card.sport and not w.not_training]
            assert totals == calendar_read.week_totals(tuple(listed))
        # And the page Records' weeks and years of the sport.
        scope = f"sport:{card.sport}"
        theirs = {t.first_day: t for t in records_read.totals(
            athlete, "week", card.weeks[0][0], TODAY, scope).totals}
        for start, totals in card.weeks:
            assert (totals.workouts, totals.distance_m, totals.moving_s) == (
                (t.count, t.distance_m, t.moving_s) if (t := theirs.get(start)) else (0, 0.0, 0))
        this, = records_read.totals(athlete, "year", TODAY, TODAY, scope).totals
        assert (card.this_year.workouts, card.this_year.distance_m, card.this_year.moving_s) == (
            this.count, this.distance_m, this.moving_s)
        assert card.this_year.workouts > 15
        # Last year up to 30 April: the list's workouts of those days.
        until = date(2025, 4, 30)
        then = [w for n in range(0, 480, 90)
                for w in activities_read.between(athlete, FIRST + timedelta(days=n),
                                                 FIRST + timedelta(days=n + 89)).items
                if w.sport == card.sport and not w.not_training and w.day <= until]
        last_year = card.last_year
        assert (last_year.year, last_year.through, last_year.workouts) == (2025, until, len(then))
        assert card.last_year.distance_m == pytest.approx(sum(w.distance_m or 0.0 for w in then), abs=1e-6)
        assert card.last_year.moving_s == sum(w.moving_s or 0 for w in then)
        # The last workout: the list's newest of the sport that counts.
        newest = next(w for w in activities_read.page(athlete, sport=card.sport).items if not w.not_training)
        assert card.latest == newest
        assert card.latest.id != marked.pk


@pytest.mark.django_db
def test_on_29_february_last_year_ends_on_the_28th(athlete: Athlete) -> None:
    plant_workouts(athlete, date(2027, 2, 27), [(n, "run", 1.0, 1000.0, 600, 0.0) for n in range(3)]
                   + [(367, "run", 1.0, 500.0, 600, 0.0)])
    show(athlete, "run")
    card, = cards_of(athlete, datetime(2028, 2, 29, 12, tzinfo=UTC)).cards
    assert isinstance(card, SportCard)
    assert (card.last_year.through, card.last_year.distance_m) == (date(2027, 2, 28), 2000.0)
    assert (card.this_year.through, card.this_year.distance_m) == (date(2028, 2, 29), 500.0)


@pytest.mark.django_db
def test_a_workout_waiting_for_its_numbers_is_counted_and_said(athlete: Athlete) -> None:
    plant_workouts(athlete, MONDAY, [(n, "swim", 10.0, 1000.0 + n, 900, 0.0) for n in range(2)])
    newest = Activity.objects.of(athlete).order_by("-start_time")[0]
    ActivityLoad.objects.of(athlete).filter(activity=newest).delete()
    BestEffort.objects.of(athlete).filter(activity=newest).delete()
    show(athlete, "swim")
    card, = cards_of(athlete).cards
    assert isinstance(card, SportCard)
    totals = card.weeks[-1][1]
    assert (totals.workouts, totals.pending, totals.distance_m) == (2, 1, 1000.0)
    assert (card.latest.id, card.latest.pending) == (newest.pk, True)


@pytest.mark.django_db
def test_a_sport_of_years_ago_still_has_its_card(athlete: Athlete) -> None:
    plant_workouts(athlete, date(2023, 1, 2), [(0, "ski", 10.0, 12_000.0, 900, 0.0)])
    plant_workouts(athlete, date(2023, 2, 2), [(0, "strength", 10.0, None, 900, 0.0)])
    show(athlete, "ski", "strength")
    ski, gym = cards_of(athlete).cards
    assert isinstance(ski, SportCard)
    assert isinstance(gym, SportCard)
    assert (ski.measure, gym.measure) == ("distance", "moving_time")
    assert (ski.this_year.workouts, ski.last_year.workouts, ski.latest.day) == (0, 0, date(2023, 1, 2))


def weigh(athlete: Athlete, *days_ago: int) -> None:
    for n in days_ago:
        weight.type_in(athlete, TODAY - timedelta(days=n), 70.0 + n / 100)


@pytest.mark.django_db
def test_the_weight_is_the_weight_pages(athlete: Athlete, clock_at: Callable[[datetime], None]) -> None:
    clock_at(NOW)
    weigh(athlete, *range(1, 100, 3))
    show(athlete, "weight")
    found = cards_of(athlete)
    card, = found.cards
    page = weight.read(athlete)
    assert isinstance(card, WeightCard)
    assert (card.day, card.kilograms) == (page.days[-1], page.kilograms[-1])
    assert card.four_weeks == page.four_weeks
    assert card.twelve_weeks is not None
    since, change = card.twelve_weeks
    assert since == TODAY - timedelta(days=85)  # 84 days before the last weight, of yesterday
    assert change == pytest.approx(page.smoothed[-1] - page.smoothed[page.days.index(since)])
    assert found.choices == (("weight", True),)


@pytest.mark.django_db
def test_too_few_weights_say_no_change(athlete: Athlete, clock_at: Callable[[datetime], None]) -> None:
    clock_at(NOW)
    weigh(athlete, 1)
    show(athlete, "weight")
    card, = cards_of(athlete).cards
    assert isinstance(card, WeightCard)
    assert (card.four_weeks, card.twelve_weeks) == (None, None)


# ------------------------------------------------------------------ what he says


def suggested(athlete: Athlete, now: datetime = NOW) -> tuple[str, bool] | None:
    found = cards_of(athlete, now).suggestion
    return None if found is None else (found.key, found.show)


@pytest.fixture
def swimmer(athlete: Athlete) -> Athlete:
    """Swims every week from January last year on, with a run in the same weeks."""
    plant_workouts(athlete, FIRST, [(n, "swim", 20.0, 1500.0, 1800, 0.0) for n in range(1, LAST_DAY + 200, 7)]
                   + [(n, "run", 20.0, 5000.0, 1800, 0.0) for n in range(2, LAST_DAY + 200, 14)])
    return athlete


@pytest.mark.django_db
def test_not_now_is_quiet_for_ninety_days_and_one_waits_for_the_other(swimmer: Athlete) -> None:
    assert suggested(swimmer) == ("swim", True)
    home_cards.not_now(swimmer, "swim", now=NOW)
    assert suggested(swimmer) == ("run", True)
    home_cards.not_now(swimmer, "run", now=NOW)
    assert suggested(swimmer) is None
    assert suggested(swimmer, NOW + timedelta(days=89)) is None
    assert suggested(swimmer, NOW + timedelta(days=90)) == ("swim", True)
    assert HomeCard.objects.of(swimmer).count() == 0


@pytest.mark.django_db
def test_a_card_by_hand_answers_its_suggestion(swimmer: Athlete) -> None:
    home_cards.not_now(swimmer, "run", now=NOW)
    home_cards.set_card(swimmer, "swim", True, now=NOW)
    assert suggested(swimmer) is None
    home_cards.set_card(swimmer, "swim", False, now=NOW + timedelta(days=2))
    assert cards_of(swimmer).cards == ()
    # Hidden by hand: not suggested again for 90 days from then.
    home_cards.not_now(swimmer, "run", now=NOW + timedelta(days=2))
    assert suggested(swimmer, NOW + timedelta(days=91)) is None
    assert suggested(swimmer, NOW + timedelta(days=92)) == ("swim", True)


@pytest.mark.django_db
def test_said_twice_changes_nothing(swimmer: Athlete, other_athlete: Athlete) -> None:
    show(swimmer, "swim", "run")
    rows = list(HomeCard.objects.of(swimmer).order_by("id").values_list("id", "key"))
    home_cards.set_card(swimmer, "swim", True, now=NOW + timedelta(days=50))
    assert list(HomeCard.objects.of(swimmer).order_by("id").values_list("id", "key")) == rows
    assert HomeSnooze.objects.of(swimmer).get(key="swim").at == NOW
    home_cards.set_card(swimmer, "ski", False, now=NOW)  # none there: nothing to say
    assert not HomeSnooze.objects.of(swimmer).filter(key="ski").exists()
    home_cards.not_now(swimmer, "swim", now=NOW + timedelta(days=3))
    home_cards.not_now(swimmer, "swim", now=NOW + timedelta(days=3))
    assert HomeSnooze.objects.of(swimmer).filter(key="swim").count() == 1
    assert not HomeCard.objects.of(other_athlete).exists()
    for refused in ("other", "weights", ""):
        with pytest.raises(ValueError, match="HOME_CARD_KEYS"):
            home_cards.set_card(swimmer, refused, True, now=NOW)
        with pytest.raises(ValueError, match="HOME_CARD_KEYS"):
            home_cards.not_now(swimmer, refused, now=NOW)


@pytest.mark.django_db
def test_a_card_shown_again_goes_to_the_end(swimmer: Athlete) -> None:
    show(swimmer, "swim", "run")
    home_cards.set_card(swimmer, "swim", False, now=NOW)
    show(swimmer, "swim")
    assert [c.sport for c in cards_of(swimmer).cards if isinstance(c, SportCard)] == ["run", "swim"]


@pytest.mark.django_db
def test_nothing_is_suggested_while_the_numbers_wait_or_a_sync_fails(
        swimmer: Athlete, clock_at: Callable[[datetime], None]) -> None:
    clock_at(NOW)
    weigh(swimmer, 1, 2, 3)
    assert suggested(swimmer) == ("swim", True)
    mark = RecordsRecomputeMark.objects.get_or_create(athlete=swimmer)[0]
    assert suggested(swimmer) == ("weight", True)  # it waits for no worker
    mark.delete()
    sync = GarminSync.objects.create(athlete=swimmer, enabled=True, result="key_rejected",
                                     failing_since=NOW - timedelta(days=2))
    assert suggested(swimmer) == ("weight", True)
    WithingsLink.objects.create(athlete=swimmer, mark="made-up", result="token_rejected",
                                failing_since=NOW - timedelta(days=2))
    assert suggested(swimmer) is None
    sync.delete()
    assert suggested(swimmer) == ("swim", True)


@pytest.mark.django_db
def test_not_training_is_no_routine(swimmer: Athlete) -> None:
    for pk in Activity.objects.of(swimmer).filter(family="swim").values_list("pk", flat=True):
        ActivityEdit.objects.create(athlete=swimmer, activity_id=pk, not_training=True)
    found = cards_of(swimmer)
    assert found.choices == (("run", False),)
    assert found.suggestion is not None
    assert found.suggestion.key == "run"


@pytest.mark.django_db
def test_every_athlete_has_his_own(swimmer: Athlete, other_athlete: Athlete) -> None:
    plant_workouts(other_athlete, MONDAY - 3 * WEEK,
                   [(7 * n, "swim", 1.0, 100.0, 900, 0.0) for n in range(4)])
    show(swimmer, "swim")
    home_cards.not_now(swimmer, "run", now=NOW)
    found = cards_of(other_athlete)
    assert (found.cards, found.choices) == ((), (("swim", False),))
    assert found.suggestion == Suggestion("swim", True, 4)
    show(other_athlete, "swim")
    mine, theirs = (cards_of(who).cards[0] for who in (swimmer, other_athlete))
    assert isinstance(mine, SportCard)
    assert isinstance(theirs, SportCard)
    assert mine.latest.id != theirs.latest.id
    assert theirs.this_year.workouts == 4 < mine.this_year.workouts


# ------------------------------------------------------------------ the tables


@pytest.mark.django_db
def test_the_database_keeps_one_row_a_key_and_only_known_keys(athlete: Athlete) -> None:
    show(athlete, "swim")
    for make in (lambda: HomeCard.objects.create(athlete=athlete, key="swim"),
                 lambda: HomeCard.objects.create(athlete=athlete, key="other"),
                 lambda: HomeSnooze.objects.create(athlete=athlete, key="swim", at=NOW),
                 lambda: HomeSnooze.objects.create(athlete=athlete, key="chess", at=NOW)):
        with pytest.raises(IntegrityError), transaction.atomic():
            make()
    card, snooze = HomeCard.objects.of(athlete).get(), HomeSnooze.objects.of(athlete).get()
    assert (str(card), str(snooze)) == (f"HomeCard {card.pk}", f"HomeSnooze {snooze.pk}")


TABLES = {"training_homecard", "training_homesnooze"}


@pytest.mark.django_db(transaction=True)
def test_migration_0020_goes_back_and_comes_again() -> None:
    from django.db.migrations.executor import MigrationExecutor

    athlete = Athlete.objects.create(email="back@example.invalid")
    show(athlete, "swim")
    BodyMeasurement.objects.create(athlete=athlete, source="typed", day=TODAY, kilograms=70)
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes("training")
    try:
        MigrationExecutor(connection).migrate([("training", "0019_progress")])
        assert not TABLES & set(connection.introspection.table_names())
        assert BodyMeasurement.objects.of(athlete).count() == 1  # nothing else is touched
        MigrationExecutor(connection).migrate(latest)
        assert set(connection.introspection.table_names()) >= TABLES
        assert HomeCard.objects.of(athlete).count() == 0
        show(athlete, "swim")
    finally:
        MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("release", ["this one", "the one before"])
def test_the_rows_go_with_the_athlete(athlete: Athlete, other_athlete: Athlete, release: str) -> None:
    """The release before doesn't know the tables: it deletes the athlete's row, and the database the rest."""
    show(athlete, "swim", "weight")
    show(other_athlete, "swim")
    if release == "this one":
        athlete.delete()
    else:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM core_athlete WHERE id = %s", [athlete.pk])
    assert list(HomeCard.objects.values_list("athlete_id", "key")) == [(other_athlete.pk, "swim")]
    assert list(HomeSnooze.objects.values_list("athlete_id", "key")) == [(other_athlete.pk, "swim")]
    with pytest.raises(IntegrityError):  # and none without an athlete
        HomeCard.objects.create(athlete_id=0, key="swim")
