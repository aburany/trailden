"""The page "Weight" (``api/weight.py``, ``training/weight.py``): which weight a day has, typing one in, and
the migration. Every weight is made up."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from api_helpers import ApiClient
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext

from trailden_web.core.models import Athlete
from trailden_web.training.days import set_home_zone
from trailden_web.training.models import BodyMeasurement, WithingsLink

NOW = datetime(2026, 12, 20, 22, 30, tzinfo=UTC)  # 23:30 in Budapest
TODAY = date(2026, 12, 20)


@pytest.fixture(autouse=True)
def _the_clock(clock_at: Callable[[datetime], None]) -> None:
    clock_at(NOW)


def body(answer: Any, status: int = 200) -> Any:
    assert answer.status_code == status, answer.content
    return json.loads(answer.content)


def page(api: ApiClient) -> Any:
    return body(api.get("weight"))


def type_in(api: ApiClient, day: object, kilograms: object, status: int = 200) -> Any:
    return body(api.call("put", "weight/typed", {"day": day, "kilograms": kilograms}), status)


def remove(api: ApiClient, day: str, status: int = 200) -> Any:
    return body(api.call("delete", f"weight/typed?day={day}"), status)


def weighed(athlete: Athlete, number: int, at: datetime, kilograms: str) -> None:
    BodyMeasurement.objects.create(athlete=athlete, source="withings", source_id=number, measured_at=at,
                                   kilograms=Decimal(kilograms))


def shown(found: Any) -> dict[str, float]:
    return dict(zip(found["days"], found["kilograms"], strict=True))


def test_no_weight_yet(api: ApiClient) -> None:
    assert page(api) == {"today": "2026-12-20", "days": [], "kilograms": [], "smoothed": [],
                         "line_starts": [], "typed": [], "four_weeks": None, "a_year": None}


def test_a_weight_typed_in_corrected_and_removed(api: ApiClient) -> None:
    assert shown(type_in(api, "2026-12-19", 71.4)) == {"2026-12-19": 71.4}
    assert shown(type_in(api, "2026-12-19", 71)) == {"2026-12-19": 71.0}
    found = type_in(api, "2026-12-20", 72.25)
    assert (found["smoothed"], found["typed"]) == ([71.0, 71.625], ["2026-12-19", "2026-12-20"])
    assert shown(remove(api, "2026-12-19")) == {"2026-12-20": 72.25}
    assert remove(api, "2026-12-19", 404) == {"code": "not_found"}


def test_his_own_word_wins_and_then_the_first_of_the_day(api: ApiClient, owner: Athlete) -> None:
    morning = datetime(2026, 12, 18, 6, tzinfo=UTC)
    weighed(owner, 2, morning + timedelta(hours=12), "72.300")
    weighed(owner, 1, morning, "71.400")
    assert shown(page(api)) == {"2026-12-18": 71.4}
    assert shown(type_in(api, "2026-12-18", 71.9)) == {"2026-12-18": 71.9}
    assert shown(remove(api, "2026-12-18")) == {"2026-12-18": 71.4}  # the scale's counts again


def test_the_day_is_the_one_in_his_home_zone(api: ApiClient, owner: Athlete) -> None:
    weighed(owner, 1, datetime(2026, 12, 18, 23, 30, tzinfo=UTC), "71.400")
    assert shown(page(api)) == {"2026-12-19": 71.4}
    set_home_zone(owner, "America/New_York")
    assert shown(page(api)) == {"2026-12-18": 71.4}
    # Winter and summer time each at its own instant.
    set_home_zone(owner, "Europe/Budapest")
    weighed(owner, 2, datetime(2026, 7, 1, 22, 30, tzinfo=UTC), "73.000")
    assert "2026-07-02" in shown(page(api))


def test_the_change_over_four_weeks_and_a_year(api: ApiClient) -> None:
    for day, kilograms in (("2025-12-21", 75), ("2026-11-22", 72.5), ("2026-12-20", 71)):
        type_in(api, day, kilograms)
    found = page(api)
    assert found["four_weeks"] == {"since": "2026-11-22", "kilograms": -1.5}
    assert found["a_year"] == {"since": "2025-12-21", "kilograms": -4.0}
    assert found["line_starts"] == ["2025-12-21", "2026-11-22", "2026-12-20"]


@pytest.mark.parametrize(("day", "kilograms", "code", "field"), [
    ("2026-12-21", 71, "day_refused", "day"), ("1969-12-31", 71, "day_refused", "day"),
    ("2026-02-30", 71, "day_refused", "day"), ("2026-12-20", 19.9, "value_out_of_range", "kilograms"),
    ("2026-12-20", 400.1, "value_out_of_range", "kilograms"),
    ("2026-12-20", -71, "value_out_of_range", "kilograms"), ("20261220", 71, "invalid_request", "day"),
    ("2026-12-20", "71", "invalid_request", "kilograms"),
    ("2026-12-20", True, "invalid_request", "kilograms"),
    ("2026-12-20", None, "invalid_request", "kilograms"), (None, 71, "invalid_request", "day"),
])
def test_what_cannot_be_is_refused_at_its_field(api: ApiClient, day: object, kilograms: object, code: str,
                                                field: str, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        found = type_in(api, day, kilograms, 422)
    assert found["code"] == code
    assert found["detail"][0]["loc"][-1] == field
    assert "71" not in json.dumps(found)
    assert "71" not in caplog.text
    assert "2026-12" not in caplog.text
    assert not BodyMeasurement.objects.exists()


def test_infinity_and_other_keys_are_refused(api: ApiClient) -> None:
    for kilograms in (float("inf"), float("nan"), 1e308):
        answer = api.call("put", "weight/typed", {"day": "2026-12-20", "kilograms": kilograms})
        assert answer.status_code in (400, 422)
    refused = api.call("put", "weight/typed", {"day": "2026-12-20", "kilograms": 71, "source": "withings"})
    assert refused.status_code == 422
    assert not BodyMeasurement.objects.exists()


def test_today_is_his_today(api: ApiClient, owner: Athlete, clock_at: Callable[[datetime], None]) -> None:
    clock_at(datetime(2026, 12, 20, 23, 30, tzinfo=UTC))  # already the 21st in Budapest
    assert type_in(api, "2026-12-21", 71)["today"] == "2026-12-21"
    set_home_zone(owner, "America/New_York")
    type_in(api, "2026-12-21", 72, 422)


def test_another_athletes_weights_are_never_shown_or_removed(api: ApiClient,
                                                             other_athlete: Athlete) -> None:
    BodyMeasurement.objects.create(athlete=other_athlete, source="typed", day=TODAY, kilograms=Decimal(55))
    assert page(api)["days"] == []
    remove(api, "2026-12-20", 404)
    type_in(api, "2026-12-20", 71)
    assert BodyMeasurement.objects.of(other_athlete).get().kilograms == 55


def test_the_page_asks_the_database_twice_however_long_the_history(api: ApiClient, owner: Athlete) -> None:
    def asked() -> int:
        with CaptureQueriesContext(connection) as queries:
            page(api)
        return len(queries)

    few = asked()
    BodyMeasurement.objects.bulk_create(BodyMeasurement(
        athlete=owner, source="withings", source_id=number, kilograms=Decimal(70),
        measured_at=NOW - timedelta(days=number, hours=10)) for number in range(1, 1900))
    with CaptureQueriesContext(connection) as queries:
        found = page(api)
    assert len(found["days"]) == 1899
    assert len(queries) == few
    assert sum("training_" in one["sql"] for one in queries.captured_queries) == 2


# ------------------------------------------------------------------ the tables


def refused(**values: Any) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        BodyMeasurement.objects.create(**values)


def test_the_database_itself_refuses_what_cannot_be(owner: Athlete, other_athlete: Athlete) -> None:
    kilograms = Decimal(71)
    typed = {"athlete": owner, "source": "typed", "day": TODAY, "kilograms": kilograms}
    scale = {"athlete": owner, "source": "withings", "source_id": 1, "measured_at": NOW,
             "kilograms": kilograms}
    for values in (typed, scale):
        BodyMeasurement.objects.create(**values)
        refused(**values)  # twice
        refused(**(values | {"kilograms": Decimal(5), "day": None, "source_id": 9}))
        BodyMeasurement.objects.create(**(values | {"athlete": other_athlete}))
    refused(**(typed | {"day": None}))
    refused(**(typed | {"day": date(2026, 1, 1), "source_id": 7}))
    refused(**(scale | {"source_id": 8, "measured_at": None}))
    with pytest.raises(IntegrityError), transaction.atomic():
        WithingsLink.objects.create(athlete=owner, result="71.4 kg")


def test_nothing_of_it_is_in_a_text_of_the_row(owner: Athlete) -> None:
    row = BodyMeasurement.objects.create(athlete=owner, source="typed", day=TODAY, kilograms=Decimal("71.4"))
    assert str(row) == f"BodyMeasurement {row.pk}"
    assert str(WithingsLink(pk=3, mark="secret")) == "WithingsLink 3"


@pytest.mark.django_db(transaction=True)
def test_the_migration_forward_back_and_forward() -> None:
    from django.db.migrations.executor import MigrationExecutor

    def tables() -> set[str]:
        with connection.cursor() as cursor:
            return {name for name in connection.introspection.table_names(cursor)
                    if name in ("training_bodymeasurement", "training_withingslink")}

    athlete = Athlete.objects.create(email="back@example.invalid")
    BodyMeasurement.objects.create(athlete=athlete, source="typed", day=TODAY, kilograms=Decimal(71))
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes("training")
    try:
        MigrationExecutor(connection).migrate([("training", "0014_records_choice")])
        assert tables() == set()
        assert Athlete.objects.filter(pk=athlete.pk).exists()
        MigrationExecutor(connection).migrate(latest)
        assert len(tables()) == 2
        assert not BodyMeasurement.objects.exists()
    finally:
        MigrationExecutor(connection).migrate(latest)
