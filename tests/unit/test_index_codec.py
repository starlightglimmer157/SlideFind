import random

import pytest

from slidefind.index import decode_positions, encode_positions

ROUND_TRIPS = [
    [],
    [0],
    [5],
    [0, 1, 2, 3],
    [127, 128],  # one-byte / two-byte boundary
    [0, 2**7 - 1, 2**7, 2**14 - 1, 2**14, 2**21, 2**28, 2**35, 2**63],
    list(range(0, 300_000, 3)),
]


@pytest.mark.parametrize("positions", ROUND_TRIPS, ids=lambda p: f"{len(p)} positions")
def test_round_trip(positions: list[int]) -> None:
    assert decode_positions(encode_positions(positions)) == tuple(positions)


def test_known_encoding_is_delta_then_varint() -> None:
    # deltas 3, 4, 1, 292; 292 = 0b10_0100100 -> 0xA4 0x02
    assert encode_positions([3, 7, 8, 300]) == bytes([0x03, 0x04, 0x01, 0xA4, 0x02])
    assert encode_positions([]) == b""
    assert encode_positions([0]) == b"\x00"
    assert encode_positions([128]) == b"\x80\x01"


def test_consecutive_positions_take_one_byte_each() -> None:
    assert len(encode_positions(range(10_000, 20_000))) == 2 + 9_999


def test_random_sets_round_trip() -> None:
    generator = random.Random(1234)
    for _ in range(200):
        positions = sorted(generator.sample(range(1_000_000), generator.randint(0, 300)))
        assert decode_positions(encode_positions(positions)) == tuple(positions)


@pytest.mark.parametrize(
    ("positions", "message"),
    [
        ([-1], "negative"),
        ([3, 3], "strictly increasing"),
        ([5, 2], "strictly increasing"),
    ],
)
def test_invalid_positions_are_rejected(positions: list[int], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        encode_positions(positions)


@pytest.mark.parametrize("data", [b"\x80", b"\x05\xff", b"\x01\x80\x80"])
def test_truncated_data_is_rejected(data: bytes) -> None:
    with pytest.raises(ValueError, match="truncated"):
        decode_positions(data)


def test_decode_empty_is_empty() -> None:
    assert decode_positions(b"") == ()
