"""The thresholds an athlete set, between the database and the engine's types. Reading and writing only.

A row of ``ThresholdEntry`` is the engine's ``ThresholdEntry`` field for field, and a ``Dismissal`` row the
engine's ``Dismissal``: a round trip gives back equal objects. The engine checks every rule (one value per
key and instant, a threshold heart rate under its max) before anything is written.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import datetime

from trailden_engine.load import Dismissal as EngineDismissal
from trailden_engine.load import ThresholdEntry as EngineEntry
from trailden_engine.load import ThresholdHistory, build_history
from trailden_engine.load.codes import Confidence
from trailden_engine.load.thresholds import ALL_KEYS, SuggestionRef
from trailden_web.core.models import Athlete
from trailden_web.training.models import Dismissal, ThresholdEntry


def to_engine(row: ThresholdEntry) -> EngineEntry:
    made = row.suggestion_made_at
    # The engine requires an accepted suggestion's key and value to be the entry's own: only its date is kept.
    ref = None if made is None else SuggestionRef(row.key, made, row.value)
    return EngineEntry(key=row.key, value=row.value, valid_from=row.valid_from, basis=row.basis,
                       confidence=Confidence(row.confidence), suggestion=ref, back_dated=row.back_dated)


def row_values(entry: EngineEntry) -> dict[str, object]:
    """The columns of a row for an engine entry (besides athlete, key and valid_from)."""
    return {
        "value": entry.value,
        "basis": entry.basis,
        "confidence": entry.confidence.value,
        "suggestion_made_at": None if entry.suggestion is None else entry.suggestion.made_at,
        "back_dated": entry.back_dated,
    }


def entries_of(athlete: Athlete | int) -> list[EngineEntry]:
    """The athlete's entries, in the engine's order (by valid_from, then by the engine's order of keys)."""
    rows = ThresholdEntry.objects.of(athlete).order_by("valid_from", "id")
    return sorted((to_engine(row) for row in rows), key=lambda e: (e.valid_from, ALL_KEYS.index(e.key)))


def history_for(athlete: Athlete | int) -> ThresholdHistory:
    """The athlete's threshold history, as the engine needs it."""
    return build_history(entries_of(athlete))


def dismissals_of(athlete: Athlete | int) -> tuple[EngineDismissal, ...]:
    rows = Dismissal.objects.of(athlete).order_by("at", "key", "value", "id")
    return tuple(EngineDismissal(row.key, row.value, row.at) for row in rows)


def save(athlete: Athlete, history: ThresholdHistory, *,
         removed: Collection[tuple[str, datetime]] = ()) -> datetime | None:
    """Write a new history (one made from the stored one, checked by the engine) and return the earliest
    ``valid_from`` that changed, or None when nothing changed.

    Entries are added or replaced: all the engine's ``with_entries`` and ``accept`` do. One that is gone must
    be named in ``removed`` (its key and ``valid_from``): a history that lost an entry nobody asked to remove
    is refused (``ValueError``, nothing written)."""
    stored = {(e.key, e.valid_from): e for e in entries_of(athlete)}
    wanted = {(e.key, e.valid_from): e for e in history.entries}
    if stored.keys() - wanted.keys() != set(removed):
        raise ValueError("a threshold history lost an entry that nobody removed, or kept a removed one")
    changed: Sequence[EngineEntry] = [e for key, e in wanted.items() if stored.get(key) != e]
    for key, valid_from in removed:
        ThresholdEntry.objects.of(athlete).filter(key=key, valid_from=valid_from).delete()
    for entry in changed:
        ThresholdEntry.objects.update_or_create(athlete=athlete, key=entry.key, valid_from=entry.valid_from,
                                                defaults=row_values(entry))
    return min((*(e.valid_from for e in changed), *(since for _, since in removed)), default=None)
