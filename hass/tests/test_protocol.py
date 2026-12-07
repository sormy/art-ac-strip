"""BLE payload codecs: ports mask and bit-packed power-on policy."""

import pytest

from custom_components.art_ac_strip.protocol import decode_policy, decode_status, encode_policy
from custom_components.art_ac_strip.strip import PowerOnPolicy

# system=LAST(2); ports 0..5 = ON,OFF,INHERIT,LAST,ON,INHERIT
SIX_PORTS = PowerOnPolicy(system=2, per_port=[1, 0, 3, 2, 1, 3])
SIX_PORTS_WIRE = bytes([2, 0xB1, 0x0D])


@pytest.mark.parametrize(
    ("data", "port_count", "mask"),
    [
        (bytes([0x05]), 6, 0x05),
        (bytes([0xFF, 0xFF]), 6, 0x3F),  # bits past the outlet count dropped
        (bytes([0x01, 0x80]), 16, 0x8001),  # little-endian
        (bytes([0xFF]), 0, 0),  # count unknown: no outlets
        (b"", 6, 0),
    ],
)
def test_decode_status(data: bytes, port_count: int, mask: int) -> None:
    assert decode_status(data, port_count) == mask


def test_policy_round_trips() -> None:
    assert encode_policy(SIX_PORTS, 6) == SIX_PORTS_WIRE
    assert decode_policy(SIX_PORTS_WIRE, 6) == SIX_PORTS


@pytest.mark.parametrize(
    ("port_count", "per_port"),
    [
        (4, [1, 0, 3, 2]),  # fewer configured ports than the payload carries
        (16, [1, 0, 3, 2, 1, 3, 0, 0]),  # payload shorter than the configured count: extras left out
        (0, []),
    ],
)
def test_decode_policy_is_bounded_by_count_and_payload(port_count: int, per_port: list[int]) -> None:
    assert decode_policy(SIX_PORTS_WIRE, port_count) == PowerOnPolicy(system=2, per_port=per_port)


def test_decode_policy_of_system_byte_only() -> None:
    assert decode_policy(bytes([1]), 6) == PowerOnPolicy(system=1, per_port=[])


@pytest.mark.parametrize(("port_count", "length"), [(1, 2), (4, 2), (5, 3), (16, 5)])
def test_encode_policy_sizes_to_port_count(port_count: int, length: int) -> None:
    assert len(encode_policy(PowerOnPolicy(system=0, per_port=[0] * port_count), port_count)) == length


@pytest.mark.parametrize(
    ("system", "per_port"),
    [(0, [0, 4]), (0, [-1]), (0, [0] * 7), (3, [0])],  # unknown, negative, too many ports, system inherits
)
def test_encode_policy_rejects_what_it_cannot_pack(system: int, per_port: list[int]) -> None:
    with pytest.raises(ValueError, match="policy"):
        encode_policy(PowerOnPolicy(system=system, per_port=per_port), 6)
