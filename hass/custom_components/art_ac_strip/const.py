"""Wire constants for the art-ac-strip BLE and LAN interfaces.

Mirrors the firmware — see docs/BLE.md and docs/WIFI.md. The firmware is the spec.
"""

from typing import Final

DOMAIN: Final = "art_ac_strip"

NAME_PREFIX: Final = "art-ac-strip-"
MAC_OCTETS: Final = 6
NAME_SUFFIX_OCTETS: Final = 3  # the device id ends in the identity address's last three octets

# Number of outlets, chosen during setup (the strip can't report it without a
# bonded connection, so we ask rather than block setup on a BLE read).
CONF_PORT_COUNT: Final = "port_count"
# open+hmac-cmd secret as hex; empty/unset for bonding/open strips (no handshake).
CONF_KEY: Final = "key"


# Custom service: base d05e0000-..., the slot byte at offset 12 selects the characteristic.
CHR_PORTS: Final = "d05e0002-d055-4d05-e000-d055e6d055e6"
# `power_on_policy`: [system_policy] [per-port packed 2 bits/port, ceil(N/4) B]. Port count is the
# config's CONF_PORT_COUNT (the bit-packed length no longer reveals it); `info` reports it on the wire.
CHR_POLICY: Final = "d05e0003-d055-4d05-e000-d055e6d055e6"
CHR_COUNTER: Final = "d05e0006-d055-4d05-e000-d055e6d055e6"  # open+hmac-cmd: read replay counter
CHR_ENROLL: Final = "d05e0007-d055-4d05-e000-d055e6d055e6"  # open+hmac-cmd: write secret (window only)
CHR_INFO: Final = "d05e0008-d055-4d05-e000-d055e6d055e6"  # read: [version][port_count]
CHR_NAME: Final = "d05e000b-d055-4d05-e000-d055e6d055e6"  # read: UTF-8, empty = unset

AUTH_SECRET_LEN: Final = 32
AUTH_TAG_LEN: Final = 16  # truncated HMAC-SHA256
COUNTER_LEN: Final = 8  # u64 little-endian

# "no registered company" test id carrying the status byte in the advertisement.
ADV_COMPANY_ID: Final = 0xFFFF
ADV_SETTINGS_BONDED: Final = 0x01  # advert settings byte (manufacturer data byte 0): bonded firmware
ADV_SETTINGS_HMAC: Final = 0x04  # advert settings byte: open+hmac-cmd firmware
ADV_SETTINGS_WIFI: Final = 0x08  # advert settings byte: a Wi-Fi build, set up over the LAN

# BLE connection tuning: seconds, except the counts
CONNECT_TIMEOUT: Final = 12  # connecting is the slow, flaky step (discovery + encryption)
OP_TIMEOUT: Final = 3  # a live-link write is quick; a longer stall means a wedged link — fail fast, retry
READ_TIMEOUT: Final = 3  # initial read; encryption is already up on the held/just-connected link
BOND_TIMEOUT: Final = 30  # connect + Just-Works pair; bound it so the config flow can't hang
DISCONNECT_DELAY: Final = 30  # drop the held connection after this many idle seconds
MAX_ATTEMPTS: Final = 3  # operation-level retries: drop a dead link and re-establish
STATUS_ADVERT_GRACE: Final = 10  # let passive adverts set state before pulling it over a connection
POLICY_POLL_INTERVAL: Final = 300  # re-establish the power-on policy subscription this often once loaded
POLICY_RETRY_INTERVAL: Final = 60  # not yet loaded: retry sooner, healing the link, without hammering

# LAN (Wi-Fi builds; docs/WIFI.md)
CONF_DEVICE_ID: Final = "device_id"  # LAN entries: the strip's id (art-ac-strip-xxxxxx), also its unique id
LAN_API: Final = "/v1"
LAN_HTTP_PORT: Final = 80
LAN_SECURITY_OPEN: Final = "open"
LAN_SECURITY_HMAC: Final = "hmac"
LAN_COUNTER_HEADER: Final = "X-Strip-Counter"
LAN_SIGNATURE_HEADER: Final = "X-Strip-Signature"
LAN_KEY_LABEL: Final = b"art-ac-strip lan"  # derives the LAN signing key from an enrolled secret
LAN_API_VERSION: Final = 1
LAN_TXT_NAME: Final = "name"  # mDNS TXT key: the strip's name, when set
LAN_REQUEST_TIMEOUT: Final = 10
LAN_EVENT_IDLE: Final = 45  # three missed keepalives → the stream is dead
LAN_BACKOFF_MIN: Final = 5
LAN_BACKOFF_MAX: Final = 60
LAN_BACKOFF_GROWTH: Final = 2

# ports write op codes (op | port | _): HA sets ports one at a time.
OP_PORT_ON: Final = 0x02
OP_PORT_OFF: Final = 0x03

# Power-on policy values. A per-port policy takes all four; the system policy (which an "Inherit"
# port resolves to) takes only the first three.
PORT_POLICY_OPTIONS: Final = {"Off": 0, "On": 1, "Last state": 2, "Inherit": 3}
SYSTEM_POLICY_OPTIONS: Final = {"Off": 0, "On": 1, "Last state": 2}
