# art-ac-strip BLE interface

> Everything the strip does, it does over one small Bluetooth service. No cloud, no app — just a
> handful of characteristics and the two bytes that flip a relay. Wi-Fi builds expose the same model
> over a local REST API ([WIFI.md](WIFI.md)); this doc is the Bluetooth side.

The outlet count **N** is set at build time (`CONFIG_APP_PORTS_COUNT`, default 6) and reported on the
wire by [`info`](#info); clients read it at connect and size fields off it, so one CLI/integration
binary drives any strip with no rebuild. All multi-byte fields are little-endian. **This doc describes
the common strip — ≤8 outlets, a one-byte status mask; [Outlet count & scaling](#outlet-count--scaling)
covers what changes above 8** (up to the 255-outlet protocol ceiling).

## Discovery

The strip advertises as `art-ac-strip-XXXXXX` (`XXXXXX` = the low 3 bytes of the ESP32-C3's factory
BT MAC, lowercase hex), which doubles as the DIS Serial Number (`0x180A` → `0x2A25`).

The name rides the **primary advertisement** next to the manufacturer data, so **passive** scanners
(Home Assistant, ESPHome proxies) find the strip by name with no scan-request round-trip. Budget:
flags 3 + name 21 + mfg 6 = 30, a byte to spare (mfg = `FF FF` + settings + one status byte). Above 8
outlets the status mask grows and eventually leaves the advert — see [Outlet count & scaling](#outlet-count--scaling).

## Services and characteristics

One custom service (base `d05e0000-d055-4d05-e000-d055e6d055e6`; the slot byte at offset 12 tells
the characteristics apart):

| Characteristic    | Slot | Operations          | Purpose                                   |
| ----------------- | ---- | ------------------- | ----------------------------------------- |
| `ports`           | 02   | read, write, notify | outlet state + control                    |
| `power_on_policy` | 03   | read, write, notify | per-port + system power-on policy         |
| `ota_ctrl`        | 04   | write               | firmware-update control                   |
| `ota_data`        | 05   | write               | firmware image bytes                      |
| `counter`         | 06   | read                | `open+hmac-cmd` replay counter            |
| `enroll`          | 07   | write               | `open+hmac-cmd` enrollment (window only)  |
| `info`            | 08   | read                | contract version + outlet count           |
| `name`            | 0B   | read, write         | the strip's name (UTF-8; empty = unset)   |
| `wifi`            | 0C   | read, write         | join a Wi-Fi network; its state + address |
| `logs`            | 09   | notify, write       | log stream; a write replays the backlog   |
| `debug`           | 0A   | read, write, notify | test hooks: state (read/notify) + drive   |
| DIS serial #      | —    | read (`0x2A25`)     | `art-ac-strip-XXXXXX`                     |
| DIS fw rev #      | —    | read (`0x2A26`)     | running firmware version                  |

`counter`/`enroll` exist only in the `open+hmac-cmd` build; `logs` (`CONFIG_APP_DEBUG_LOGS`) and
`debug` (`CONFIG_APP_DEBUG_HOOKS`) only in the debug profile — both compiled out of release. `wifi` exists in
BLE + Wi-Fi builds while `CONFIG_APP_BLE_WIFI_SETUP` is on (the default).

`logs` streams live output; **a write replays the buffered since-boot backlog**. The firmware can't
push it on subscribe — that notify lands before the central arms its handler and is lost — so the client
subscribes, then writes once (payload ignored).

**Access by mode.** Who may do what to each characteristic. "bond" = needs the persistent bonded
(encrypted) link; "open" = no auth; "—" = operation unsupported.

`bonded` (default) — every protected operation needs the bond, reads included:

| Characteristic             | Read | Write | Notify |
| -------------------------- | ---- | ----- | ------ |
| `ports`, `power_on_policy` | bond | bond  | bond   |
| `name`, `wifi`             | bond | bond  | —      |
| `info`                     | bond | —     | —      |
| `ota_ctrl`, `ota_data`     | —    | bond  | —      |
| `logs` (debug)             | —    | open  | open   |
| `debug` (debug)            | open | open  | open   |
| DIS serial, DIS fw rev     | open | —     | —      |

`open+hmac-cmd` — reads and notify are open; only writes are authenticated (HMAC). `open` is identical
but writes are unsigned (bench-only):

| Characteristic             | Read | Write   | Notify |
| -------------------------- | ---- | ------- | ------ |
| `ports`, `power_on_policy` | open | signed¹ | open   |
| `name`, `wifi`             | open | signed¹ | —      |
| `info`                     | open | —       | —      |
| `ota_ctrl`, `ota_data`     | —    | signed¹ | —      |
| `counter`                  | open | —       | —      |
| `enroll`                   | —    | window² | —      |
| `logs` (debug)             | —    | open    | open   |
| `debug` (debug)            | open | open    | open   |
| DIS serial, DIS fw rev     | open | —       | —      |

¹ HMAC-signed in `open+hmac-cmd`, unsigned in `open`. ² accepted only while the pairing window is open.

So on a **release** `bonded` strip an unbonded peer learns only serial/version (never secret) and can
never read, switch, or even _watch_ an outlet. **Debug builds are a different story: the `debug`
characteristic is an open backdoor** — it streams live state and injects button holds/reboots, so an
unbonded peer can watch the strip and even open the pairing window to bond itself. That's insecure by
design and safe only because `debug`/`logs` are compiled out of release. See
[Security](#security-and-pairing).

## `info`

Two bytes, read-only: `version | port_count` — `01 06` on a stock 6-outlet strip. `port_count` is a
`uint8` (1..255). Read it first: N sizes the `status` and `power_on_policy` payloads. The version byte
is `1`; centrals can ignore it until a v2 contract diverges. Read post-connect (post-bond in `bonded`);
it never changes, so there's no notify.

## `name`

The strip's name — a label for people, beside the fixed `art-ac-strip-XXXXXX` id. The advert and the
GAP device name stay the id, so discovery never depends on it. A read returns the UTF-8 bytes (none
while unset); a write of 1–32 bytes sets it, an empty write clears it. Control or format (Unicode Cf)
characters or invalid UTF-8 → `WRITE_REQ_REJECTED`; over 32 bytes → `INVALID_ATTR_VALUE_LEN`; a name
that can't be saved → `UNLIKELY_ERROR`. Signed like a control write in `open+hmac-cmd`. Wi-Fi builds
share it with the LAN ([`PUT /v1/name`](WIFI.md#put-v1name)).

## `wifi`

Sets up Wi-Fi without leaving your own network: a client that may already control the strip hands it
a network to join, then reads how the join went — the BLE side of
[`PUT /v1/wifi`](WIFI.md#put-v1wifi), station mode only. Gated like `name`; no pairing window needed.

**Write** `ssid_len | ssid | psk` — `ssid_len` 1–32, then the SSID bytes, then the password (8–63
bytes; none for an open network). The strip starts the join and answers at once; nothing is saved
until the network gives it an address. A bad layout, a NUL, or lengths out of bounds →
`WRITE_REQ_REJECTED`; over 96 bytes → `INVALID_ATTR_VALUE_LEN`.

```
04 68 6f 6d 65 68 75 6e 74 65 72 32 32   # "home", password "hunter22"
```

**Read** seven bytes: `mode | state | error | ip[4]`.

| byte  | values                                                                                              |
| ----- | --------------------------------------------------------------------------------------------------- |
| mode  | 0 none, 1 station, 2 ap                                                                             |
| state | 0 idle, 1 joining, 2 connected, 3 retrying, 4 serving                                               |
| error | why the last join failed: 0 none, 1 auth_failed, 2 ssid_not_found, 3 join_failed, 4 storage_failed |
| ip    | IPv4 address in order (`c0 a8 01 d0` = 192.168.1.208); zeros while the strip has none               |

Poll it after a write: `joining`, then `connected` with an address, or the old setting back with
`error` set. The error stands until a join succeeds.

The read never carries the SSID or password; the write is exactly as private as the BLE mode (see
[WIFI.md](WIFI.md#setting-it-up)). On an `hmac` LAN, an `open+hmac-cmd` strip's BLE secret keys the
LAN too; a `bonded` strip enrolls its LAN key over the LAN, in a second button window.

## `ports`

Reports outlet state and takes commands.

### Read / notify — status (1 byte)

An 8-bit LE bitmask: **bit _n_ = outlet _n_ ON** (bits ≥ N always 0). Strips with more than 8 outlets
send a wider mask — see [Outlet count & scaling](#outlet-count--scaling).

**Read for the current value, then subscribe (CCCD) for changes.** Don't depend on a value being
pushed _on_ subscribe: on a bonded reconnect the stack restores the persisted CCCD, so the central's
`StartNotify` writes no new value and fires no fresh subscribe, and the one restore-time push is
dropped before the central arms its notify handler — the load stalls. A read is request/response and
always returns the current state. Reads are safe here (the wedge below never arises): a bonding
build is always bonded once connected, an open build is plaintext. Status is also mirrored into the
advert, so a passive scanner tracks it without connecting.

**Subscriptions persist only in `bonded` mode.** Per GATT (Bluetooth Core Spec v5.4, Vol 3, Part G,
§3.3.3.3), a Client Characteristic Configuration descriptor is persistent across connections *for bonded
clients*. So a `bonded` strip restores a returning client's CCCDs and resumes notifications with **no
re-subscribe** — the firmware persists the CCCD and fires a `reason=restore` subscribe on reconnect.
On `open` and `open+hmac-cmd` there is no bond, so CCCDs are per-connection: a reconnecting client must
`StartNotify` again. Either way, read the current value on connect — a persisted CCCD fires no push.

> The wedge to avoid: a read of an _encrypted_ characteristic on an _unbonded_ link hangs on
> BlueZ/Linux (`ReadValue` retries pairing forever — BlueZ #21). This strip never exposes that
> combination, so read freely; just never read an encrypted char before the link is bonded.

### Write — command (1–2 bytes)

`op` then an argument sized to the op — a per-outlet flip is 2 bytes, a bulk on/off just 1. Names read
as **scope + action**: `PORT_*` hit one outlet, `ALL_*` hit every outlet.

| op   | name        | argument    | bytes         | effect                        |
| ---- | ----------- | ----------- | ------------- | ----------------------------- |
| 0x01 | ALL_MASK    | outlet mask | 1 + ceil(N/8) | set all outlets from the mask |
| 0x02 | PORT_ON     | port 0..N-1 | 2             | turn one outlet on            |
| 0x03 | PORT_OFF    | port 0..N-1 | 2             | turn one outlet off           |
| 0x04 | PORT_TOGGLE | port 0..N-1 | 2             | flip one outlet               |
| 0x05 | ALL_ON      | —           | 1             | all on                        |
| 0x06 | ALL_OFF     | —           | 1             | all off                       |

```
02 03   # outlet 3 on
04 00   # toggle outlet 0
01 05   # mask 0x05 → outlets 0 and 2 on, rest off
06      # all off
```

Only `ALL_MASK` grows with the outlet count (its mask is `ceil(N/8)` bytes) — the index and the bulk
ops are fixed-width; see [Outlet count & scaling](#outlet-count--scaling). In `open+hmac-cmd` the command
is the inner payload of a [signed write](#openhmac-cmd-signed-writes); otherwise it goes bare.

The parser is a pedant — a bad command is rejected whole, never clamped, never half-applied:

| Failure                       | ATT error                       |
| ----------------------------- | ------------------------------- |
| length wrong for the op       | `INVALID_ATTR_VALUE_LEN` (0x0D) |
| op ∉ {0x01…0x06}              | `WRITE_REQ_REJECTED` (0xFC)     |
| `PORT_*` with port ≥ N        | `WRITE_REQ_REJECTED`            |
| `ALL_MASK` with a bit ≥ N set | `WRITE_REQ_REJECTED`            |

## `power_on_policy` (`1 + ceil(N/4)` bytes)

Who the strip wants to be when the power comes back. **Byte 0 = the system policy** that `INHERIT`
ports follow; bytes 1.. pack the per-port policies **2 bits each, 4 per byte, LSB-first** (outlet
_p_ → byte `1 + p/4`, bits `(p%4)*2`). System byte first so a bigger N grows off the end. N=6 → 3
bytes; 16 → 5.

| value | policy     | on power-up                                        |
| ----- | ---------- | -------------------------------------------------- |
| 0     | OFF        | stays off                                          |
| 1     | ON         | turns on                                           |
| 2     | LAST_STATE | restores its last on/off state                     |
| 3     | INHERIT    | follows the system policy (byte 0) — per-port only |

The system byte can't inherit from itself, so it takes only `OFF`/`ON`/`LAST_STATE` (factory default
`CONFIG_APP_FACTORY_SYSTEM_POLICY`). The 2-bit per-port fields are always 0–3 — always valid — so
only byte 0 can be out of range; padding bits past N are written 0 and ignored.

Write the whole value at once (length mismatch → `INVALID_ATTR_VALUE_LEN`; byte 0 > 2 →
`WRITE_REQ_REJECTED`). Like `ports`, **read it for the current value, then subscribe for changes**
(it has no advert, so a subscription is the only live channel). Changing it switches nothing _now_ —
it's a letter to your future self, opened at the next power-up.

```
# system ON, outlet 0 ON, outlet 1 LAST_STATE, outlets 2–5 INHERIT
01 F9 0F      # byte0=01; ports 0–3 → F9; ports 4–5 → 0F
```

Last-known state is debounced to NVS (`CONFIG_APP_PORTS_COMMIT_DEBOUNCE_MS`, default 5 s) to spare
the flash, so a hard power cut can lose up to that last window.

## Advertising manufacturer data

`FF FF <settings> [<status>]`:

| Field        | Meaning                                                                      |
| ------------ | ---------------------------------------------------------------------------- |
| `FF FF`      | `0xFFFF`, the SIG's "no company assigned" test ID                            |
| `<settings>` | always present: **bit 0** bonded, **bit 1** window open, **bit 2** hmac, **bit 3** Wi-Fi |
| `<status>`   | one-byte LE outlet bitmask, same as the `ports` read                         |

The **settings** byte carries the security mode, so a passive scanner knows it _without connecting_:
bit 0 = `bonded`, bit 2 = `open+hmac-cmd`, neither = `open`. Bit 0 keeps a client from touching an
encrypted characteristic before the bond completes (that combination hangs `ReadValue` on BlueZ/Linux —
[#21](https://github.com/bluez/bluez/issues/21)); bit 2 means a client never reads the mode off a GATT
table, whose discovery can come back cut short. Firmware from before bit 2 leaves it clear: a `counter`
characteristic still means hmac. Bit 1 is set while the pairing window is open, so a client picks out
the strip whose button was just held. Bit 3 marks a Wi-Fi build: a hub on the network (Home Assistant)
reaches it over the LAN, never over Bluetooth — join it to Wi-Fi first (`art-ac-strip wifi`). The
remaining bits are reserved. The status byte appears only with `CONFIG_APP_ADV_STATUS_BYTE` — on by default because it delivers outlet-change
notifications passively, with no persistent connection. It's a convenience/privacy trade the operator
owns: turn it off and outlet state stays off the air, read only over a connection. (Above 8 outlets the
status widens; above 16 it leaves the advert entirely — see [Outlet count & scaling](#outlet-count--scaling).)

## Security and pairing

Default mode is `bonded`. For `open` / `open+hmac-cmd` and the full threat model, see
[`SECURITY.md`](SECURITY.md).

Pairing is **Just Works** (no screen, no keypad → no passkey; LE Secure Connections, no MITM). Bonds
persist in NVS, so a paired client comes home without knocking twice.

- **Control needs a bonded link** — only bonded peers read, switch, **or subscribe to** outlets; the
  two DIS reads (and, in debug builds, the `logs` notify) stay open. An unbonded access returns
  `INSUFFICIENT_AUTHEN` (0x05) on purpose — that's the code that makes the central pair, so first
  contact bonds and then gets in. (The mirror of `open+hmac-cmd`'s `AUTH_FAILED`, which must *not*.)
- **Pairing window** — a medium button-hold cracks it open (`CONFIG_APP_PAIRING_WINDOW_SEC`,
  default 30 s; Wi-Fi builds: `CONFIG_APP_SETUP_WINDOW_SEC`, 5 min; LED breathing). New bonds are
  accepted only while it's open. It shuts on the first of: a new bond completing (a _returning_ bonded client doesn't count), an accepted `enroll` write
  (one credential per window), a short button press, or the timeout.
- **Factory reset** (long button-hold) — wipes NVS, config _and_ bonds, then reboots with no memory
  of anyone.

`open` drops encryption entirely (anyone in range can switch outlets) — bench-only. Build with
`BLE_AUTH=hmac` for `open+hmac-cmd`.

### open+hmac-cmd signed writes

**The one un-simple corner, forced by the proxy topology.** Bonds are per-adapter and don't roam:
bonded mode would mean carrying the strip to each Home Assistant adapter to pair it, and ESPHome
proxies may not persist bonds at all. So open+hmac-cmd drops bonding for a plaintext link that roams
anywhere, signing each _write_ with an HMAC (replay counter, secret table, a tag per command). Each
write stands alone — no handshake, no session state — so it survives HA's pooling and proxy hops.
Reads stay open; only `ports` / `power_on_policy` / `name` / `wifi` / `ota_*` writes are signed:

```
command ‖ counter (8 B LE) ‖ HMAC-SHA256(secret, command ‖ counter)[:16]
```

- `command` is the same bytes the bare modes take — the signature wraps it untouched.
- Tag checked against every enrolled secret; no match → `AUTH_FAILED` (0x80), wrong length →
  `INVALID_ATTR_VALUE_LEN`. `AUTH_FAILED` sits in the ATT application-error range (0x80–0x9F), **not**
  `INSUFFICIENT_AUTHEN` (0x05): the strip authenticates by HMAC, never by a bond, so it must refuse a
  bad key without the 0x05 that tells a central "authenticate, then retry" — on which macOS/BlueZ open
  the pairing dialog. (Bonded mode is the opposite: there 0x05 is deliberate, see below.)
- `counter` (u64) must beat the highest the strip has honoured — remembered across reboots,
  reserve-ahead so not every write hits flash. Replay/stale → `WRITE_REQ_REJECTED`; a reserve that
  can't be saved → `UNLIKELY_ERROR` (0x0E), nothing applied. Lost track? Read `counter`, resume at
  `+1`. A Wi-Fi build with LAN `hmac` shares the counter and the secret table, so LAN writes advance
  it too ([WIFI.md](WIFI.md#signed-requests-hmac)); the LAN signs with a key derived from the secret,
  so a LAN message never passes for a BLE one.

**Enrollment** reuses the button window: a 32-byte write to `enroll` stores a secret (re-enrolling
an existing one is a no-op) and shuts the window — one credential per window, as with a bond.
Outside the window → `WRITE_REQ_REJECTED` (a shut window is a state refusal, no pairing); wrong
length → `INVALID_ATTR_VALUE_LEN`. The table holds a few secrets (6 by default); when **full**:

- default (`…EVICT_OLDEST=y`) — overwrite the oldest (rolling allow-list); enrollment never
  dead-ends.
- off — reject with `INSUFFICIENT_RES`; clear room with a factory reset.

## Firmware update (OTA)

Two app slots (`ota_0`/`ota_1`): the image streams into the one you're _not_ running, then the strip
reboots into it — a botched flash can't brick the firmware under your feet. Here a connected central
is the image source; Wi-Fi builds also take one over HTTP ([WIFI.md](WIFI.md#post-v1ota--post-v1reboot)).
No signing (single-user), but
`CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE` reverts an image that can't boot far enough to vouch for itself.

`ota_ctrl` write (1–5 bytes), `op [+ args]`:

| op   | name   | args                | effect                               |
| ---- | ------ | ------------------- | ------------------------------------ |
| 0x01 | BEGIN  | total_size (u32 LE) | open the inactive slot for the image |
| 0x02 | END    | —                   | validate + stage for next boot       |
| 0x03 | ABORT  | —                   | cancel                               |
| 0x04 | REBOOT | —                   | restart now (link drops)             |

`ota_data` write: raw image bytes in order, MTU-chunked. The device rejects out-of-order / over-long
writes; `END` insists on the whole image and runs ESP-IDF's validation before committing. LED
double-blinks `BEGIN`→`END`/`ABORT`; drop the link mid-flash and the session aborts, inactive slot
untouched. A second `BEGIN` restarts the session, so a flasher can retry; while another transport is
flashing (Wi-Fi builds), `BEGIN` is rejected. Every released firmware must take an update from the
current CLI, so the CLI keeps speaking every released version of these ops.

```
BEGIN(total) → ota_data × N → END → REBOOT
```

In `open+hmac-cmd` every OTA write is signed too; the counter keeps climbing across the stream. A failed
transfer only touches the inactive slot — the running firmware sails on. The version you're running
is at DIS Firmware Revision (`0x2A26`).

## `logs` (debug builds)

Present only when built with `CONFIG_APP_DEBUG_LOGS` (on in debug, off in release). Subscribe and each
`esp_log` line arrives as a UTF-8 notification; idle with no subscriber, best-effort under a burst
(lines drop, never queue forever), and it pauses while BLE buffers run low so it never starves
replies. An over-the-air mirror of the serial console — debugging without cracking the enclosure open.
Diagnostic only, not part of the control contract.

**Open by design, even in `bonded`.** `logs` is the one notify an unbonded peer may subscribe to —
so you can connect _without_ bonding and watch the pairing handshake unfold (the carve-out is in the
subscribe gate, not a leak). It exposes only log text, never outlet state or control.

## `debug` (test hooks, debug builds)

A headless instrumentation channel so the integration suite can **drive** the strip (inject a button
press, force a reboot) and **watch** it (LED + bond state) without a finger on the button or a power
switch. It's a focused twin of `logs`: the same **free-text UTF-8, notify-only** observe path — but
carrying a structured state line instead of log text — plus a **write** to drive the strip. A read
returns the current state line; a subscriber also gets it on subscribe (like `logs` flushes its
backlog), then one per change. Present only with `CONFIG_APP_DEBUG_HOOKS` (debug profile);
**compiled out of release entirely**, never advertised.

> **This is a backdoor, on purpose.** Open + unencrypted, and its writes can open the pairing window
> or factory-reset the strip. Safe only because it doesn't exist in a release image. Never ship it.
> Like `logs`, it's open in every mode it's built into so a test can drive an _unbonded_ strip through
> bonding.

### Notify — state line

A single space-separated `key=value` snapshot of the strip's observable state, pushed on subscribe and
again on every change (not per blink/fade frame) — each a full snapshot:

    led=BREATHE window=open bonds=1 conns=1

| key      | values                             |
| -------- | ---------------------------------- |
| `led`    | one of the LED patterns (below)    |
| `window` | `open` / `closed` — pairing window |
| `bonds`  | count of stored bonds (0..N)       |
| `conns`  | current connection count           |

`led` is one of `OFF` `SOLID` `BLINK_SLOW` `BLINK_FAST` `BREATHE` `DOUBLE_BLINK` — the resolved indicator
by priority (fault > OTA > pairing > connected > idle).

`led` is high-level on purpose — a raw duty stream would be a notify storm under `BREATHE`, and a test
asserts _meaning_. New keys can be appended without breaking parsers. So a test opens the window and
asserts `window=open led=BREATHE`; bonds and asserts `bonds=1`; reboots and asserts `bonds` held.

### Write — command line

A verb and its args, space-separated:

| command               | effect                                           |
| --------------------- | ------------------------------------------------ |
| `button <ms>`         | inject an `<ms>`-ms hold via the real gesture SM |
| `reboot`              | `esp_restart()` — imitate a power cycle          |
| `factory`             | wipe NVS (config + bonds) and reboot             |

```
button 1000    # hold 1 s  → opens the pairing window (if ≥ pairing threshold)
button 60000   # hold 60 s → factory reset (≥ factory threshold)
reboot         # power-cycle imitation
factory        # immediate factory reset (skips the 10 s button hold)
```

- **`button`** plays the hold out over **real time** through the actual gesture state machine, so the
  LED steps through its armed states as each threshold passes (watch them on this char's notify). The
  write returns at once; the hold runs asynchronously.
- **`reboot`** restarts half a second after the write is acknowledged (the link drops). Bonds and
  committed NVS survive — testing bond persistence across "power loss"; anything still inside the
  last-state debounce window is lost, as a real cut would.
- **`factory`** is the button-hold's end state without the wait: same `config_factory_reset()` + reboot
  as a ≥ factory-threshold hold, for tests that need a bonds=0 slate fast (`button 60000` still exercises
  the gesture path itself). The link drops on reboot.

Unknown verb, unparseable args, `button` outside 1–60000 ms, or a `reboot`/`factory` while
another is pending → `WRITE_REQ_REJECTED` (0xFC).

## Connection limits

`CONFIG_BT_NIMBLE_MAX_CONNECTIONS` (default 5) caps concurrent clients; hit it and advertising goes
quiet until a slot frees. Vanished links are reclaimed by the ~4 s supervision timeout. On an open
link, sustained connection-squatting from close range is a DoS the strip doesn't try to win (see
[`SECURITY.md`](SECURITY.md)).

## Outlet index → relay GPIO

Outlet _n_ (0..N-1) maps to a GPIO via `RELAY_GPIO[]` in `main/relay.c`, built from the pins in
`main/pins.h` ([`HARDWARE.md`](HARDWARE.md)); a `_Static_assert` checks the array lists ≥ N pins. Rewiring a board
revision? That table's the one place to fix it.

## Outlet count & scaling

Everything above describes the common strip — **≤8 outlets**, a one-byte status mask and 1–2-byte
commands. Beyond that, `port_count` is a `uint8`, so the protocol spans **1..255 outlets** and only the
mask-bearing widths grow with N:

| field                         | width             | notes                                    |
| ----------------------------- | ----------------- | ---------------------------------------- |
| `status` (read/notify/advert) | `ceil(N/8)` B LE  | 1 B ≤8, 2 B 9–16, … 32 B for 255         |
| `ALL_MASK` command            | `1 + ceil(N/8)` B | the only command that grows              |
| `PORT_*` / `ALL_ON`/`ALL_OFF` | 2 B / 1 B         | fixed; index is one byte (0..254)        |
| `power_on_policy`             | `1 + ceil(N/4)` B | 2 bits/outlet                            |

**Tiers** (by `CONFIG_APP_PORTS_COUNT`):

| outlets | status | advert carries status?                   |
| ------- | ------ | ---------------------------------------- |
| 1–8     | 1 B    | yes — **default: 6 of 8**                |
| 9–16    | 2 B    | yes (advert budget full)                 |
| 17–255  | 3–32 B | **no** — state comes over the connection |

The **advert** carries status only up to 16 outlets, where the mask still fits the 31-byte budget.
Above 16 it's auto-dropped and the client reads state over the connection — a client trusts advert
status only when the advert carries enough bytes for N. On the connection, `status` and `ALL_MASK` both
scale to N (a 32-byte mask at 255); nothing is capped at 16 there.

`0xFF` is safe everywhere: port indices top out at `0xFE`, `port_count = 0xFF` is a valid count, and the
advert's `0xFFFF` company ID is a fixed prefix (the client's `manufacturer_data` key) — an all-on status
of `FF FF` never collides with it.

**Config knobs:** `CONFIG_APP_PORTS_COUNT` sets N and every width above; `CONFIG_APP_ADV_STATUS_BYTE`
puts status in the advert (auto-disabled above 16 outlets).

**One firmware build per outlet count; the CLI and Home Assistant auto-adjust** — they read N from
`info` at connect and need no rebuild. The only remaining firmware limit is hardware: `RELAY_GPIO[]`
must list N relay pins (a `_Static_assert` enforces it), and driving more than the board's ~8 outlets needs a
relay expander — a **one-time firmware change**. The protocol and both clients are already universal.
