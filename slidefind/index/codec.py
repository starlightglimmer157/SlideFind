"""Position lists stored as delta-encoded unsigned LEB128 varints.

``[3, 7, 8, 300]`` is stored as the deltas ``3, 4, 1, 292``. Each delta is
written seven bits at a time, low bits first, with the high bit set on every
byte except the last. An empty list is an empty byte string.
"""

from collections.abc import Iterable


def encode_positions(positions: Iterable[int]) -> bytes:
    """Encode strictly increasing, non-negative positions.

    Raises ValueError for a negative position or one that is not greater than
    the previous position.
    """
    out = bytearray()
    previous = -1
    for position in positions:
        if position < 0:
            raise ValueError(f"position {position} is negative")
        if position <= previous:
            raise ValueError(
                f"positions must be strictly increasing; got {position} after {previous}"
            )
        delta = position if previous < 0 else position - previous
        while delta >= 0x80:
            out.append((delta & 0x7F) | 0x80)
            delta >>= 7
        out.append(delta)
        previous = position
    return bytes(out)


def decode_positions(data: bytes) -> tuple[int, ...]:
    """Inverse of encode_positions. Raises ValueError for truncated input."""
    positions: list[int] = []
    current = 0
    value = 0
    shift = 0
    for byte in data:
        value |= (byte & 0x7F) << shift
        if byte & 0x80:
            shift += 7
            continue
        current = value if not positions else current + value
        positions.append(current)
        value = 0
        shift = 0
    if shift:
        raise ValueError("truncated position data: last varint is incomplete")
    return tuple(positions)
