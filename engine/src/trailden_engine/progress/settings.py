"""The numbers of the progress model: the kinds of marker, how a marker is made, and how the level is
followed.

Changing any of them changes ``version()``: markers and answers made with other numbers can be told apart.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields
from typing import Any

from trailden_engine.errors import EngineError, ErrorCode, Stage
from trailden_engine.load.serial import (
    expect,
    guard_from_dict,
    is_number,
    is_whole,
    req_float,
    req_int,
    req_str,
)
from trailden_engine.version import ENGINE_VERSION

RUN_HR = "run_hr"
RIDE_POWER_HR = "ride_power_hr"
RIDE_CLIMB_HR = "ride_climb_hr"
HIKE_CLIMB_HR = "hike_climb_hr"
SWIM_PACE = "swim_pace"
KINDS: tuple[str, ...] = (RUN_HR, RIDE_POWER_HR, RIDE_CLIMB_HR, HIKE_CLIMB_HR, SWIM_PACE)
KIND_FAMILY: dict[str, str] = {RUN_HR: "run", RIDE_POWER_HR: "ride", RIDE_CLIMB_HR: "ride",
                               HIKE_CLIMB_HR: "walk_hike", SWIM_PACE: "swim"}
# The two words a change may get, by kind. None: no word at all, only the level over the years. A swim is
# about pace, so its words are. Bags, another bike, a heavy pack, snow or a child along change what a climb
# costs far more than a year of training does, and no file tells of them.
WORDS: dict[str, tuple[str, str] | None] = {
    RUN_HR: ("better", "worse"), RIDE_POWER_HR: ("better", "worse"), SWIM_PACE: ("faster", "slower"),
    RIDE_CLIMB_HR: None, HIKE_CLIMB_HR: None}

# The end of a sensor's word when the file doesn't say which watch, or what measured the heart rate; the whole
# word of a power meter the file doesn't name; the stroke of a swim whose file names none.
UNTOLD = "?"

VERSION_MAX = 32  # as wide as the web app's version columns
_HASH_MIN, _HASH_MAX = 8, 16


def versioned(told: Mapping[str, Any]) -> str:
    """The engine's version and a short hash of some settings, at most 32 characters."""
    digest = hashlib.sha256(json.dumps(told, sort_keys=True, separators=(",", ":"),
                                       allow_nan=False).encode()).hexdigest()
    room = min(_HASH_MAX, VERSION_MAX - len(ENGINE_VERSION) - 1)
    if room < _HASH_MIN:  # an engine version too long to leave room for the hash: ours to fix
        raise EngineError(ErrorCode.INTERNAL, Stage.PROGRESS)
    return f"{ENGINE_VERSION}+{digest[:room]}"


@dataclass(frozen=True)
class TileRule:
    """Which stretches of a workout are steady enough (all whole seconds, except ``spread``)."""

    warm_up_s: int = 600  # training seconds at the start that never count
    until_s: int = 4200  # nothing after this many training seconds: the heart drifts up
    tile_s: int = 180
    part_s: int = 30  # a tile and the seconds before it are cut into parts of this length ...
    spread: float = 0.15  # ... whose highest and lowest mean may differ by this share of the tile's mean
    lead_s: int = 60  # the seconds before a tile must be steady too: the heart is slow to follow
    lag_s: int = 30  # heart rate is read this much later than the output
    step_s: int = 30
    stop_s: int = 10  # a stop longer than this ...
    settle_s: int = 90  # ... spoils this many seconds after it
    min_tiles: int = 4

    def __post_init__(self) -> None:
        whole = [getattr(self, f.name) for f in fields(self) if f.name != "spread"]
        expect(all(is_whole(v) and v >= 0 for v in whole) and self.tile_s > 0 and self.part_s > 0
               and self.step_s > 0 and self.min_tiles > 0 and self.until_s > self.warm_up_s
               and self.tile_s % self.part_s == 0 and self.lead_s % self.part_s == 0
               and is_number(self.spread) and self.spread > 0, Stage.PROGRESS)

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> TileRule:
        made: dict[str, Any] = {f.name: (req_float if f.name == "spread" else req_int)(data[f.name])
                                for f in fields(TileRule)}
        return TileRule(**made)


