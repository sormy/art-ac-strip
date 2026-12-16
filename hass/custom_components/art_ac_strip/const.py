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
CONF_SSID: Final = "ssid"  # the Wi-Fi network a Wi-Fi build joins at setup


# Custom service: base d05e0000-..., the slot byte at offset 12 selects the characteristic.
CHR_PORTS: Final = "d05e0002-d055-4d05-e000-d055e6d055e6"
# `power_on_policy`: [system_policy] [per-port packed 2 bits/port, ceil(N/4) B]. Port count is the
# config's CONF_PORT_COUNT (the bit-packed length no longer reveals it); `info` reports it on the wire.
CHR_POLICY: Final = "d05e0003-d055-4d05-e000-d055e6d055e6"
CHR_COUNTER: Final = "d05e0006-d055-4d05-e000-d055e6d055e6"  # open+hmac-cmd: read replay counter
CHR_ENROLL: Final = "d05e0007-d055-4d05-e000-d055e6d055e6"  # open+hmac-cmd: write secret (window only)
CHR_INFO: Final = "d05e0008-d055-4d05-e000-d055e6d055e6"  # read: [version][port_count]
CHR_NAME: Final = "d05e000b-d055-4d05-e000-d055e6d055e6"  # read: UTF-8, empty = unset
CHR_WIFI: Final = "d05e000c-d055-4d05-e000-d055e6d055e6"  # write: station join; read: Wi-Fi state + address

AUTH_SECRET_LEN: Final = 32
AUTH_TAG_LEN: Final = 16  # truncated HMAC-SHA256
COUNTER_LEN: Final = 8  # u64 little-endian

# "no registered company" test id carrying the status byte in the advertisement.
ADV_COMPANY_ID: Final = 0xFFFF
ADV_SETTINGS_BONDED: Final = 0x01  # advert settings byte (manufacturer data byte 0): bonded firmware
ADV_SETTINGS_HMAC: Final = 0x04  # advert settings byte: open+hmac-cmd firmware
ADV_SETTINGS_WIFI: Final = 0x08  # advert settings byte: a Wi-Fi build — joined over BLE, run over the LAN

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
WIFI_API: Final = "/v1"
WIFI_HTTP_PORT: Final = 80
WIFI_SECURITY_OPEN: Final = "open"
WIFI_SECURITY_HMAC: Final = "hmac"
WIFI_COUNTER_HEADER: Final = "X-Strip-Counter"
WIFI_SIGNATURE_HEADER: Final = "X-Strip-Signature"
WIFI_KEY_LABEL: Final = b"art-ac-strip wifi"  # derives the Wi-Fi signing key from an enrolled secret
WIFI_API_VERSION: Final = 1
WIFI_TXT_NAME: Final = "name"  # mDNS TXT key: the strip's name, when set
WIFI_REQUEST_TIMEOUT: Final = 10
WIFI_EVENT_IDLE: Final = 45  # three missed keepalives → the stream is dead
WIFI_BACKOFF_MIN: Final = 5
WIFI_BACKOFF_MAX: Final = 60
WIFI_BACKOFF_GROWTH: Final = 2

# BLE `wifi` characteristic (docs/BLE.md#wifi)
SSID_MAX_LEN: Final = 32
PSK_MIN_LEN: Final = 8
PSK_MAX_LEN: Final = 63
WIFI_STATUS_LEN: Final = 7  # [mode][state][error][ipv4]
WIFI_IP_OFFSET: Final = 3
WIFI_MODES: Final = ("none", "station", "ap")
WIFI_JOINING: Final = "joining"
WIFI_CONNECTED: Final = "connected"
WIFI_STATES: Final = ("idle", WIFI_JOINING, WIFI_CONNECTED, "retrying", "serving")
WIFI_ERRORS: Final = (None, "auth_failed", "ssid_not_found", "join_failed", "storage_failed")
WIFI_JOIN_TIMEOUT: Final = 45  # a scan, the handshake, and DHCP, with room for a slow router
WIFI_JOIN_POLL: Final = 1

# ports write op codes (op | port | _): HA sets ports one at a time.
OP_PORT_ON: Final = 0x02
OP_PORT_OFF: Final = 0x03

# Power-on policy values. A per-port policy takes all four; the system policy (which an "Inherit"
# port resolves to) takes only the first three.
PORT_POLICY_OPTIONS: Final = {"Off": 0, "On": 1, "Last state": 2, "Inherit": 3}
SYSTEM_POLICY_OPTIONS: Final = {"Off": 0, "On": 1, "Last state": 2}
