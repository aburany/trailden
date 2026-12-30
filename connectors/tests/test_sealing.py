"""Sealed values: what opens them, what doesn't, and that nothing of them is in an error."""

from __future__ import annotations

import pytest

from trailden_connectors.sealing import CannotOpen, NoKey, Sealer, SealError

SECRET = "SECRETMARKER-made-up-key-long-enough-01"  # noqa: S105 (made up)
PLACE = ("training_scaleweight", 7, 4711)
VALUE = b"VALUEMARKER"
SEALER = Sealer(SECRET)


def test_a_sealed_value_opens_at_its_place_and_shows_nothing() -> None:
    sealed = SEALER.seal(PLACE, VALUE)
    assert (sealed[:1], len(sealed), VALUE in sealed) == (b"\x01", 1 + 12 + len(VALUE) + 16, False)
    assert Sealer(SECRET).open(PLACE, sealed) == VALUE


def test_the_same_value_never_looks_the_same() -> None:
    assert len({SEALER.seal(PLACE, VALUE) for _ in range(500)}) == 500


@pytest.mark.parametrize("place", [
    ("training_scaleweight", 7, 4712), ("training_scaleweight", 8, 4711), ("another_table", 7, 4711),
    ("training_scaleweight", 74, 711), ("training_scaleweight", 7, "4711"), ("training_scaleweight", 7),
    ('training_scaleweight",7,4711',), (),
])
def test_another_place_does_not_open_it(place: tuple[str | int, ...]) -> None:
    with pytest.raises(CannotOpen):
        SEALER.open(place, SEALER.seal(PLACE, VALUE))


def test_another_key_does_not_open_it() -> None:
    with pytest.raises(CannotOpen):
        Sealer(SECRET + "x").open(PLACE, SEALER.seal(PLACE, VALUE))


def test_a_change_of_any_byte_is_noticed() -> None:
    sealed = SEALER.seal(PLACE, VALUE)
    for at in range(len(sealed)):
        changed = sealed[:at] + bytes([sealed[at] ^ 1]) + sealed[at + 1:]
        with pytest.raises(CannotOpen):
            SEALER.open(PLACE, changed)
    for other in (b"", b"\x01", sealed[:-1], sealed + b"\x00", b"{}", sealed[:28]):
        with pytest.raises(CannotOpen):
            SEALER.open(PLACE, other)


@pytest.mark.parametrize("secret", ["", "short", "x" * 31])
def test_a_secret_too_short_is_no_key(secret: str) -> None:
    with pytest.raises(NoKey):
        Sealer(secret)


def test_the_format_stays_as_it_is() -> None:
    """A value sealed by this release must open in every later one: the key's making, the place and the head
    are pinned by a value made with a fixed nonce."""
    sealed = bytes.fromhex(PINNED)
    assert Sealer(SECRET).open(PLACE, sealed) == VALUE


def test_nothing_private_is_said() -> None:
    sealed = SEALER.seal(PLACE, VALUE)
    with pytest.raises(SealError) as opened:
        SEALER.open(("training_scaleweight", 7, 4712), sealed)
    # Not even in what a traceback would show under it.
    assert (opened.value.__cause__, opened.value.__suppress_context__) == (None, True)
    said = f"{opened.value!r} {opened.value} {NoKey()!r} {SEALER!r}"
    assert not [word for word in ("MARKER", "4711", "4712", "scaleweight") if word in said]


PINNED = "01000102030405060708090a0b3e714e81d0cfc99c2347f6d6fd4cd6c6549b361ea763d6a5cb019a"
