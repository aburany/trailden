"""What a report may show of an EDF file's texts: signal labels, units, and the texts of events.

All three are free text in the file, so a name, a date or a value could stand in any of them. Nothing is shown
because it "looks like a label": every piece shown is on a fixed list of ours, and all the rest is masked.

- **A label** (``MaskPress.95``, ``S.AS.MinPress``) is split at punctuation and case changes. A piece on one
  of the lists is shown, any other is ``<word>``, a number is ``<n>``. The short and everyday pieces (``S``,
  ``AS``, ``Max``, ``On``, a percentile such as ``95``) are shown only when the same label also has a piece
  that belongs to a breathing machine (``Press``, ``Leak``, ``EPAP``). A label with none is ``<label 9-16
  chars>``, apart from a few whole labels of the machine's daily summary (``Date``, ``AHI``).
- **A unit** is one of a list, or ``<unit 1-3 chars>``.
- **An event text** is one of a list, or it is only counted as another text.

``tests/test_inventory_card_leaks.py`` checks the lists against the names of ``test_vocabulary.py``.
"""

from __future__ import annotations

import re
from functools import lru_cache

from trailden_engine.inventory.csvscan import bucket
from trailden_engine.inventory.masking import split_camel

# Pieces that belong to a breathing machine, an oximeter or a measured signal.
LABEL_STRONG: frozenset[str] = frozenset("""
airway ambient annotations apnea apnoea blow breath breathe breaths cheyne climate comfort crc device
duration dur edf epap epr events exhale expiratory fault flow heated heater hum humidifier humidity hypopnea
hypopnoea inhale insp inspiratory ipap leak leakage mask minute obstructive oximeter pres press pressure
pulse ramp resp respiration respiratory saturation snore snoring spont spontaneous stokes temp temperature
therapy thresh threshold tid tidal trig trigger tube vent ventilation vol volume
""".split())  # noqa: SIM905 - a readable block of words, not code

# Pieces that are also initials, codes or everyday words: shown only next to a strong one.
LABEL_WEAK: frozenset[str] = frozenset("""
a aa ab access afh ahi ai alarm amb as asv auto av avg back backup bi bl bpm c cai central clear clin
control count cs csa csr cyc cycle date e easy enable ending ex external fall filter h hi hours hr i
ie in index kind l level lim limit limitation low lpm max mean med median min mode mv n oai of off on osa
pac patient pc pow power ps pt r rate ratio rera response rin rise rr s sense set settings smart st start
stop sup support t target te tgt ti time total type uai v va value vs w
""".split())  # noqa: SIM905

# Labels made of weak pieces only, shown when the whole label is exactly this.
WHOLE_LABELS: frozenset[str] = frozenset({
    "Date", "Mode", "AHI", "AI", "HI", "OAI", "CAI", "UAI", "RIN", "CSR", "RERA", "IE", "I:E",
    "PatientHours", "IERatio.50", "IERatio.95", "IERatio.Max", "S.SmartStart", "S.SmartStop", "S.PtAccess",
    "S.ABFilter", "S.S.TiMax", "S.S.TiMin", "S.S.RiseTime", "S.S.RiseEnable", "S.S.Cycle",
})

# The numbers a label may end a piece with: percentiles, and how often a sample is taken.
LABEL_NUMBERS: frozenset[str] = frozenset({
    "5", "50", "70", "95",
    "10ms", "20ms", "40ms", "100ms", "200ms", "500ms", "1s", "2s", "4s", "10s", "30s", "60s",
})

_LABEL_PIECE = re.compile(
    r"(?P<mixed>SpO2|Crc16)|(?P<letters>[A-Za-z]+)|(?P<number>[0-9]+(?:ms|s)?(?![A-Za-z0-9]))"
    r"|(?P<digits>[0-9]+)|(?P<plain>[ ._\-/%()])|(?P<other>.)", re.DOTALL | re.IGNORECASE)

# As the report shows them; found in the file without regard to upper and lower case.
UNITS: tuple[str, ...] = (
    "cmH2O", "cmH2O/s", "hPa", "mbar", "L", "mL", "L/s", "L/min", "mL/s", "mL/min", "%", "bpm", "1/min",
    "/min", "Hz", "ms", "s", "sec", "min", "h", "hr", "hours", "day", "days", "events/h", "/h", "1/h", "C",
    "\u00b0C", "degC", "F", "\u00b0F", "W", "mW", "V", "mV", "uV", "A", "mA", "g/m3", "mg/L", "count",
)
_UNITS = {unit.casefold(): unit for unit in reversed(UNITS)}

EVENT_TEXTS: tuple[str, ...] = (
    "Recording starts", "Recording ends", "Apnea", "Obstructive apnea", "Central apnea", "Mixed apnea",
    "Unclassified apnea", "Unknown apnea", "Clear airway apnea", "Hypopnea", "Obstructive hypopnea",
    "Central hypopnea", "Arousal", "RERA", "Flow limitation", "Snore", "Large leak", "Leak",
    "SpO2 desaturation", "Desaturation", "Cheyne-Stokes respiration", "Periodic breathing", "CSR start",
    "CSR end", "Mask on", "Mask off", "Vibratory snore",
)
_EVENTS = {text.casefold(): text for text in EVENT_TEXTS}


@lru_cache(maxsize=4096)
def shown_label(label: str) -> str:
    """A label (at most 16 characters: the field's width) as a report may show it."""
    if not label:
        return "<empty>"
    if label in WHOLE_LABELS:
        return label
    strong = False
    pieces: list[str] = []
    for match in _LABEL_PIECE.finditer(label):
        kind, text = match.lastgroup, match.group()
        if kind == "mixed":
            strong = True
            pieces.append(text)
        elif kind == "letters":
            words = split_camel(text)
            known = [word.lower() in LABEL_STRONG or word.lower() in LABEL_WEAK for word in words]
            strong = strong or any(word.lower() in LABEL_STRONG for word in words)
            for index, word in enumerate(words):
                if known[index]:
                    pieces.append(word)
                elif index == 0 or known[index - 1]:  # one <word> for several unknown pieces in a row
                    pieces.append("<word>")
        elif kind == "number" and text.lower() in LABEL_NUMBERS:
            pieces.append(text)
        elif kind in ("number", "digits"):
            pieces.append("<n>")
        else:
            pieces.append(text if kind == "plain" else "?")
    return "".join(pieces) if strong else f"<label {bucket(len(label))} chars>"


def shown_unit(unit: str) -> str:
    if not unit:
        return "no unit"
    return _UNITS.get(unit.casefold(), f"<unit {bucket(len(unit))} chars>")


def known_event(text: str) -> str | None:
    """The list's own spelling of an event text, or None for any other text."""
    return _EVENTS.get(text.strip().casefold()) if len(text) <= 40 else None
