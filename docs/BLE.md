# art-ac-strip BLE interface

> Everything the strip knows how to do, it does over one small Bluetooth service. No cloud, no
> Wi-Fi, no app store — just a handful of characteristics and the three bytes that flip a relay.

## Discovery

On boot the strip starts shouting its name into the void: it advertises as `art-ac-strip-XXXXXX`,
where `XXXXXX` is the lower 3 bytes of the ESP32-C3's factory BT MAC in lowercase hex. The same
string is the standard **Device Information Service** Serial Number (`0x180A` → `0x2A25`), so even a
dumb generic scanner knows what it found.

The **primary advertisement** carries the name plus the manufacturer data (mode byte, and the status
byte when `CONFIG_APP_ADV_STATUS_BYTE` is set) — flags 3 + name 21 + manufacturer data 6 = 30 of the
31-byte budget. Keeping the name in the primary advert (not a scan response) means **passive**
scanners — Home Assistant, ESPHome Bluetooth proxies, and adapters that don't surface scan responses —
discover the strip by name without needing a scan-request round-trip.

All multi-byte fields are little-endian.

## Services and characteristics

One custom service (UUID base `d05e0000-d055-4d05-e000-d055e6d055e6`, pinned in `main/ble.c`; the
slot byte at offset 12 tells the characteristics apart):

| Characteristic | Slot | Operations          | Purpose                                          |
| -------------- | ---- | ------------------- | ------------------------------------------------ |
| `ports`        | 02   | read, write, notify | outlet on/off state + control                    |
| `defaults`     | 03   | read, write, notify | per-port power-on policy + system power-on policy         |
| `ota_ctrl`     | 04   | write               | firmware update control (begin/end/abort/reboot) |
| `ota_data`     | 05   | write               | firmware image bytes                             |
| `counter`      | 06   | read                | open+hmac replay counter (for client resync)     |
| `enroll`       | 07   | write               | open+hmac secret enrollment (window only)        |
| DIS serial #   | —    | read (`0x2A25`)     | `art-ac-strip-XXXXXX`                            |
| DIS fw rev #   | —    | read (`0x2A26`)     | running firmware version                         |

The `counter`/`enroll` pair exists only in the `open+hmac` build.

Who's allowed to touch the four control characteristics depends on the security mode — the full
story lives in [`SECURITY.md`](SECURITY.md). The short version: the **default** `bonding_required`
mode demands an encrypted (bonded) link; the opt-in `open+hmac` mode keeps a plaintext link but
requires every control _write_ to be signed (below). Reads are always open — your serial number was
never a secret.

## `ports`

The main event. One characteristic that both reports outlet state and takes commands.

### Read / notify (status, 1 byte)

A single byte bitmask: **bit _n_ = outlet _n_ ON** (bits 0–5; bits 6–7 are always 0 and have nothing
to say). Subscribe (CCCD) and the strip **pushes the current value immediately**, then pushes it again
on every change — a BLE write or a boot-time restore (the button does pairing and factory reset, not
outlets); if reality changed, you hear about it.

**Notify is event-based and self-seeding** — every notifiable characteristic (`ports`, `defaults`)
sends its current value the moment you subscribe, then every change after. So a client never needs to
read to get the initial state: subscribe and the value arrives. This matters because **a read of an
encrypted characteristic on an unbonded link wedges it on BlueZ/Linux** (the host's `ReadValue` retries
pairing forever — fine on CoreBluetooth, and fine for the ESP32 server, but a Linux-central trap).
Notify sidesteps it entirely: the CCCD subscribe isn't encryption-gated, and the value is pushed, never
pulled. Prefer subscribe over read for any state you'll want again.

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

