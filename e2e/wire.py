"""Independent wire-format for the E2E suite — deliberately NOT shared with the CLI.

The firmware contract (docs/BLE.md) is the spec. Re-implementing it here, rather than importing the
CLI's `protocol`, makes the E2E suite a black-box second implementation: an encoder/decoder bug that
happened to match between firmware and CLI can't hide from both. Keep this in step with BLE.md, not
with the CLI.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

PORTS_COUNT = 6
PORTS_MASK_ALL = (1 << PORTS_COUNT) - 1
CONTRACT_VERSION = 1

_BASE = "d05e{:04x}-d055-4d05-e000-d055e6d055e6"
CHR_PORTS  = _BASE.format(0x0002)
CHR_POLICY = _BASE.format(0x0003)
CHR_OTA_CTRL = _BASE.format(0x0004)
CHR_OTA_DATA = _BASE.format(0x0005)
CHR_COUNTER = _BASE.format(0x0006)
CHR_ENROLL = _BASE.format(0x0007)
CHR_INFO   = _BASE.format(0x0008)
CHR_LOGS   = _BASE.format(0x0009)
CHR_DEBUG  = _BASE.format(0x000A)

ADV_COMPANY_ID = 0xFFFF
INFO_LEN   = 2
STATUS_LEN = 2
POLICY_LEN = 1 + (PORTS_COUNT + 3) // 4


class PortPowerOnPolicy(IntEnum):
    OFF = 0
    ON = 1
    LAST = 2
    INHERIT = 3


SYSTEM_POLICIES = (PortPowerOnPolicy.OFF, PortPowerOnPolicy.ON, PortPowerOnPolicy.LAST)


@dataclass
class PowerOnPolicy:
    per_port: list[PortPowerOnPolicy]
    system: PortPowerOnPolicy


class WireError(ValueError):
    pass


def decode_info(buf: bytes) -> tuple[int, int]:
    if len(buf) < INFO_LEN:
        raise WireError(f"info: {len(buf)} B")
    return buf[0], buf[1]


def decode_status(buf: bytes) -> int:
    if len(buf) != STATUS_LEN:
        raise WireError(f"status: {len(buf)} B")
    return int.from_bytes(buf, "little") & PORTS_MASK_ALL


def port_states(mask: int) -> list[bool]:
    return [bool(mask & (1 << i)) for i in range(PORTS_COUNT)]


def encode_set_port(port: int, on: bool) -> bytes:
    return bytes([0x02 if on else 0x03, port, 0])


def encode_toggle(port: int) -> bytes:
    return bytes([0x04, port, 0])


def encode_set_mask(mask: int) -> bytes:
    return bytes([0x01, mask & 0xFF, (mask >> 8) & 0xFF])


def encode_all_on() -> bytes:
    return bytes([0x05, 0, 0])


def encode_all_off() -> bytes:
    return bytes([0x06, 0, 0])


def encode_policy(policy: PowerOnPolicy) -> bytes:
    out = bytearray(POLICY_LEN)
    out[0] = int(policy.system)
    for i, p in enumerate(policy.per_port):
        out[1 + i // 4] |= (int(p) & 0x3) << ((i % 4) * 2)
    return bytes(out)


def decode_policy(buf: bytes) -> PowerOnPolicy:
    if len(buf) != POLICY_LEN:
        raise WireError(f"policy: {len(buf)} B")
    system = PortPowerOnPolicy(buf[0])
    per_port = [PortPowerOnPolicy((buf[1 + i // 4] >> ((i % 4) * 2)) & 0x3) for i in range(PORTS_COUNT)]
    return PowerOnPolicy(per_port, system)


def decode_adv_status(manufacturer_data: dict[int, bytes]) -> int | None:
    data = manufacturer_data.get(ADV_COMPANY_ID)
    if not data or len(data) < 1 + STATUS_LEN:
        return None
    return int.from_bytes(data[1:1 + STATUS_LEN], "little") & PORTS_MASK_ALL
