"""Helpers shared by the load results: strict JSON, dates, and the rule that only ``EngineError`` leaves.

Results are plain dataclasses with ``to_dict()`` / ``from_dict()``. The dicts hold only str, int, float, bool,
None, list and dict, and they must pass ``json.dumps(..., allow_nan=False)``: PostgreSQL's jsonb (step 6)
refuses NaN and infinity, so both become ``None`` here.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import UTC, datetime
from functools import wraps
from typing import Any, TypeVar, cast

import numpy as np

from trailden_engine.errors import EngineError, ErrorCode, Stage

F = TypeVar("F", bound=Callable[..., Any])


def finite(value: float | int | None) -> float | None:
    """A plain float, or None for None, NaN and infinity."""
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def whole(value: int | float) -> int:
    """A plain int (numpy integers break ``json.dumps`` and ``EngineError`` counts)."""
    return int(value)


def iso(moment: datetime | None) -> str | None:
    """UTC ISO 8601 text of an aware datetime."""
    if moment is None:
        return None
    if moment.tzinfo is None:
        raise EngineError(ErrorCode.INVALID_INPUT, Stage.POINTS)
    return moment.astimezone(UTC).isoformat()


def parse_iso(text: object, stage: Stage = Stage.POINTS) -> datetime:
    if not isinstance(text, str):
        raise EngineError(ErrorCode.INVALID_INPUT, stage)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise EngineError(ErrorCode.INVALID_INPUT, stage, cause=exc) from exc
    if moment.tzinfo is None:
        raise EngineError(ErrorCode.INVALID_INPUT, stage)
    return moment.astimezone(UTC)


def require_aware(moment: object, stage: Stage) -> datetime:
    """The start instant of an activity: an aware datetime, never a bare date or a naive time."""
    if not isinstance(moment, datetime) or moment.tzinfo is None:
        raise EngineError(ErrorCode.INVALID_INPUT, stage)
    return moment.astimezone(UTC)


def invalid(stage: Stage, cause: BaseException | None = None) -> EngineError:
    return EngineError(ErrorCode.INVALID_INPUT, stage, cause=cause)


def expect(condition: object, stage: Stage) -> None:
    """A caller's argument must be what the code needs; anything else is ``invalid_input``."""
    if not condition:
        raise EngineError(ErrorCode.INVALID_INPUT, stage)


def is_number(value: object) -> bool:
    """A real, finite number (a bool is not a number here)."""
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def is_whole(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, int)


def is_text_tuple(value: object) -> bool:
    return isinstance(value, tuple) and all(isinstance(item, str) for item in value)


def is_count_dict(value: object) -> bool:
    """A dict of text -> whole number (cleaning counts and the like)."""
    return isinstance(value, dict) and all(isinstance(k, str) and is_whole(v) for k, v in value.items())


def is_aware(value: object) -> bool:
    return isinstance(value, datetime) and value.tzinfo is not None


def is_float_array(value: object, length: int | None = None) -> bool:
    """A one-dimensional numpy array of numbers (optionally of a given length)."""
    return (isinstance(value, np.ndarray) and value.ndim == 1 and value.dtype.kind in "fiu"
            and (length is None or value.shape[0] == length))


def is_bool_array(value: object, length: int | None = None) -> bool:
    return (isinstance(value, np.ndarray) and value.ndim == 1 and value.dtype.kind == "b"
            and (length is None or value.shape[0] == length))


def guard(stage: Stage) -> Callable[[F], F]:
    """Only ``EngineError`` may leave a public function: anything else becomes ``internal_error``.

    A library's message could quote a value; the original exception stays attached as ``__cause__``."""

    def wrap(func: F) -> F:
        @wraps(func)
        def inner(*args: Any, **kwargs: Any) -> Any:
            try:
                return func(*args, **kwargs)
            except EngineError:
                raise
            except Exception as exc:
                raise EngineError(ErrorCode.INTERNAL, stage, cause=exc) from exc

        return cast(F, inner)

    return wrap


def guard_from_dict(stage: Stage) -> Callable[[F], F]:
    """Like ``guard``, for ``from_dict``: a malformed dict is ``invalid_input``, not a crash."""

    def wrap(func: F) -> F:
        @wraps(func)
        def inner(*args: Any, **kwargs: Any) -> Any:
            try:
                return func(*args, **kwargs)
            except EngineError:
                raise
            except Exception as exc:
                raise EngineError(ErrorCode.INVALID_INPUT, stage, cause=exc) from exc

        return cast(F, inner)

    return wrap


def opt_float(value: object) -> float | None:
    """From JSON: None stays None, numbers become floats, anything else is refused."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("number expected")
    return finite(value)


def req_float(value: object) -> float:
    number = opt_float(value)
    if number is None:
        raise TypeError("number expected")
    return number


def req_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("whole number expected")
    return value


def req_str(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("text expected")
    return value


def req_bool(value: object) -> bool:
    if not isinstance(value, bool):
        raise TypeError("true or false expected")
    return value
