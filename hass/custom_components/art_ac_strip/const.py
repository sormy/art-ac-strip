"""Constants and wire-format for the art-ac-strip BLE interface.

Mirrors firmware/main/ble_proto.* — see docs/BLE.md. The firmware is the spec.
"""

from typing import Final

DOMAIN: Final = "art_ac_strip"

NAME_PREFIX: Final = "art-ac-strip-"

# Number of outlets, chosen during setup (the strip can't report it without a
# bonded connection, so we ask rather than block setup on a BLE read).
CONF_PORT_COUNT: Final = "port_count"

PORTS_COUNT: Final = 6
# A 1-byte status mask caps the strip at 8 outlets.
PORTS_MAX: Final = 8
PORTS_MASK_ALL: Final = (1 << PORTS_COUNT) - 1

# Custom service: base d05e0000-..., the slot byte at offset 12 selects the characteristic.
CHR_PORTS: Final = "d05e0002-d055-4d05-e000-d055e6d055e6"
# `defaults` is 1 system byte + one byte per port, so its length reveals the port count.
CHR_DEFAULTS: Final = "d05e0003-d055-4d05-e000-d055e6d055e6"
CHR_DIS_SERIAL: Final = "00002a25-0000-1000-8000-00805f9b34fb"
CHR_FW_REVISION: Final = "00002a26-0000-1000-8000-00805f9b34fb"

# "no registered company" test id carrying the status byte in the advertisement.
ADV_COMPANY_ID: Final = 0xFFFF

# ports write op codes (op | arg | value)
OP_SET_PORT: Final = 0x02
OP_TOGGLE: Final = 0x03
OP_ALL_ON: Final = 0x04
OP_ALL_OFF: Final = 0x05

# `defaults` power-on policy values. Per-port bytes take all four; the strip-level
# byte (which "Strip default" resolves to) takes only the first three.
PORT_POLICY_OPTIONS: Final = {"Off": 0, "On": 1, "Last state": 2, "Strip default": 3}
SYSTEM_POLICY_OPTIONS: Final = {"Off": 0, "On": 1, "Last state": 2}
