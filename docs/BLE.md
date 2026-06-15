# art-ac-strip BLE interface

## Discovery

On boot the device advertises as `art-ac-strip-XXXXXX`, where `XXXXXX` is the lower 3 bytes of the
ESP32-C3's factory BT MAC in lowercase hex. The same string is exposed as standard **Device
Information Service** Serial Number (`0x180A` → `0x2A25`), so any generic BLE scanner recognises it.

When `CONFIG_APP_ADV_STATUS_BYTE` is set (default), the complete name moves to the **scan response**
and the primary advertisement carries the port status byte (below) — keeping both within the 31-byte
advertising budget.

All multi-byte fields are little-endian.

## Services and characteristics

One custom service (UUID base `d05e0000-d055-4d05-e000-d055e6d055e6`, pinned in `main/ble.c`; the
slot byte at offset 12 distinguishes characteristics):

| Characteristic | Slot | Operations          | Purpose                                          |
| -------------- | ---- | ------------------- | ------------------------------------------------ |
| `ports`        | 02   | read, write, notify | outlet on/off state + control                    |
| `defaults`     | 03   | read, write         | per-port power-on policy + system policy         |
| `ota_ctrl`     | 04   | write               | firmware update control (begin/end/abort/reboot) |
| `ota_data`     | 05   | write               | firmware image bytes                             |
| DIS serial #   | —    | read (`0x2A25`)     | `art-ac-strip-XXXXXX`                            |
| DIS fw rev #   | —    | read (`0x2A26`)     | running firmware version                         |

With `CONFIG_APP_BLE_SECURITY=bonding_required` (default) the `ports`, `defaults`, `ota_ctrl` and
`ota_data` characteristics require an **encrypted (bonded) link**; reads/writes from an unbonded peer
are rejected by the stack with an authentication/encryption ATT error. (The two DIS reads are open.)

## `ports`

### Read / notify (status, 1 byte)

A single byte bitmask: **bit _n_ = outlet _n_ ON** (bits 0–5; bits 6–7 always 0). Subscribe (CCCD) to
receive the same byte on every state change — whether the change came from BLE, the button, or boot
restore.

### Write (command, 3 bytes)

`op | arg | value`

| op   | name     | arg       | value      | effect                     |
| ---- | -------- | --------- | ---------- | -------------------------- |
| 0x01 | SET_MASK | (ignored) | 6-bit mask | set all outlets to `value` |
| 0x02 | SET_PORT | port 0–5  | 0 or 1     | set one outlet             |
| 0x03 | TOGGLE   | port 0–5  | (ignored)  | flip one outlet            |
| 0x04 | ALL_ON   | (ignored) | (ignored)  | all outlets on             |
| 0x05 | ALL_OFF  | (ignored) | (ignored)  | all outlets off            |

Examples (hex):

```
# turn outlet 3 on
02 03 01

# toggle outlet 0
03 00 00

# set outlets 0 and 2 on, rest off (mask 0b000101)
01 00 05

# all off
05 00 00
```

Invalid writes are rejected (never clamped or partially applied):

| Failure                         | ATT error                       |
| ------------------------------- | ------------------------------- |
| length != 3                     | `INVALID_ATTR_VALUE_LEN` (0x0D) |
| op ∉ {0x01…0x05}                | `WRITE_REQ_REJECTED` (0xFC)     |
| SET_PORT / TOGGLE with port > 5 | `WRITE_REQ_REJECTED`            |
| SET_PORT with value > 1         | `WRITE_REQ_REJECTED`            |
| SET_MASK with any bit ≥ 6 set   | `WRITE_REQ_REJECTED`            |

## `defaults` (7 bytes)

Byte 0 = the **system policy** that `DEFAULT` ports inherit; bytes 1–6 = per-port power-on policy
(outlet 0–5). Byte 0 is pinned first so a future larger port count appends to the end without shifting it.

| value | policy     | behaviour on power-up                                    |
| ----- | ---------- | -------------------------------------------------------- |
| 0     | OFF        | outlet stays off                                         |
| 1     | ON         | outlet turns on                                          |
| 2     | LAST_STATE | restore the outlet's last on/off state                   |
| 3     | DEFAULT    | inherit the system policy (byte 0) — per-port bytes only |