In `open+hmac` these three bytes are the _inner command_ of a signed write (see
[open+hmac](#openhmac-signed-writes)); in `open`/`bonding_required` they're written bare.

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
power-on policy** that `DEFAULT` ports inherit; bytes 1–6 = per-port power-on policy (outlet 0–5). Byte 0
sits first on purpose, so a future board with more outlets can grow off the end without shoving it
around.

Like `ports`, `defaults` **notifies** — subscribe and the current 7 bytes arrive immediately, then
again whenever another client changes them. There's no advert for `defaults` (too big), so notify is
the way to read it without a read: subscribe, don't `ReadValue` (the encrypted-read-on-unbonded trap).

| value | policy     | behaviour on power-up                                    |
| ----- | ---------- | -------------------------------------------------------- |
| 0     | OFF        | outlet stays off                                         |
| 1     | ON         | outlet turns on                                          |
| 2     | LAST_STATE | restore the outlet's last on/off state                   |
| 3     | DEFAULT    | inherit the system power-on policy (byte 0) — per-port bytes only |

Byte 0 (system power-on policy) takes only `OFF`/`ON`/`LAST_STATE` — it can't inherit from itself, so
`DEFAULT` is off the menu. Its factory value is `CONFIG_APP_PORT_DEFAULT_POLICY`, overridable here
at runtime.

Write all 7 bytes at once. Length != 7 → `INVALID_ATTR_VALUE_LEN`; byte 0 > 2, or any per-port
byte > 3 → `WRITE_REQ_REJECTED`. And note: changing defaults switches nothing _now_ — it's a letter
to your future self, read only at the next power-up.

Example (hex) — system power-on policy = ON, outlet 0 = ON, outlet 1 = LAST_STATE, outlets 2–5 = DEFAULT:

```
01 01 02 03 03 03 03
```

Last-known state is persisted to NVS through a debounce window
(`CONFIG_APP_PORTS_COMMIT_DEBOUNCE_MS`, default 5 s) to spare the flash, so a hard power cut can
swallow up to that last window of state.

## Advertising manufacturer data

The advertising manufacturer data reads `FF FF <mode> [<status>]`:

| Byte | Meaning |
| ---- | ------- |
| `FF FF` | `0xFFFF` "no registered company" test ID (we never paid the Bluetooth SIG for one) |
| `<mode>` | security mode: `1` = `bonding_required`, `0` = open / open+hmac. Always present. |
| `<status>` | current port bitmask, same as the `ports` read. Present only when `CONFIG_APP_ADV_STATUS_BYTE` is set (default). |

The **mode** byte lets a passive scanner (Home Assistant) tell a bonding strip from an open one
*without connecting* — no read or write on an unbonded encrypted link, which is what would otherwise
wedge a characteristic (see the bonding notes). hmac isn't flagged here; it's detected from the
`counter` characteristic's presence during discovery. The **status** byte is refreshed on every state
change, so a scanner can watch outlets without connecting — outlet state is public by design.

## Security and pairing

> The **default** mode, `bonding_required`. (Opt into `open+hmac` — signed writes below — for a
> no-bond link that roams; for all three modes and the threat model see [`SECURITY.md`](SECURITY.md).)

Pairing is **Just Works**: a power strip has no screen and no keypad, so there's no passkey to
compare (LE Secure Connections, no MITM). Bonds persist in NVS, so a paired client comes home
without knocking twice.

- **Control requires a bonded link** (`bonding_required`): only bonded peers read or switch outlets;
  the two DIS reads stay open to everyone.
- **Pairing window**: a medium button hold cracks it open (`CONFIG_APP_BLE_PAIRING_WINDOW_SEC`,
  default 60 s, LED breathing the whole time) — new bonds are accepted only while it's open. It
  shuts on the first of: a new bond forming (`CONFIG_APP_BLE_CLOSE_PAIRING_ON_BOND`; a returning
  bonded client doesn't count), a short button press (`CONFIG_APP_BLE_CANCEL_PAIRING_ON_PRESS`), or
  the timeout.
- **Factory reset** (long button hold): wipes the NVS partition — config **and** bonds — then
  reboots with no memory of anyone.

`CONFIG_APP_BLE_SECURITY=open` throws the encryption requirement out entirely (any client can
control), which is strictly a bench-testing convenience and a bad idea anywhere with neighbours.
Layer `CONFIG_APP_BLE_HMAC_AUTH=y` on top for the host-friendly `open+hmac` mode below.

### open+hmac signed writes

Plaintext link, but `ports`/`defaults`/`ota_*` **writes** must be signed; reads stay open. There's
no handshake and no per-connection state — each write stands alone, which is what lets it survive
Home Assistant's connection pooling and Bluetooth proxies. Every control write is an envelope:

```
command ‖ counter (8 B LE) ‖ HMAC-SHA256(secret, command ‖ counter)   [first 16 B]
```

- `command` is the same bytes `open`/`bonding_required` take (the tables above) — the signature
  wraps it, byte-for-byte unchanged.
- The strip recomputes the 16-byte tag against each enrolled secret; no match →
  `INSUFFICIENT_AUTHEN`, wrong total length → `INVALID_ATTR_VALUE_LEN`.
- `counter` (u64) must exceed the highest the strip has honoured, which it remembers across reboots
  (reserve-ahead NVS, so not every write touches flash). A replayed or stale write →
  `WRITE_REQ_REJECTED`. A client that lost track (fresh install, restored backup) reads `counter` to
  resync to `last + 1`.

Enrollment reuses the button-gated window (same gesture/LED as bonding): while it's open, a 32-byte
**write to `enroll`** stores a secret in NVS (deduped — re-enrolling an existing secret is a no-op).
Writes outside the window are rejected (`INSUFFICIENT_AUTHEN`), as is a wrong length
(`INVALID_ATTR_VALUE_LEN`).

The table holds a small fixed number of secrets (a firmware constant, 6 by default). When it's
**full**, behaviour is a build option:

- default (`CONFIG_APP_BLE_HMAC_EVICT_OLDEST=y`) — the new secret **overwrites the oldest** (rolling
  allow-list, logged), so enrollment never dead-ends; the least-recently-enrolled client silently
  loses access.
- with it off — the enroll is rejected with **`INSUFFICIENT_RES`**; clear room with a factory reset
  (long button hold), which wipes the secrets along with everything else.

The secret table is the no-bond analogue of the bond table; see [`SECURITY.md`](SECURITY.md) for the
model and threat boundaries.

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

In `open+hmac` every `ota_ctrl` and `ota_data` write is signed like any other control write; the
counter just keeps climbing across the stream.

A failed transfer only ever touches the inactive slot; the running firmware sails on untouched until
a valid image is staged. The version you're actually running is at DIS Firmware Revision (`0x2A26`).

## Connection limits

`CONFIG_BT_NIMBLE_MAX_CONNECTIONS` (default 5) caps concurrent clients. Hit the cap and advertising
politely goes quiet, resuming the moment a slot frees. Links that vanish without saying goodbye are
reclaimed by the ~4 s supervision timeout. On an open link anyone in range can occupy a slot, and
the strip doesn't fight back beyond that timeout — sustained connection-squatting from close range
is a denial-of-service it doesn't try to win (see [`SECURITY.md`](SECURITY.md)).

## Outlet index → relay GPIO

Outlet index _n_ (the byte clients write) maps to a physical relay GPIO via `RELAY_GPIO[]` in
`main/relay.c` (the pin table lives in [`HARDWARE.md`](HARDWARE.md)). If a board revision rewires
the relays, that table is the one place to fix it.
