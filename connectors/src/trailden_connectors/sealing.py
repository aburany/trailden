"""Sealing: how a value that comes from Withings is encrypted before it is stored, and opened again.

AES-256-GCM, from the ``cryptography`` package. A sealed value is one version byte, 12 random bytes made anew
each time, the encrypted bytes, and a 16-byte tag that proves nobody changed any of it.

**The place is part of the proof.** Whoever seals names the place the value is stored at (the table or file,
the athlete, the entry's own id), and only the same place opens it: a value copied to another row, or to
another athlete, doesn't open. The place itself is not in the value and not secret.

**The key** is made from one long random secret (``TRAILDEN_ENCRYPTION_KEY`` in the web app's settings). A
value sealed with another key, a changed one and a moved one can't be told apart: all are ``CannotOpen``.

No error holds a value, a place or the key.
"""

from __future__ import annotations

import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VERSION = 1
MIN_SECRET_CHARS = 32
_NONCE_BYTES = 12
_TAG_BYTES = 16
_HEAD = bytes([VERSION])
_SHORTEST = len(_HEAD) + _NONCE_BYTES + _TAG_BYTES
_PURPOSE = b"trailden: what comes from Withings, version 1"

# The table or file, then the ids: ("training_scaleweight", athlete, entry).
Place = tuple[str | int, ...]


class SealError(Exception):
    """A value can't be sealed or opened. Its text is fixed."""


class NoKey(SealError):
    def __init__(self) -> None:
        super().__init__("there is no encryption key")


class CannotOpen(SealError):
    """Sealed with another key, changed, moved, or not a sealed value at all."""

    def __init__(self) -> None:
        super().__init__("a sealed value can't be opened")


class Sealer:
    def __init__(self, secret: str) -> None:
        if len(secret) < MIN_SECRET_CHARS:
            raise NoKey
        self._cipher = AESGCM(HKDF(SHA256(), length=32, salt=None, info=_PURPOSE).derive(secret.encode()))

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"

    def seal(self, place: Place, value: bytes) -> bytes:
        nonce = os.urandom(_NONCE_BYTES)
        return _HEAD + nonce + self._cipher.encrypt(nonce, value, _bound(place))

    def open(self, place: Place, sealed: bytes) -> bytes:
        if len(sealed) < _SHORTEST or sealed[:1] != _HEAD:
            raise CannotOpen
        try:
            return self._cipher.decrypt(sealed[1:1 + _NONCE_BYTES], sealed[1 + _NONCE_BYTES:], _bound(place))
        except InvalidTag:
            raise CannotOpen from None


def _bound(place: Place) -> bytes:
    """The version and the place, so that no two places read alike (1, 23 is not 12, 3)."""
    return _HEAD + json.dumps(place, separators=(",", ":")).encode("ascii")
