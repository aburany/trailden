"""Metric rows: a model run as long, narrow rows, one per day, scope and key.

``MetricRow(date, scope, key, value, low, high, model_version, explanation)`` maps onto the web app's
``MetricSnapshot`` columns one to one, and fits them: ``scope`` at most 32 characters, ``key`` at most 64,
``model_version`` at most 32, ``value`` always a number.

- scope ``all`` (the classic number, all sports summed) or ``sport:<family>``;
- key ``load``, ``fitness``, ``fatigue`` or ``form``. The classic form is in points, a sport's in percent;
- ``low`` and ``high`` are None for now.

**No value, no row.** A sport's form has no value while its fitness is under the floor: that day has no
``form`` row for the sport. Its ``fitness`` row of the same day says so: its explanation holds
``"form": "not_enough_fitness"``. Every fitness, fatigue and form row also says whether the history behind
it is long enough (``"settled"``, with ``"history_days"`` and ``"needs_days"``).

An explanation is data: a fixed code and numbers, never a sentence and never anything from a file.
``explain_en`` turns it into English. A row's explanation holds only what one step of the model knows (the
value of the day before, what the day counted as), so a series continued from a stored state gives the very
same rows as a full run. Which workouts a value is made of is ``contributions``.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from trailden_engine.errors import Stage
from trailden_engine.fitness.daily import is_day
from trailden_engine.fitness.model import (
    FORM_YESTERDAY,
    KEY_FATIGUE,
    KEY_FITNESS,
    KEY_FORM,
    KEY_LOAD,
    KEYS,
    MODEL_VERSION_MAX,
    REASON_NOT_ENOUGH_FITNESS,
    STRENGTH,
    FitnessRun,
    ModelState,
    family_of,
)
from trailden_engine.load.serial import (
    expect,
    finite,
    guard,
    guard_from_dict,
    invalid,
    is_number,
    opt_float,
    req_float,
    req_str,
)

SCOPE_MAX = 32  # the widths of the web app's columns
KEY_MAX = 64

CODE_DAILY_LOAD = "daily_load"  # a load row: the points of the day
CODE_AVERAGE = "weighted_average"  # a fitness or fatigue row
CODE_FORM_POINTS = "form_points"  # the classic form: fitness minus fatigue
CODE_FORM_PERCENT = "form_percent"  # a sport's form: that difference as a percentage of its fitness

_SPORT_WORDS: dict[str, str] = {
    "ride": "cycling", "run": "running", "swim": "swimming", "walk_hike": "walking and hiking",
    "ski": "skiing", "row": "rowing", "other": "other sports", "multisport": "multisport",
    "strength": "strength",
}


def _is_plain(value: object) -> bool:
    """Only what JSON holds: text, numbers, true, false, null, lists, and dicts with text keys."""
    if value is None or isinstance(value, (str, bool, int, float)):
        return True
    if isinstance(value, (list, tuple)):
        return all(_is_plain(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(k, str) and _is_plain(v) for k, v in value.items())
    return False


def _strict(value: Any) -> Any:
    """A copy for strict JSON: NaN and infinity become None."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (list, tuple)):
        return [_strict(item) for item in value]
    if isinstance(value, dict):
        return {key: _strict(item) for key, item in value.items()}
    return value


@dataclass(frozen=True)
class MetricRow:
    """One number of one day. The fields are the web app's ``MetricSnapshot`` columns."""

    date: dt.date
    scope: str
    key: str
    value: float
    low: float | None
    high: float | None
    model_version: str
    explanation: dict[str, Any]

    def __post_init__(self) -> None:
        expect(is_day(self.date) and isinstance(self.scope, str) and 0 < len(self.scope) <= SCOPE_MAX
               and isinstance(self.key, str) and 0 < len(self.key) <= KEY_MAX and is_number(self.value)
               and (self.low is None or is_number(self.low)) and (self.high is None or is_number(self.high))
               and isinstance(self.model_version, str) and 0 < len(self.model_version) <= MODEL_VERSION_MAX
               and isinstance(self.explanation, dict) and _is_plain(self.explanation), Stage.FITNESS)

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date.isoformat(), "scope": self.scope, "key": self.key, "value": float(self.value),
            "low": finite(self.low), "high": finite(self.high), "model_version": self.model_version,
            "explanation": _strict(self.explanation),
        }

    @staticmethod
    @guard_from_dict(Stage.FITNESS)
    def from_dict(data: Mapping[str, Any]) -> MetricRow:
        explanation = data["explanation"]
        if not isinstance(explanation, dict):
            raise TypeError("a dict expected")
        return MetricRow(
            date=dt.date.fromisoformat(req_str(data["date"])), scope=req_str(data["scope"]),
            key=req_str(data["key"]), value=req_float(data["value"]), low=opt_float(data["low"]),
            high=opt_float(data["high"]), model_version=req_str(data["model_version"]),
            explanation=dict(explanation))


