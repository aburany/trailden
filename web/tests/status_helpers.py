"""Shared by the status tests: the shape every value of the status report must have."""

from __future__ import annotations

import re

from trailden_web.report import REPORT_KEYS, REPORT_TITLE, Problem

_CODES = "|".join(problem.value for problem in Problem)

# The shape each value must have, whatever the input. A leak test checks real reports against it too.
VALUE_SHAPES = {
    "status": r"ok|not ok",
    "version": r"unknown|[0-9][0-9A-Za-z.+!-]{0,31}",
    "release": r"unknown|v[0-9]+\.[0-9]+\.[0-9]+",
    "time_utc": r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}",
    "database": r"ok|not ok",
    "migrations_unapplied": r"unknown|[0-9]+",
    "worker_last_seen": r"unknown|never|[0-9]+ min ago",
    "jobs_queued": r"unknown|[0-9]+",
    "jobs_failed": r"unknown|[0-9]+",
    "data_free_gb": r"unknown|[0-9]+",
    "login_configured": r"yes|no",
    "tunnel": r"running|not running|not set up|unknown",
    "problems": rf"none|(?:{_CODES})(?:, (?:{_CODES}))*",
}


def parse_report(text: str) -> dict[str, str]:
    """The report as {key: value}. Fails unless it is exactly the title and the fixed keys, in order."""
    assert text.endswith("\n")
    first, *rest = text.splitlines()
    assert first == REPORT_TITLE
    pairs = [line.split(": ", 1) for line in rest]
    assert [pair[0] for pair in pairs] == list(REPORT_KEYS)
    assert all(len(pair) == 2 for pair in pairs)
    return {key: value for key, value in pairs}


def assert_shapes(values: dict[str, str]) -> None:
    assert set(values) == set(VALUE_SHAPES)
    for key, value in values.items():
        assert re.fullmatch(VALUE_SHAPES[key], value), (key, value)
