"""Deterministic, ULID-shaped ids, so every run of one profile names the same rows."""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Final

CROCKFORD: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
"""The Crockford base32 alphabet ULIDs are written in."""


def seed_id(namespace: str, kind: str, index: int | str, at: datetime) -> str:
    """The id one seeded row always gets: its time as a ULID's, then a digest of what it is.

    Args:
        namespace: The profile and workspace the row belongs to.
        kind: The kind of row, such as `issue` or `comment`.
        index: The row's position, or any stable name, within its kind.
        at: The row's creation time, which the id sorts by.

    Returns:
        A 26-character id in the ULID alphabet.
    """
    millis = int(at.timestamp() * 1000)
    head = "".join(CROCKFORD[(millis >> (5 * (9 - position))) & 31] for position in range(10))
    digest = int.from_bytes(hashlib.sha256(f"{namespace}:{kind}:{index}".encode()).digest()[:10], "big")
    tail = "".join(CROCKFORD[(digest >> (5 * position)) & 31] for position in range(16))
    return f"{head}{tail}"