@guard(Stage.FITNESS)
def rows_of(run: FitnessRun, *, since: dt.date | None = None,
            until: dt.date | None = None) -> list[MetricRow]:
    """The rows of a run, day by day, each day's in the order of the scopes and of ``KEYS``.

    ``since`` and ``until`` keep only the days from the one to the other (both included): for a run that
    covers more days than are to be written, or to write a long history in parts."""
    expect(isinstance(run, FitnessRun) and (since is None or is_day(since))
           and (until is None or is_day(until)), Stage.FITNESS)
    s = run.settings
    version = run.model_version
    one_day = dt.timedelta(days=1)
    first = 0 if since is None else max((since - run.first_day).days, 0)
    last = run.days - 1 if until is None else min((until - run.first_day).days, run.days - 1)
    families = [family_of(scope) for scope in run.scopes]
    load, activities = run.load.tolist(), run.activities.tolist()
    fitness_input, fatigue_input = run.fitness_input.tolist(), run.fatigue_input.tolist()
    fitness, fatigue, form = run.fitness.tolist(), run.fatigue.tolist(), run.form.tolist()
    form_fitness, form_fatigue = run.form_fitness.tolist(), run.form_fatigue.tolist()
    start = [run.before.values.get(scope, (0.0, 0.0)) for scope in run.scopes]
    fitness_gain, fatigue_gain = s.gain_of(s.fitness_days), s.gain_of(s.fatigue_days)
    yesterday = s.form_day == FORM_YESTERDAY
    needs = {key: float(s.settle_days(key)) for key in (KEY_FITNESS, KEY_FATIGUE, KEY_FORM)}
    history_before = (run.first_day - run.history_first_day).days  # days of history before the run's first

    rows: list[MetricRow] = []
    for d in range(first, last + 1):
        day = run.first_day + one_day * d
        behind = history_before + d + 1
        behind_form = behind - 1 if yesterday else behind
        for j, scope in enumerate(run.scopes):
            family = families[j]
            sport = family is not None
            own = load[d][j]
            told: dict[str, Any] = {"code": CODE_DAILY_LOAD, "activities": activities[d][j]}
            if sport:
                told["fitness_input"] = fitness_input[d][j]
                told["fatigue_input"] = fatigue_input[d][j]
            rows.append(MetricRow(day, scope, KEY_LOAD, own, None, None, version, told))

            has_form = not math.isnan(form[d][j])
            for key, series, counted, gain, days, at in (
                    (KEY_FITNESS, fitness, fitness_input, fitness_gain, s.fitness_days, 0),
                    (KEY_FATIGUE, fatigue, fatigue_input, fatigue_gain, s.fatigue_days, 1)):
                told = {
                    "code": CODE_AVERAGE, "time_constant_days": float(days), "gain": gain,
                    "previous": series[d - 1][j] if d > 0 else start[j][at], "input": counted[d][j],
                    "own": own, "history_days": behind, "needs_days": needs[key],
                    "settled": behind >= needs[key],
                }
                if sport:
                    if key == KEY_FATIGUE:
                        told["cross_weight"] = float(s.cross_fatigue)
                    else:
                        told["cross_weight"] = 0.0 if family == STRENGTH else float(s.cross_fitness)
                        if not has_form:
                            told["form"] = REASON_NOT_ENOUGH_FITNESS
                            told["min_fitness"] = float(s.min_fitness_for_form)
                rows.append(MetricRow(day, scope, key, series[d][j], None, None, version, told))

            if has_form:
                told = {
                    "code": CODE_FORM_PERCENT if sport else CODE_FORM_POINTS, "from": s.form_day,
                    "fitness": form_fitness[d][j], "fatigue": form_fatigue[d][j],
                    "history_days": behind_form, "needs_days": needs[KEY_FORM],
                    "settled": behind_form >= needs[KEY_FORM],
                }
                rows.append(MetricRow(day, scope, KEY_FORM, form[d][j], None, None, version, told))
    return rows


@guard(Stage.FITNESS)
def state_from_rows(rows: Iterable[MetricRow]) -> ModelState:
    """The state of one day from that day's stored rows: what ``continue_model`` goes on from.

    Give it every row of the day (all scopes; other keys are ignored). Refused (``invalid_input``) when the
    rows are of several days or of several model versions, or a scope lacks its fitness or its fatigue."""
    found = list(rows)
    expect(bool(found) and all(isinstance(row, MetricRow) for row in found), Stage.FITNESS)
    mine = [row for row in found if row.key in (KEY_FITNESS, KEY_FATIGUE)]
    days = {row.date for row in mine}
    versions = {row.model_version for row in mine}
    history = {row.explanation.get("history_days") for row in mine}
    expect(len(days) == 1 and len(versions) == 1 and len(history) == 1, Stage.FITNESS)
    (day,), (version,), (behind,) = days, versions, history
    if isinstance(behind, bool) or not isinstance(behind, int) or behind < 1:
        raise invalid(Stage.FITNESS)
    fitness = {row.scope: float(row.value) for row in mine if row.key == KEY_FITNESS}
    fatigue = {row.scope: float(row.value) for row in mine if row.key == KEY_FATIGUE}
    expect(set(fitness) == set(fatigue) and len(fitness) + len(fatigue) == len(mine), Stage.FITNESS)
    values = {scope: (fitness[scope], fatigue[scope]) for scope in fitness}
    return ModelState(day, day - dt.timedelta(days=behind - 1), values, version)


