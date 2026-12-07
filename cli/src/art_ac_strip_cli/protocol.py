"""Wire-format mirror of firmware/main/ble_proto.{h,c}.

Pure: no bleak, no IO. The firmware is the spec; if a constant or layout
diverges, this module is wrong. Outlet count is discovered at runtime from the
`info` characteristic (1..255) — decoders are length-driven, encoders take the
count — so one client drives any strip regardless of how many outlets it has.
"""

from __future__ import annotations

import hashlib
import hmac
import unicodedata
from dataclasses import dataclass
from enum import IntEnum

PORTS_MAX = 255  # protocol ceiling: port_count is a u8

# Custom service: base d05e0000-d055-4d05-e000-d055e6d055e6, slot byte selects the characteristic.
SVC_UUID = "d05e0001-d055-4d05-e000-d055e6d055e6"
CHR_PORTS = "d05e0002-d055-4d05-e000-d055e6d055e6"
CHR_POLICY = "d05e0003-d055-4d05-e000-d055e6d055e6"  # power-on policy (read/write/notify)
CHR_OTA_CTRL = "d05e0004-d055-4d05-e000-d055e6d055e6"
CHR_OTA_DATA = "d05e0005-d055-4d05-e000-d055e6d055e6"
CHR_COUNTER = "d05e0006-d055-4d05-e000-d055e6d055e6"  # open+hmac-cmd: read replay counter
CHR_ENROLL = "d05e0007-d055-4d05-e000-d055e6d055e6"  # open+hmac-cmd: write secret (window only)
CHR_INFO = "d05e0008-d055-4d05-e000-d055e6d055e6"  # read: [version][port_count]
CHR_LOGS = "d05e0009-d055-4d05-e000-d055e6d055e6"  # notify: log stream (CONFIG_APP_DEBUG_LOGS)
CHR_NAME = "d05e000b-d055-4d05-e000-d055e6d055e6"  # read/write: UTF-8 name, empty = unset
CHR_DIS_SERIAL = "00002a25-0000-1000-8000-00805f9b34fb"
CHR_FW_REVISION = "00002a26-0000-1000-8000-00805f9b34fb"

# open+hmac-cmd signed writes (mirrors firmware/main/auth.{h,c}).
AUTH_SECRET_LEN = 32
AUTH_TAG_LEN = 16  # truncated HMAC-SHA256
COUNTER_LEN = 8  # u64 little-endian

# A wrong/unknown hmac key returns this ATT application error (0x80–0x9F range), not the link-security
# INSUFFICIENT_AUTHEN (0x05) — so the central refuses without trying to pair. Mirrors ble_proto.h.
ATT_AUTH_FAILED = 0x80


def sign_command(secret: bytes, counter: int, command: bytes) -> bytes:
    """Wrap a control command in its open+hmac-cmd envelope: command ‖ counter ‖ tag."""
    body = command + counter.to_bytes(COUNTER_LEN, "little")
    tag = hmac.new(secret, body, hashlib.sha256).digest()[:AUTH_TAG_LEN]
    return body + tag


def decode_counter(buf: bytes) -> int:
    """The strip's current replay counter (8 B LE); sign the next write with counter + 1."""
    if len(buf) != COUNTER_LEN:
        raise ProtocolError(f"counter expected {COUNTER_LEN} B, got {len(buf)}")
    return int.from_bytes(buf, "little")


ADV_NAME_PREFIX = "art-ac-strip-"
ADV_COMPANY_ID = 0xFFFF  # "no registered company" test ID used by the status-byte advert

CONTRACT_VERSION = 1
INFO_LEN = 2  # [version][port_count]
NAME_MAX_LEN = 32  # bytes of UTF-8
INVISIBLE_CATEGORIES = frozenset({"Cc", "Cf"})  # control (C0, DEL, C1) and format characters


def status_len(port_count: int) -> int:
    """Status mask width on the wire: ceil(N/8) little-endian bytes, no padding."""
    return (port_count + 7) // 8


def policy_len(port_count: int) -> int:
    """power_on_policy width: [system_policy] + ceil(N/4) packed bytes (2 bits/port)."""
    return 1 + (port_count + 3) // 4


class PortOp(IntEnum):
    ALL_MASK = 0x01
    PORT_ON = 0x02
    PORT_OFF = 0x03
    PORT_TOGGLE = 0x04
    ALL_ON = 0x05
    ALL_OFF = 0x06


class PortPowerOnPolicy(IntEnum):
    OFF = 0
    ON = 1
    LAST = 2
    INHERIT = 3  # follow the system policy (per-port only, never the system value itself)


# Policies the system policy may resolve to — any of these but not INHERIT itself.
SYSTEM_POLICIES = (PortPowerOnPolicy.OFF, PortPowerOnPolicy.ON, PortPowerOnPolicy.LAST)


@dataclass(slots=True)
class PowerOnPolicy:
    """The whole `power_on_policy` characteristic: per-port policies + the system policy INHERIT follows."""

    per_port: list[PortPowerOnPolicy]
    system: PortPowerOnPolicy


class OtaOp(IntEnum):
    BEGIN = 0x01  # + total_size (u32 LE)
    END = 0x02
    ABORT = 0x03
    REBOOT = 0x04


class ProtocolError(ValueError):
    """Raised when an inbound payload can't be parsed."""


def check_port(port: int, port_count: int) -> None:
    if not 0 <= port < port_count:
        raise ValueError(f"port {port} out of range 0..{port_count - 1}")


