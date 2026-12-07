"""BLE payload codecs for the `ports` and `power_on_policy` characteristics (docs/BLE.md)."""

from __future__ import annotations

from typing import Final

from .const import PORT_POLICY_OPTIONS, SYSTEM_POLICY_OPTIONS
from .strip import PowerOnPolicy

BYTE_ORDER: Final = "little"
POLICY_HEADER_LEN: Final = 1  # the system policy byte
POLICY_BITS: Final = 2
POLICY_FIELD: Final = (1 << POLICY_BITS) - 1
BITS_PER_BYTE: Final = 8
POLICIES_PER_BYTE: Final = BITS_PER_BYTE // POLICY_BITS


def decode_status(data: bytes, port_count: int) -> int:
    """The outlet mask (bit n = outlet n on); bits past port_count are dropped."""
    return int.from_bytes(data, BYTE_ORDER) & ((1 << port_count) - 1)


def decode_policy(data: bytes, port_count: int) -> PowerOnPolicy:
    """The bit-packed policy, for as many ports as port_count and the payload both allow: a shorter
    payload leaves the extra ports out rather than inventing them."""
    n = min(port_count, max(0, (len(data) - POLICY_HEADER_LEN) * POLICIES_PER_BYTE))
    return PowerOnPolicy(
        system=data[0],
        per_port=[
            (data[POLICY_HEADER_LEN + i // POLICIES_PER_BYTE] >> (i % POLICIES_PER_BYTE * POLICY_BITS)) & POLICY_FIELD
            for i in range(n)
        ],
    )


def encode_policy(policy: PowerOnPolicy, port_count: int) -> bytes:
    """The policy, sized to port_count: the system byte, then POLICY_BITS per port."""
    if (
        len(policy.per_port) > port_count
        or policy.system not in SYSTEM_POLICY_OPTIONS.values()
        or any(p not in PORT_POLICY_OPTIONS.values() for p in policy.per_port)
    ):
        raise ValueError(f"policy {policy} isn't one {port_count} ports can take")
    packed = bytearray(POLICY_HEADER_LEN + (port_count + POLICIES_PER_BYTE - 1) // POLICIES_PER_BYTE)
    packed[0] = policy.system
    for i, p in enumerate(policy.per_port):
        packed[POLICY_HEADER_LEN + i // POLICIES_PER_BYTE] |= p << (i % POLICIES_PER_BYTE * POLICY_BITS)
    return bytes(packed)