Byte 0 (system policy) takes only `OFF`/`ON`/`LAST_STATE`, never `DEFAULT`. Its factory value is
`CONFIG_APP_PORT_DEFAULT_POLICY`, runtime-settable here.

Write all 7 bytes at once. Length != 7 → `INVALID_ATTR_VALUE_LEN`; byte 0 > 2, or any per-port byte > 3
→ `WRITE_REQ_REJECTED`. Changing defaults does **not** switch any outlet immediately — it only affects
the next power-up.

Example (hex) — system policy = ON, outlet 0 = ON, outlet 1 = LAST_STATE, outlets 2–5 = DEFAULT:

```
01 01 02 03 03 03 03
```

Last-known state is persisted to NVS through a debounce window (`CONFIG_APP_PORTS_COMMIT_DEBOUNCE_MS`,
default 5 s) to limit flash wear, so up to that window of state may be lost on a hard power cut.

## Advertising status byte

When `CONFIG_APP_ADV_STATUS_BYTE` is set, advertising manufacturer data is `FF FF <mask>` — `0xFFFF`
is the "no registered company" test ID and the final byte is the current port bitmask (same as the
`ports` read). It is refreshed on every state change, so a passive scanner tracks outlet state without
connecting.

## Security and pairing

Pairing is **Just Works** (no display/keypad → no passkey; LE Secure Connections, no MITM). Bonds
persist in NVS, so a paired client reconnects without re-pairing.

- **Control requires a bonded link** (`bonding_required`, default): only bonded peers read or switch
  outlets; the two DIS reads stay open.
- **Pairing window**: a medium button hold opens it (`CONFIG_APP_BLE_PAIRING_WINDOW_SEC`, default 60 s,
  LED breathe) — new bonds are accepted only while open. It closes on the first of: a new bond forming
  (`CONFIG_APP_BLE_CLOSE_PAIRING_ON_BOND`; a bonded _reconnect_ doesn't count), a short button press
  (`CONFIG_APP_BLE_CANCEL_PAIRING_ON_PRESS`), or the timeout.
- **Factory reset** (long button hold) erases the NVS partition — config **and** bonds — then reboots.

`CONFIG_APP_BLE_SECURITY=open` drops the encryption requirement (any client can control) for bench testing.

## Firmware update (OTA)

The strip has two app partitions (`ota_0`/`ota_1`); an update streams into the inactive one and the
device reboots into it. There is **no Wi-Fi** — the connected client (the CLI) is the image source.
No image signing (single-user build), but `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE` reverts an image
that fails to boot far enough to mark itself valid.

`ota_ctrl` write (1–5 bytes): `op [+ args]`

| op   | name   | args                | effect                                                |
| ---- | ------ | ------------------- | ----------------------------------------------------- |
| 0x01 | BEGIN  | total_size (u32 LE) | open the inactive slot for a `total_size`-byte image  |
| 0x02 | END    | —                   | finalise + validate the image, stage it for next boot |
| 0x03 | ABORT  | —                   | cancel the in-progress update                         |
| 0x04 | REBOOT | —                   | restart now (client expects the link to drop)         |

`ota_data` write: raw image bytes in order, chunked to the MTU. The device tracks the offset and
rejects out-of-order / over-long writes; `END` requires the full image and runs ESP-IDF's validation.

While a transfer is open (`BEGIN` → `END`/`ABORT`) the status LED double-blinks. If the flashing client
disconnects mid-transfer the session is aborted (the inactive slot is left untouched).

```
BEGIN(total) → ota_data × N → END → REBOOT
```

A failed transfer only touches the inactive slot — the running firmware is untouched until a valid
image is staged. Running version is at DIS Firmware Revision (`0x2A26`).

## Connection limits

`CONFIG_BT_NIMBLE_MAX_CONNECTIONS` (default 5) caps concurrent clients. Advertising pauses when full,
resumes when a slot frees. Dropped links are reclaimed by the ~4 s supervision timeout.

## Outlet index → relay GPIO

Outlet index _n_ (the byte clients write) maps to a relay GPIO via `RELAY_GPIO[]` in `main/relay.c`
(see [`HARDWARE.md`](HARDWARE.md) for the pin table). Edit that table if a board revision rewires the
relays.
