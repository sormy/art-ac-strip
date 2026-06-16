# art-ac-strip BLE interface

> Everything the strip knows how to do, it does over one small Bluetooth service. No cloud, no
> Wi-Fi, no app store — just a handful of characteristics and the three bytes that flip a relay.

## Discovery

On boot the strip starts shouting its name into the void: it advertises as `art-ac-strip-XXXXXX`,
where `XXXXXX` is the lower 3 bytes of the ESP32-C3's factory BT MAC in lowercase hex. The same
string is the standard **Device Information Service** Serial Number (`0x180A` → `0x2A25`), so even a
dumb generic scanner knows what it found.

The 31-byte advertising budget is tight, so when `CONFIG_APP_ADV_STATUS_BYTE` is set (default) the
full name steps back into the **scan response** and the primary advertisement carries the port
status byte (below) instead. Both fit, nobody starves.

All multi-byte fields are little-endian.

## Services and characteristics

One custom service (UUID base `d05e0000-d055-4d05-e000-d055e6d055e6`, pinned in `main/ble.c`; the
slot byte at offset 12 tells the characteristics apart):

| Characteristic | Slot | Operations          | Purpose                                          |
| -------------- | ---- | ------------------- | ------------------------------------------------ |
| `ports`        | 02   | read, write, notify | outlet on/off state + control                    |
| `defaults`     | 03   | read, write         | per-port power-on policy + system policy         |
| `ota_ctrl`     | 04   | write               | firmware update control (begin/end/abort/reboot) |
| `ota_data`     | 05   | write               | firmware image bytes                             |
| DIS serial #   | —    | read (`0x2A25`)     | `art-ac-strip-XXXXXX`                            |
| DIS fw rev #   | —    | read (`0x2A26`)     | running firmware version                         |

Who's allowed to touch the four control characteristics depends on the security mode — the full
story, including the no-bond `open+hmac` mode, lives in [`SECURITY.md`](SECURITY.md). The short
version: in the default `bonding_required` mode they demand an encrypted (bonded) link and the stack
slams the door on unbonded peers with an authentication ATT error. The two DIS reads are always open
— your serial number was never a secret.

## `ports`

The main event. One characteristic that both reports outlet state and takes commands.

### Read / notify (status, 1 byte)

A single byte bitmask: **bit _n_ = outlet _n_ ON** (bits 0–5; bits 6–7 are always 0 and have nothing
to say). Subscribe (CCCD) and the strip pushes that byte on every state change — a BLE write
or a boot-time restore (the button does pairing and factory reset, not outlets); if reality changed,
you hear about it.

### Write (command, 3 bytes)

Three bytes, every time: `op | arg | value`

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

The parser is a pedant, and deliberately so — a bad command is rejected whole, never clamped, never
half-applied. Better an honest error than a relay you didn't ask for:

| Failure                         | ATT error                       |
| ------------------------------- | ------------------------------- |
| length != 3                     | `INVALID_ATTR_VALUE_LEN` (0x0D) |
| op ∉ {0x01…0x05}                | `WRITE_REQ_REJECTED` (0xFC)     |
| SET_PORT / TOGGLE with port > 5 | `WRITE_REQ_REJECTED`            |
| SET_PORT with value > 1         | `WRITE_REQ_REJECTED`            |
| SET_MASK with any bit ≥ 6 set   | `WRITE_REQ_REJECTED`            |

## `defaults` (7 bytes)

This is where the strip decides who it wants to be when the power comes back. Byte 0 = the **system
policy** that `DEFAULT` ports inherit; bytes 1–6 = per-port power-on policy (outlet 0–5). Byte 0
sits first on purpose, so a future board with more outlets can grow off the end without shoving it
around.

| value | policy     | behaviour on power-up                                    |
| ----- | ---------- | -------------------------------------------------------- |
| 0     | OFF        | outlet stays off                                         |
| 1     | ON         | outlet turns on                                          |
| 2     | LAST_STATE | restore the outlet's last on/off state                   |
| 3     | DEFAULT    | inherit the system policy (byte 0) — per-port bytes only |

Byte 0 (system policy) takes only `OFF`/`ON`/`LAST_STATE` — it can't inherit from itself, so
`DEFAULT` is off the menu. Its factory value is `CONFIG_APP_PORT_DEFAULT_POLICY`, overridable here
at runtime.

Write all 7 bytes at once. Length != 7 → `INVALID_ATTR_VALUE_LEN`; byte 0 > 2, or any per-port
byte > 3 → `WRITE_REQ_REJECTED`. And note: changing defaults switches nothing _now_ — it's a letter
to your future self, read only at the next power-up.