def _tiles() -> dict[str, TileRule]:
    return {RUN_HR: TileRule(),
            RIDE_POWER_HR: TileRule(until_s=7200, tile_s=300, part_s=60, spread=0.35, lead_s=60),
            RIDE_CLIMB_HR: TileRule(until_s=10800, tile_s=240, part_s=60, spread=0.5)}


@dataclass(frozen=True)
class WholeRule:
    """Which stretches of a hike or a walk count: each is taken as it is, its flat bits and short stops in
    its means. How steep it must be as a whole stands in ``MarkerSettings.climb_grade``.

    Chosen on his own workouts, by counts (the command ``climb_check`` of v0.6.1): the rule before this one,
    four stretches uphill all the way without a stop, let 1 hike of 144 in. This one lets 47 in, and the
    ranges made from them held the next hike 78 times in 100 (80 is meant). Ten minutes let 29 in; level
    ground too let 71 in, but the ranges held only 65 in 100."""

    length_s: int = 300
    still: float = 0.25  # at most this share of it standing (or with the timer stopped)
    fewest: int = 2  # stretches
    warm_up_s: int = 600
    until_s: int = 10800
    lag_s: int = 30
    step_s: int = 30

    def __post_init__(self) -> None:
        expect(all(is_whole(v) and v > 0 for v in (self.length_s, self.fewest, self.step_s))
               and all(is_whole(v) and v >= 0 for v in (self.warm_up_s, self.until_s, self.lag_s))
               and self.until_s > self.warm_up_s
               and is_number(self.still) and 0 <= self.still < 1, Stage.PROGRESS)

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> WholeRule:
        made: dict[str, Any] = {f.name: (req_float if f.name == "still" else req_int)(data[f.name])
                                for f in fields(WholeRule)}
        return WholeRule(**made)


