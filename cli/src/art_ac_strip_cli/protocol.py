"""Wire-format mirror of firmware/main/ble_proto.{h,c}.

Pure: no bleak, no IO. The firmware is the spec; if a constant or layout
diverges, this module is wrong.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

PORTS_COUNT = 6
PORTS_MASK_ALL = (1 << PORTS_COUNT) - 1  # 0x3F

# Custom service: base d05e0000-d055-4d05-e000-d055e6d055e6, slot byte selects the characteristic.
SVC_UUID        = "d05e0001-d055-4d05-e000-d055e6d055e6"
CHR_PORTS       = "d05e0002-d055-4d05-e000-d055e6d055e6"
CHR_DEFAULTS    = "d05e0003-d055-4d05-e000-d055e6d055e6"
CHR_OTA_CTRL    = "d05e0004-d055-4d05-e000-d055e6d055e6"
CHR_OTA_DATA    = "d05e0005-d055-4d05-e000-d055e6d055e6"
CHR_DIS_SERIAL  = "00002a25-0000-1000-8000-00805f9b34fb"
CHR_FW_REVISION = "00002a26-0000-1000-8000-00805f9b34fb"

ADV_NAME_PREFIX = "art-ac-strip-"
ADV_COMPANY_ID  = 0xFFFF   # "no registered company" test ID used by the status-byte advert


class PortOp(IntEnum):
    SET_MASK = 0x01
    SET_PORT = 0x02
    TOGGLE   = 0x03
    ALL_ON   = 0x04
    ALL_OFF  = 0x05


class PortDefault(IntEnum):
    OFF    = 0
    ON     = 1
    LAST   = 2
    SYSTEM = 3   # inherit the runtime system-default policy (per-port only, never the system value)


# Policies a port may actually resolve to — the system default can be any of these but not SYSTEM itself.
SYSTEM_POLICIES = (PortDefault.OFF, PortDefault.ON, PortDefault.LAST)

DEFAULTS_LEN = PORTS_COUNT + 1   # 6 per-port bytes + 1 system-policy byte


@dataclass(slots=True)
class Defaults:
    """The whole `defaults` characteristic: per-port policies + the system policy SYSTEM ports inherit."""
    per_port: list[PortDefault]
    system: PortDefault


class OtaOp(IntEnum):
    BEGIN  = 0x01   # + total_size (u32 LE)
    END    = 0x02
    ABORT  = 0x03
    REBOOT = 0x04


class ProtocolError(ValueError):
    """Raised when an inbound payload can't be parsed."""


def _check_port(port: int) -> None:
    if not 0 <= port < PORTS_COUNT:
        raise ValueError(f"port {port} out of range 0..{PORTS_COUNT - 1}")


def encode_set_port(port: int, on: bool) -> bytes:
    _check_port(port)
    return bytes([PortOp.SET_PORT, port, 1 if on else 0])


def encode_toggle(port: int) -> bytes:
    _check_port(port)
    return bytes([PortOp.TOGGLE, port, 0])


def encode_set_mask(mask: int) -> bytes:
    if mask & ~PORTS_MASK_ALL:
        raise ValueError(f"mask 0x{mask:02x} sets bits above port {PORTS_COUNT - 1}")
    return bytes([PortOp.SET_MASK, 0, mask])


def encode_all_on() -> bytes:
    return bytes([PortOp.ALL_ON, 0, 0])


def encode_all_off() -> bytes:
    return bytes([PortOp.ALL_OFF, 0, 0])


def decode_status(buf: bytes) -> int:
    if len(buf) != 1:
        raise ProtocolError(f"status expected 1 B, got {len(buf)}")
    return buf[0] & PORTS_MASK_ALL


def port_states(mask: int) -> list[bool]:
    return [bool(mask & (1 << i)) for i in range(PORTS_COUNT)]


# Byte 0 is the system policy (fixed position so a larger PORTS_COUNT can't shift it); bytes 1.. are
# the per-port policies.
def encode_defaults(defaults: Defaults) -> bytes:
    if len(defaults.per_port) != PORTS_COUNT:
        raise ValueError(f"defaults expected {PORTS_COUNT} entries, got {len(defaults.per_port)}")
    if defaults.system not in SYSTEM_POLICIES:
        raise ValueError(f"system policy {defaults.system!r} must be one of {SYSTEM_POLICIES}")
    return bytes([int(defaults.system)]) + bytes(int(d) for d in defaults.per_port)


def decode_defaults(buf: bytes) -> Defaults:
    if len(buf) != DEFAULTS_LEN:
        raise ProtocolError(f"defaults expected {DEFAULTS_LEN} B, got {len(buf)}")
    try:
        system = PortDefault(buf[0])
        per_port = [PortDefault(b) for b in buf[1:]]
    except ValueError as e:
        raise ProtocolError(f"invalid default byte in {buf!r}") from e
    if system not in SYSTEM_POLICIES:
        raise ProtocolError(f"system policy byte {system!r} not a resolvable policy")
    return Defaults(per_port, system)


def decode_adv_status(manufacturer_data: dict[int, bytes]) -> int | None:
    """Port bitmask carried in advertising manufacturer data, or None if absent."""
    data = manufacturer_data.get(ADV_COMPANY_ID)
    if not data:
        return None
    return data[0] & PORTS_MASK_ALL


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