def _number(value: object) -> float:
    """A number out of an explanation. A row whose explanation lacks one it should have is refused."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise invalid(Stage.FITNESS)
    return float(value)


def _n(value: object) -> str:
    """A number to one decimal (never "-0.0")."""
    text = f"{_number(value):.1f}"
    return "0.0" if text == "-0.0" else text


def _whole(value: object) -> str:
    """A count of days: without a decimal when it has none."""
    number = _number(value)
    return str(int(number)) if number == int(number) else f"{number:.1f}"


def _thin(told: Mapping[str, Any]) -> str:
    if told.get("settled") is not False:
        return ""
    behind = _whole(told.get("history_days"))
    return (f" Not enough data yet: the history behind it is {behind} {'day' if behind == '1' else 'days'}"
            f" long and it needs about {_whole(told.get('needs_days'))}; until then it reads too low.")


@guard(Stage.FITNESS)
def explain_en(row: MetricRow) -> str:
    """The row's explanation as one or two English sentences. Says "not enough data" when the history is too
    short to trust the number."""
    expect(isinstance(row, MetricRow) and row.key in KEYS, Stage.FITNESS)
    told = row.explanation
    family = family_of(row.scope)
    sport = _SPORT_WORDS[family] if family is not None else None
    whose = f"{sport} " if sport else ""
    code = told.get("code")

    if row.key == KEY_LOAD:
        expect(code == CODE_DAILY_LOAD, Stage.FITNESS)
        count = int(_number(told.get("activities")))
        workouts = "1 workout" if count == 1 else f"{count} workouts"
        if sport is None:
            return ("No workout on this day: load 0." if not count
                    else f"Load {_n(row.value)} from {workouts}, all sports together.")
        first = (f"No {sport} on this day: load 0." if not count
                 else f"Load {_n(row.value)} from {workouts} ({sport}).")
        return (f"{first} With the other sports counted in part, the day counts as"
                f" {_n(told.get('fitness_input'))} for {sport} fitness and"
                f" {_n(told.get('fatigue_input'))} for {sport} fatigue.")

    if row.key in (KEY_FITNESS, KEY_FATIGUE):
        expect(code == CODE_AVERAGE, Stage.FITNESS)
        what = "Fitness" if row.key == KEY_FITNESS else "Fatigue"
        title = f"{whose}{what.lower()}".capitalize() if sport else what
        text = (f"{title} {_n(row.value)}: the average daily load of about the last"
                f" {_whole(told.get('time_constant_days'))} days, in which recent days count more."
                f" It was {_n(told.get('previous'))} the day before, and this day's load counts as"
                f" {_n(told.get('input'))}")
        if sport is None:
            text += " (all sports together)."
        elif row.key == KEY_FITNESS and family == STRENGTH:
            text += " (strength only: other sports add nothing to it)."
        else:
            others = "the other endurance sports" if row.key == KEY_FITNESS else "all other sports"
            text += (f" ({_n(told.get('own'))} of {sport}, plus {_number(told.get('cross_weight')):g}"
                     f" x {others}).")
        text += _thin(told)
        if told.get("form") == REASON_NOT_ENOUGH_FITNESS:
            text += (f" No form is shown for this day: not enough data (it needs a {sport} fitness of at"
                     f" least {_n(told.get('min_fitness'))}).")
        return text

    expect(code in (CODE_FORM_POINTS, CODE_FORM_PERCENT), Stage.FITNESS)
    percent = code == CODE_FORM_PERCENT
    title = f"{whose}form".capitalize() if sport else "Form"
    amount = f"{_n(row.value)} %" if percent else _n(row.value)
    if told.get("from") == FORM_YESTERDAY:
        made = (f"the day before's fitness {_n(told.get('fitness'))} minus the day before's fatigue"
                f" {_n(told.get('fatigue'))}")
        when = ": how fresh the day starts."
    else:
        made = f"fitness {_n(told.get('fitness'))} minus fatigue {_n(told.get('fatigue'))} of the same day"
        when = ": how fresh the day ends."
    share = ", as a percentage of that fitness" if percent else ""
    return f"{title} {amount}: {made}{share}{when}{_thin(told)}"


__all__ = [
    "CODE_AVERAGE", "CODE_DAILY_LOAD", "CODE_FORM_PERCENT", "CODE_FORM_POINTS", "KEY_MAX", "SCOPE_MAX",
    "MetricRow", "explain_en", "rows_of", "state_from_rows",
]