def decode_info(buf: bytes) -> tuple[int, int]:
    """(contract_version, port_count) from the `info` characteristic. Lenient on trailing bytes."""
    if len(buf) < INFO_LEN:
        raise ProtocolError(f"info expected >= {INFO_LEN} B, got {len(buf)}")
    return buf[0], buf[1]


def check_name(name: str) -> None:
    """Reject what the strip rejects: a name is 1..NAME_MAX_LEN bytes of UTF-8 without control or format characters."""
    size = len(name.encode())
    if not 0 < size <= NAME_MAX_LEN:
        raise ValueError(f"name must be 1..{NAME_MAX_LEN} bytes of UTF-8, got {size}")
    if any(unicodedata.category(c) in INVISIBLE_CATEGORIES for c in name):
        raise ValueError(f"name {name!r} contains control or format characters")


def encode_name(name: str | None) -> bytes:
    """The `name` write: the UTF-8 bytes, or none to clear."""
    if name is None:
        return b""
    check_name(name)
    return name.encode()


class NameUnsupported(RuntimeError):
    """The strip's firmware predates names: there's no name to read or set."""

    def __init__(self) -> None:
        super().__init__("the strip's firmware predates names")


def decode_name(buf: bytes) -> str | None:
    """The `name` read: None while unset."""
    try:
        return buf.decode() or None
    except UnicodeDecodeError as e:
        raise ProtocolError(f"name is not UTF-8: {buf!r}") from e


def encode_set_port(port: int, on: bool, port_count: int) -> bytes:
    check_port(port, port_count)
    return bytes([PortOp.PORT_ON if on else PortOp.PORT_OFF, port])  # op + index


def encode_toggle(port: int, port_count: int) -> bytes:
    check_port(port, port_count)
    return bytes([PortOp.PORT_TOGGLE, port])


def encode_set_mask(mask: int, port_count: int) -> bytes:
    """ALL_MASK carries the mask as a ceil(N/8)-byte LE bitmask — reaches every outlet, 1..255."""
    if mask >> port_count:
        raise ValueError(f"mask 0x{mask:x} sets bits above outlet {port_count - 1}")
    return bytes([PortOp.ALL_MASK]) + mask.to_bytes(status_len(port_count), "little")


def encode_all_on() -> bytes:
    return bytes([PortOp.ALL_ON])  # op only — no argument


def encode_all_off() -> bytes:
    return bytes([PortOp.ALL_OFF])


def decode_status(buf: bytes) -> int:
    """Outlet bitmask from a ceil(N/8) LE status payload — any width; padding bits above N are zero."""
    return int.from_bytes(buf, "little")


def port_states(mask: int, port_count: int) -> list[bool]:
    return [bool(mask & (1 << i)) for i in range(port_count)]


# Byte 0 is the system policy; bytes 1.. pack the per-port policies 2 bits each, LSB-first
# (port p → byte 1 + p//4, bits (p%4)*2). Padding bits in the last byte stay zero.
def encode_policy(policy: PowerOnPolicy) -> bytes:
    if policy.system not in SYSTEM_POLICIES:
        raise ValueError(f"system policy {policy.system!r} must be one of {SYSTEM_POLICIES}")
    out = bytearray(policy_len(len(policy.per_port)))
    out[0] = int(policy.system)
    for i, p in enumerate(policy.per_port):
        out[1 + i // 4] |= (int(p) & 0x3) << ((i % 4) * 2)
    return bytes(out)


def decode_policy(buf: bytes, port_count: int) -> PowerOnPolicy:
    if len(buf) < policy_len(port_count):
        raise ProtocolError(f"policy expected >= {policy_len(port_count)} B, got {len(buf)}")
    try:
        system = PortPowerOnPolicy(buf[0])
        # Every 2-bit field is 0..3 — always a valid policy; padding bits beyond N are ignored.
        per_port = [PortPowerOnPolicy((buf[1 + i // 4] >> ((i % 4) * 2)) & 0x3) for i in range(port_count)]
    except ValueError as e:
        raise ProtocolError(f"invalid policy byte in {buf!r}") from e
    if system not in SYSTEM_POLICIES:
        raise ProtocolError(f"system policy byte {system!r} not a resolvable policy")
    return PowerOnPolicy(per_port, system)


def decode_adv_status(manufacturer_data: dict[int, bytes]) -> int | None:
    """Outlet bitmask from advertising manufacturer data, or None if absent.

    Layout: byte 0 = settings (bit 0 = bonded), bytes 1.. = status bitmask (ceil(N/8) B, LE),
    present only for strips that advertise it (≤16 outlets, CONFIG_APP_ADV_STATUS_BYTE).
    """
    data = manufacturer_data.get(ADV_COMPANY_ID)
    if not data or len(data) <= 1:
        return None
    return int.from_bytes(data[1:], "little")


def decode_adv_bonding(manufacturer_data: dict[int, bytes]) -> bool:
    """True if the advert's settings byte (bit 0) marks bonded firmware."""
    data = manufacturer_data.get(ADV_COMPANY_ID)
    return bool(data and data[0] & 1)


def encode_ota_begin(total_size: int) -> bytes:
    if total_size <= 0:
        raise ValueError("firmware image is empty")
    return bytes([OtaOp.BEGIN]) + total_size.to_bytes(4, "little")


def encode_ota_end() -> bytes:
    return bytes([OtaOp.END])


def encode_ota_abort() -> bytes:
    return bytes([OtaOp.ABORT])


def encode_ota_reboot() -> bytes:
    return bytes([OtaOp.REBOOT])