@dataclass(frozen=True)
class MarkerSettings:
    """How a workout's markers are made. A change means every marker is made again."""

    tiles: dict[str, TileRule] = field(default_factory=_tiles)
    hike: WholeRule = field(default_factory=WholeRule)
    # The heart rate at no output, by kind: running it is near the heart rate at rest, on a bike the legs
    # turn.
    base: dict[str, float] = field(default_factory=lambda: {
        RUN_HR: 60.0, RIDE_POWER_HR: 78.0, RIDE_CLIMB_HR: 78.0, HIKE_CLIMB_HR: 65.0})
    # A middle effort, the point ``effort`` is counted from. Its exact place hardly matters.
    middle_output: dict[str, float] = field(default_factory=lambda: {
        RUN_HR: 2.9, RIDE_POWER_HR: 170.0, RIDE_CLIMB_HR: 2.4, HIKE_CLIMB_HR: 5.0})
    middle_hr: dict[str, float] = field(default_factory=lambda: {
        RUN_HR: 145.0, RIDE_POWER_HR: 138.0, RIDE_CLIMB_HR: 142.0, HIKE_CLIMB_HR: 125.0})
    middle_minute: float = 30.0
    min_over_base: float = 20.0  # a tile whose heart rate is not this far over the base says nothing
    high_m: float = 2000.0  # seconds over this altitude aren't read: thin air alone costs output per beat
    few_tiles: float = 4.0  # a marker of n tiles scatters sqrt(1 + few_tiles / n) times as wide
    run_min_mps: float = 1.6  # slower is a stop or a walk
    run_max_hills: float = 0.35  # mean |ln(grade-adjusted / real speed)|: about 6 % grade all the way
    no_altitude_noise: float = 1.5
    gpx_altitude_noise: float = 1.4
    climb_min_mps: dict[str, float] = field(default_factory=lambda: {RIDE_CLIMB_HR: 1.2, HIKE_CLIMB_HR: 0.25})
    # How steep: a ride's every second, a hike's stretch as a whole (its rise over its distance).
    climb_grade: dict[str, tuple[float, float]] = field(default_factory=lambda: {
        RIDE_CLIMB_HR: (0.03, 0.20), HIKE_CLIMB_HR: (0.05, 0.40)})
    ride_mass_kg: float = 87.0  # rider and bike: only the small share of air drag depends on it
    air_drag: float = 0.45  # air density x drag area
    rolling: float = 0.006
    swim_min_m: float = 400.0
    swim_min_lengths: int = 12
    swim_skip_lengths: int = 4  # the first lengths are the warm-up
    swim_min_read: int = 8  # so many lengths of one stroke are needed after the warm-up
    swim_named: float = 0.5  # a file that names the stroke of fewer lengths than this share names none
    swim_few_lengths: float = 8.0  # a marker of n lengths scatters sqrt(1 + this / n) times as wide
    swim_missed: float = 1.55  # a length this many times as long as the middle one hides a missed turn ...
    swim_doubled: float = 0.62  # ... and one this short is a turn counted twice: neither is read
    swim_miscounted: float = 0.25  # more than this share of such lengths: the watch lost count
    swim_rest_s: float = 5.0  # a stop at the wall this long ends a repeat

    def __post_init__(self) -> None:
        hr_kinds = {RUN_HR, RIDE_POWER_HR, RIDE_CLIMB_HR, HIKE_CLIMB_HR}
        expect(all(isinstance(t, dict) and set(t) == hr_kinds
                   for t in (self.base, self.middle_output, self.middle_hr))
               and isinstance(self.tiles, dict) and set(self.tiles) == hr_kinds - {HIKE_CLIMB_HR}
               and isinstance(self.hike, WholeRule)
               and all(isinstance(t, TileRule) for t in self.tiles.values())
               and all(is_number(v) and v > 0 for t in (self.base, self.middle_output, self.middle_hr)
                       for v in t.values())
               and all(self.middle_hr[k] > self.base[k] for k in hr_kinds)
               and set(self.climb_min_mps) == set(self.climb_grade) == {RIDE_CLIMB_HR, HIKE_CLIMB_HR}
               and all(is_number(getattr(self, f.name)) and getattr(self, f.name) >= 0
                       for f in fields(self) if f.type in ("float", "int"))
               and self.swim_min_lengths > self.swim_skip_lengths and self.swim_min_read > 0
               and self.swim_missed > 1 > self.swim_doubled and self.ride_mass_kg > 0 and self.high_m > 0,
               Stage.PROGRESS)

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["climb_grade"] = {k: list(v) for k, v in self.climb_grade.items()}
        return out

    @staticmethod
    @guard_from_dict(Stage.PROGRESS)
    def from_dict(data: Mapping[str, Any]) -> MarkerSettings:
        made: dict[str, Any] = {}
        for f in fields(MarkerSettings):
            raw = data[f.name]
            if f.name == "tiles":
                made[f.name] = {req_str(k): TileRule.from_dict(v) for k, v in raw.items()}
            elif f.name == "hike":
                made[f.name] = WholeRule.from_dict(raw)
            elif f.name == "climb_grade":
                made[f.name] = {req_str(k): (req_float(v[0]), req_float(v[1])) for k, v in raw.items()}
            elif isinstance(raw, Mapping):
                made[f.name] = {req_str(k): req_float(v) for k, v in raw.items()}
            else:
                made[f.name] = req_int(raw) if f.type == "int" else req_float(raw)
        return MarkerSettings(**made)

    def version(self) -> str:
        """What every stored marker carries: the engine's version and a short hash of these settings."""
        return versioned({"model": "progress-markers", **self.to_dict()})
