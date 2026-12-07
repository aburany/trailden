"""Fitness, fatigue and form, per sport and as the classic single number.

The steps (see the README, "Fitness, fatigue and form"):

    records = [LoadRecord.of(load, utc_offset_min, ref) ...]   # one per workout: start, offset, sport, points
    daily = daily_load(records, home, until)                   # points per local day and family
    run = run_model(daily, settings)                           # fitness, fatigue, form: "all" and per sport
    rows = rows_of(run)                                        # long, narrow rows, each with its explanation
    text = explain_en(rows[0])                                 # the explanation as a sentence
    parts = contributions(daily, day, "sport:run", "fitness")  # what each workout adds to one value

A series is continued from a stored day instead of being run from the start:

    state = state_from_rows(rows_of_the_day_before)            # or run.state_at(day)
    later = continue_model(state, daily_load(records, home, until, since=next_day), settings)
"""

from trailden_engine.fitness.contributions import Contribution, Explained, contributions
from trailden_engine.fitness.daily import DailyLoad, LoadRecord, daily_load, first_moved_day
from trailden_engine.fitness.model import (
    FORM_TODAY,
    FORM_YESTERDAY,
    GAIN_EXPONENTIAL,
    GAIN_ONE_OVER_DAYS,
    KEY_FATIGUE,
    KEY_FITNESS,
    KEY_FORM,
    KEY_LOAD,
    KEYS,
    REASON_NOT_ENOUGH_FITNESS,
    SCOPE_ALL,
    FitnessRun,
    FitnessSettings,
    ModelState,
    continue_model,
    family_of,
    fatigue_weight,
    fitness_weight,
    run_model,
    sport_scope,
)
from trailden_engine.fitness.rows import (
    CODE_AVERAGE,
    CODE_DAILY_LOAD,
    CODE_FORM_PERCENT,
    CODE_FORM_POINTS,
    MetricRow,
    explain_en,
    rows_of,
    state_from_rows,
)

__all__ = [
    "CODE_AVERAGE", "CODE_DAILY_LOAD", "CODE_FORM_PERCENT", "CODE_FORM_POINTS", "FORM_TODAY",
    "FORM_YESTERDAY", "GAIN_EXPONENTIAL", "GAIN_ONE_OVER_DAYS", "KEYS", "KEY_FATIGUE", "KEY_FITNESS",
    "KEY_FORM", "KEY_LOAD", "REASON_NOT_ENOUGH_FITNESS", "SCOPE_ALL", "Contribution", "DailyLoad",
    "Explained", "FitnessRun", "FitnessSettings", "LoadRecord", "MetricRow", "ModelState", "continue_model",
    "contributions", "daily_load", "explain_en", "family_of", "fatigue_weight", "first_moved_day",
    "fitness_weight", "rows_of", "run_model", "sport_scope", "state_from_rows",
]
