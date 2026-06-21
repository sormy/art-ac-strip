"""Constants and wire-format for the art-ac-strip BLE interface.

Mirrors firmware/main/ble_proto.* — see docs/BLE.md. The firmware is the spec.
"""

from typing import Final

DOMAIN: Final = "art_ac_strip"

NAME_PREFIX: Final = "art-ac-strip-"

# Number of outlets, chosen during setup (the strip can't report it without a
# bonded connection, so we ask rather than block setup on a BLE read).
CONF_PORT_COUNT: Final = "port_count"
# open+hmac secret as hex; empty/unset for bonding/open strips (no handshake).
CONF_KEY: Final = "key"

PORTS_COUNT: Final = 6
PORTS_MASK_ALL: Final = (1 << PORTS_COUNT) - 1
STATUS_LEN: Final = 2   # fixed 16-bit LE status mask (advert + ports char), N-independent

# Custom service: base d05e0000-..., the slot byte at offset 12 selects the characteristic.
CHR_PORTS: Final = "d05e0002-d055-4d05-e000-d055e6d055e6"
# `power_on_policy`: [system_policy] [per-port packed 2 bits/port, ceil(N/4) B]. Port count is the
# config's CONF_PORT_COUNT (the bit-packed length no longer reveals it); `info` reports it on the wire.
CHR_POLICY: Final = "d05e0003-d055-4d05-e000-d055e6d055e6"
CHR_COUNTER: Final = "d05e0006-d055-4d05-e000-d055e6d055e6"   # open+hmac: read replay counter
CHR_ENROLL: Final = "d05e0007-d055-4d05-e000-d055e6d055e6"    # open+hmac: write secret (window only)
CHR_INFO: Final = "d05e0008-d055-4d05-e000-d055e6d055e6"      # read: [version][port_count]
CHR_DIS_SERIAL: Final = "00002a25-0000-1000-8000-00805f9b34fb"
CHR_FW_REVISION: Final = "00002a26-0000-1000-8000-00805f9b34fb"

AUTH_SECRET_LEN: Final = 32
AUTH_TAG_LEN: Final = 16    # truncated HMAC-SHA256
COUNTER_LEN: Final = 8      # u64 little-endian

# "no registered company" test id carrying the status byte in the advertisement.
ADV_COMPANY_ID: Final = 0xFFFF

# ---- BLE connection tuning (seconds, except the counts) ----
CONNECT_TIMEOUT: Final = 12        # connecting is the slow, flaky step (discovery + encryption)
OP_TIMEOUT: Final = 10            # first op on a fresh bonded link waits on encryption elevation; too
#                                   short cancels it mid-flight, which is what locks the char (bluez#21)
READ_TIMEOUT: Final = 10           # same: give the (encrypted) cold read room rather than cancel + lock
BOND_TIMEOUT: Final = 30           # connect + Just-Works pair; bound it so the config flow can't hang
DISCONNECT_DELAY: Final = 30       # drop the held connection after this many idle seconds
MAX_ATTEMPTS: Final = 3            # operation-level retries: drop a dead link and re-establish
STATUS_ADVERT_GRACE: Final = 10    # let passive adverts set state before pulling it over a connection
POLICY_POLL_INTERVAL: Final = 300  # re-establish the power-on policy subscription this often once loaded
POLICY_RETRY_INTERVAL: Final = 60  # not yet loaded: retry sooner, healing the link, without hammering

# ports write op codes (op | port | _). ALL_MASK (0x01) is CLI-only; HASS sets ports one at a time.
OP_PORT_ON: Final = 0x02
OP_PORT_OFF: Final = 0x03
OP_PORT_TOGGLE: Final = 0x04
OP_ALL_ON: Final = 0x05
OP_ALL_OFF: Final = 0x06

# Power-on policy values. A per-port policy takes all four; the system policy (which "Inherit"
# resolves to) takes only the first three.
PORT_POLICY_OPTIONS: Final = {"Off": 0, "On": 1, "Last state": 2, "Inherit": 3}
SYSTEM_POLICY_OPTIONS: Final = {"Off": 0, "On": 1, "Last state": 2}