Example (hex) — system policy = ON, outlet 0 = ON, outlet 1 = LAST_STATE, outlets 2–5 = DEFAULT:

```
01 01 02 03 03 03 03
```

Last-known state is persisted to NVS through a debounce window
(`CONFIG_APP_PORTS_COMMIT_DEBOUNCE_MS`, default 5 s) to spare the flash, so a hard power cut can
swallow up to that last window of state.

## Advertising status byte

When `CONFIG_APP_ADV_STATUS_BYTE` is set, the advertising manufacturer data reads `FF FF <mask>` —
`0xFFFF` is the "no registered company" test ID (we never paid the Bluetooth SIG for a real one) and
the final byte is the current port bitmask, same as the `ports` read. It's refreshed on every state
change, so a passive scanner can watch your outlets without ever connecting. Convenient, and a
reminder that outlet state is public information by design.

## Security and pairing

> The current shipping behaviour. For the bigger picture — `open`, `open+hmac`, and the threat model
> — see [`SECURITY.md`](SECURITY.md).

Pairing is **Just Works**: a power strip has no screen and no keypad, so there's no passkey to
compare (LE Secure Connections, no MITM). Bonds persist in NVS, so a paired client comes home
without knocking twice.

- **Control requires a bonded link** (`bonding_required`, default): only bonded peers read or switch
  outlets; the two DIS reads stay open to everyone.
- **Pairing window**: a medium button hold cracks it open (`CONFIG_APP_BLE_PAIRING_WINDOW_SEC`,
  default 60 s, LED breathing the whole time) — new bonds are accepted only while it's open. It
  shuts on the first of: a new bond forming (`CONFIG_APP_BLE_CLOSE_PAIRING_ON_BOND`; a returning
  bonded client doesn't count), a short button press (`CONFIG_APP_BLE_CANCEL_PAIRING_ON_PRESS`), or
  the timeout.
- **Factory reset** (long button hold): wipes the NVS partition — config **and** bonds — then
  reboots with no memory of anyone.

`CONFIG_APP_BLE_SECURITY=open` throws the encryption requirement out entirely (any client can
control), which is strictly a bench-testing convenience and a bad idea anywhere with neighbours.

## Firmware update (OTA)

Two app partitions (`ota_0`/`ota_1`): an update streams into whichever one _isn't_ running, then the
strip reboots into it — so a botched flash can't brick the firmware you're standing on. There's **no
Wi-Fi** here; the connected client (the CLI) _is_ the image source. No image signing (single-user
build), but `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE` quietly reverts an image that can't boot far
enough to vouch for itself.

`ota_ctrl` write (1–5 bytes): `op [+ args]`

| op   | name   | args                | effect                                                |
| ---- | ------ | ------------------- | ----------------------------------------------------- |
| 0x01 | BEGIN  | total_size (u32 LE) | open the inactive slot for a `total_size`-byte image  |
| 0x02 | END    | —                   | finalise + validate the image, stage it for next boot |
| 0x03 | ABORT  | —                   | cancel the in-progress update                         |
| 0x04 | REBOOT | —                   | restart now (client expects the link to drop)         |

`ota_data` write: raw image bytes in order, chunked to the MTU. The device counts offsets and
refuses anything out-of-order or over-long; `END` insists on the whole image and runs ESP-IDF's
validation before it'll commit. The status LED double-blinks for the whole `BEGIN` → `END`/`ABORT`
window. Drop the link mid-flash and the session aborts — the inactive slot is left untouched, no
harm done.

```
BEGIN(total) → ota_data × N → END → REBOOT
```

A failed transfer only ever touches the inactive slot; the running firmware sails on untouched until
a valid image is staged. The version you're actually running is at DIS Firmware Revision (`0x2A26`).

## Connection limits

`CONFIG_BT_NIMBLE_MAX_CONNECTIONS` (default 5) caps concurrent clients. Hit the cap and advertising
politely goes quiet, resuming the moment a slot frees. Links that vanish without saying goodbye are
reclaimed by the ~4 s supervision timeout.

## Outlet index → relay GPIO

Outlet index _n_ (the byte clients write) maps to a physical relay GPIO via `RELAY_GPIO[]` in
`main/relay.c` (the pin table lives in [`HARDWARE.md`](HARDWARE.md)). If a board revision rewires
the relays, that table is the one place to fix it.
