"""BLE payload codecs for the `ports`, `power_on_policy`, and `wifi` characteristics (docs/BLE.md)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, TypeVar

from .const import (
    PORT_POLICY_OPTIONS,
    PSK_MAX_LEN,
    PSK_MIN_LEN,
    SSID_MAX_LEN,
    SYSTEM_POLICY_OPTIONS,
    WIFI_ERRORS,
    WIFI_IP_OFFSET,
    WIFI_MODES,
    WIFI_STATES,
    WIFI_STATUS_LEN,
)
from .strip import PowerOnPolicy

_T = TypeVar("_T")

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


@dataclass(frozen=True, slots=True)
class WifiLink:
    """The `wifi` read: how the strip's Wi-Fi stands."""

    mode: str  # WIFI_MODES
    state: str  # WIFI_STATES
    error: str | None  # why the last join failed
    ip: str | None  # None while the strip has no address


def encode_wifi_join(ssid: str, psk: str) -> bytes:
    """The `wifi` write: [ssid_len][ssid][psk]; an empty psk joins an open network."""
    raw_ssid, raw_psk = ssid.encode(), psk.encode()
    if not 0 < len(raw_ssid) <= SSID_MAX_LEN:
        raise ValueError(f"ssid must be 1..{SSID_MAX_LEN} bytes, got {len(raw_ssid)}")
    if raw_psk and not PSK_MIN_LEN <= len(raw_psk) <= PSK_MAX_LEN:
        raise ValueError(f"password must be {PSK_MIN_LEN}..{PSK_MAX_LEN} bytes, got {len(raw_psk)}")
    return bytes([len(raw_ssid)]) + raw_ssid + raw_psk


def _indexed(names: tuple[_T, ...], value: int, what: str) -> _T:
    if value >= len(names):
        raise ValueError(f"unknown wifi {what} {value}")
    return names[value]


def decode_wifi_link(data: bytes) -> WifiLink:
    """The `wifi` read. Lenient on trailing bytes."""
    if len(data) < WIFI_STATUS_LEN:
        raise ValueError(f"wifi read: expected >= {WIFI_STATUS_LEN} bytes, got {len(data)}")
    ip = data[WIFI_IP_OFFSET:WIFI_STATUS_LEN]
    return WifiLink(
        mode=_indexed(WIFI_MODES, data[0], "mode"),
        state=_indexed(WIFI_STATES, data[1], "state"),
        error=_indexed(WIFI_ERRORS, data[2], "error"),
        ip=".".join(map(str, ip)) if any(ip) else None,
    )
