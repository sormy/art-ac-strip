"""Wire format for the E2E suite, derived from docs/BLE.md (the spec).

Encoded from scratch here rather than lifting any implementation: an independent second encoder means
a bug in the firmware's own packing still fails a test instead of matching a shared mistake. Keep in
step with BLE.md.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from enum import IntEnum

PORTS_COUNT = 6
PORTS_MASK_ALL = (1 << PORTS_COUNT) - 1
CONTRACT_VERSION = 1

_BASE = "d05e{:04x}-d055-4d05-e000-d055e6d055e6"
UUID_VENDOR_PREFIX = "d05e"   # every strip characteristic's UUID starts so
SVC        = _BASE.format(0x0001)
CHR_PORTS  = _BASE.format(0x0002)
CHR_POLICY = _BASE.format(0x0003)
CHR_OTA_CTRL = _BASE.format(0x0004)
CHR_OTA_DATA = _BASE.format(0x0005)
CHR_COUNTER = _BASE.format(0x0006)
CHR_ENROLL = _BASE.format(0x0007)
CHR_INFO   = _BASE.format(0x0008)
CHR_LOGS   = _BASE.format(0x0009)
CHR_DEBUG  = _BASE.format(0x000A)
CHR_NAME   = _BASE.format(0x000B)
CHR_WIFI   = _BASE.format(0x000C)
ATT_REJECTED = 0xFC                          # WRITE_REQ_REJECTED: also a replayed counter
WIFI_STATION, WIFI_CONNECTED = 1, 2          # `wifi` read: mode and state codes (BLE.md#wifi)
WIFI_ERR_NO_AP = 2
WIFI_IP = slice(3, 7)                          # `wifi` read: [mode][state][error][ipv4]
NAME_MAX   = 32   # bytes of UTF-8

ADV_COMPANY_ID = 0xFFFF
ADV_SETTINGS_BONDED = 0x01
ADV_SETTINGS_WINDOW_OPEN = 0x02
ADV_SETTINGS_HMAC = 0x04
ADV_SETTINGS_WIFI = 0x08
NAME_PREFIX = "art-ac-strip"   # advertised local name is art-ac-strip-<id>
PAIRING_WINDOW_S = 30   # CONFIG_APP_PAIRING_WINDOW_SEC: the button window on a BLE-only build
SETUP_WINDOW_S = 300    # CONFIG_APP_SETUP_WINDOW_SEC: the button window on a Wi-Fi build
INFO_LEN   = 2
STATUS_LEN = (PORTS_COUNT + 7) // 8   # ceil(N/8) LE status bytes — the firmware vends exactly this many
POLICY_LEN = 1 + (PORTS_COUNT + 3) // 4

# open+hmac-cmd signed writes: command ‖ counter(8 B LE) ‖ HMAC-SHA256(secret, command‖counter)[:16].
AUTH_SECRET_LEN = 32
AUTH_TAG_LEN = 16
COUNTER_LEN = 8
AUTH_MAX_SECRETS = 6   # CONFIG default; the 7th enrollment evicts the oldest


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


# Ports command is per-op: PORT_* = op + index (2 B), ALL_MASK = op + ceil(N/8) mask, ALL_ON/OFF = op (1 B).
def encode_set_port(port: int, on: bool) -> bytes:
    return bytes([0x02 if on else 0x03, port])


def encode_toggle(port: int) -> bytes:
    return bytes([0x04, port])


def encode_set_mask(mask: int) -> bytes:
    return bytes([0x01]) + mask.to_bytes(STATUS_LEN, "little")


def encode_all_on() -> bytes:
    return bytes([0x05])


def encode_all_off() -> bytes:
    return bytes([0x06])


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


def decode_adv_settings(manufacturer_data: dict[int, bytes]) -> int | None:
    data = manufacturer_data.get(ADV_COMPANY_ID)
    return data[0] if data else None


def sign_command(secret: bytes, counter: int, command: bytes) -> bytes:
    body = command + counter.to_bytes(COUNTER_LEN, "little")
    return body + hmac.new(secret, body, hashlib.sha256).digest()[:AUTH_TAG_LEN]


def decode_counter(buf: bytes) -> int:
    if len(buf) != COUNTER_LEN:
        raise WireError(f"counter: {len(buf)} B")
    return int.from_bytes(buf, "little")
