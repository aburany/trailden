"""The import of a ResMed card (``trailden-web import_card``): what a dry run and a real one say.

The card is read by the engine (``readers.resmed``), its nights are stored by ``nights``. This is the report
between them: **counts of nights, and fixed words**. Never a date, a time, a length of use, how often the mask
came off, a number of events, an average, a serial number or a setting. What we take for granted about the
card is counted in nights that fit (``readers.resmed_checks``), so the report says whether we read it right
and not how he sleeps. The summary's days are counted only where they don't fit: how many there are, seen from
the day he pastes this, would be the date the summary begins.
"""

from __future__ import annotations

from collections import Counter
from datetime import tzinfo
from pathlib import Path

from trailden_engine.readers.resmed import KIND_LABELS, CardError, CardReading, read_card
from trailden_engine.readers.resmed_checks import CardChecks, Fit, check, share
from trailden_engine.version import ENGINE_VERSION
from trailden_web.training.importers.strava import ImportRefused
from trailden_web.training.nights import Decision

TITLE = "TRAILDEN CARD IMPORT"
_NONE = "none"
Lines = list[tuple[str, int | str]]


def analyse(folder: Path, home: tzinfo) -> CardReading:
    """Read the unpacked card. ``ImportRefused`` with a fixed code when it can't be one card."""
    try:
        return read_card(folder, home)
    except CardError as error:
        raise ImportRefused(error.code.value) from None


def report(reading: CardReading, decision: Decision | None, *, number: int, real: bool) -> str:
    """``decision`` None: no athlete yet (a dry run before the first login)."""
    checks = check(reading.nights)
    mode = "REAL" if real else "DRY RUN"
    title = f"{TITLE}, {mode}: archive #{number}, engine {ENGINE_VERSION}."
    out = [title if real else f"{title} Nothing was written."]
    sections: list[tuple[str, Lines]] = [
        ("the card", _card(reading, checks)),
        ("the nights in the app" if real else "the nights in the app, if this card were imported",
         _stored(decision)),
        ("what we take for granted about the card, and how many nights show it", _checks(reading, checks)),
    ]
    for title, lines in sections:
        out.extend(["", title, *(f"  {label}: {value}" for label, value in lines)])
    out.extend(["", _verdict(reading, decision, real)])
    return "\n".join(out)


def _codes(counter: Counter[str]) -> str:
    return ", ".join(f"{code} {count}" for code, count in sorted(counter.items())) or _NONE


def _card(reading: CardReading, checks: CardChecks) -> Lines:
    return [
        ("night folders", reading.night_folders),
        ("night folders without a recording", reading.empty_folders),
        ("nights read", len(reading.nights)),
        ("nights left out, by code", _codes(reading.nights_left_out)),
        ("nights read, but not everything of them", checks.not_whole),
        ("nights with the mask on more than once", share(checks.several_uses, len(reading.nights))),
        ("files left out, by code", _codes(reading.files_left_out)),
        ("files used as far as they go, by code", _codes(reading.files_cut_short)),
        ("the machine's own summary",
         reading.summary_problem or ("read" if reading.summary_days else "empty")),
    ]


def _stored(decision: Decision | None) -> Lines:
    if decision is None:
        return [("not compared", "nobody has logged in yet")]
    return [
        ("new", len(decision.new)),
        ("replaced (this card knows more of them)", len(decision.replaced)),
        ("the same", decision.same),
        ("kept as they are (this card knows less of them)", decision.card_knows_less),
        ("kept as they are (this card knows more of one thing and less of another)",
         decision.each_knows_something),
        ("not on this card (they stay)", decision.not_on_the_card),
    ]


def _fit(label: str, fit: Fit, near: str, nearly: str) -> tuple[str, str]:
    said = f"{near} {fit.near}, {nearly} {fit.nearly}, further {fit.further}"
    return label, said + (f", not compared {fit.not_compared}" if fit.not_compared else "")


def _checks(reading: CardReading, checks: CardChecks) -> Lines:
    per_hour = ("to 0.1", "to 0.5")
    minutes = ("to a minute", "to 5 minutes")
    lines: Lines = [
        ("days of the machine's summary whose Date doesn't read as a day",
         reading.summary_days - reading.summary_days_dated),
        ("... or isn't the day its place in the file says",
         reading.summary_days_dated - reading.summary_days_in_place),
        ("nights without a day in the summary", checks.without_a_summary_day),
        ("nights whose day in the summary has no leak", checks.without_a_leak),
        _fit("our hours of use and its Duration", checks.hours, *minutes),
        _fit("our events per hour and its AHI", checks.per_hour, *per_hour),
        _fit("our events per hour of its Duration and its AHI", checks.per_machine_hour, *per_hour),
    ]
    lines.extend(_fit(f"our {kind.value.replace('_', ' ')} per hour and its {KIND_LABELS[kind]}", fit,
                      *per_hour) for kind, fit in checks.by_kind.items())
    lines.extend([
        _fit("all its MaskOn times and the start of a recording", checks.mask_on, *minutes),
        _fit("all recordings and the start of an event file", checks.event_files, *minutes),
        ("nights with a recording that starts outside noon to noon", checks.outside_noon_to_noon),
        ("nights with recordings that overlap", checks.overlapping_uses),
        ("nights with an event while the mask was off", checks.events_outside_the_uses),
        ("the time of an event is", checks.event_time_is),
    ])
    return lines


def _verdict(reading: CardReading, decision: Decision | None, real: bool) -> str:
    every = reading.night_folders - reading.empty_folders == len(reading.nights)
    said = ("Every night folder with a recording was read." if every else
            "NOT every night folder with a recording was read: see the codes above.")
    if real and decision is not None:
        wrote = bool(decision.new or decision.replaced)
        said += (" The nights are stored." if wrote else " Nothing new: this run wrote nothing.")
    return said

