# art-ac-strip - Firmware

ESP-IDF v6.0 firmware for a 6-outlet smart AC strip on a **Seeed XIAO ESP32-C3**, replacing the
stock Tuya CB2S Wi-Fi module. Local control over BLE, or local Wi-Fi in Wi-Fi builds
([`WIFI.md`](../docs/WIFI.md)); no cloud. Protocol: [`BLE.md`](../docs/BLE.md).
Hardware/rework: [`HARDWARE.md`](../docs/HARDWARE.md).

## What it does

- Switches **6 AC outlets** via relays (the 2 non-smart outlets + 4 USB ports are always-on, out of
  scope).
- **Control** over BLE GATT, and over the REST API on Wi-Fi builds: read status, switch per-port /
  mask / all, subscribe to changes. Validated, never clamped.
- **Per-port power-on policy** — OFF / ON / LAST-STATE / DEFAULT. Relays boot OFF, then apply the
  resolved state; LAST-STATE restores from NVS (debounced). DEFAULT inherits a runtime system
  policy.
- **Advertised status byte** — scanners see outlet state without connecting
  (`CONFIG_APP_ADV_STATUS_BYTE`).
- **Three security modes** — `bonded` (default: encrypted link, the strongest), `open+hmac-cmd`
  (plaintext but control writes signed with HMAC + a replay counter, no bond — roams freely), or
  `open`. Secrets/bonds are admitted only in a button-opened enrollment window. Up to
  `CONFIG_BT_NIMBLE_MAX_CONNECTIONS` clients (default 5).
- **OTA** over BLE or Wi-Fi — dual app-slot; auto-rollback on a bad image. Unsigned images (single-user);
  an `hmac` strip takes only signed uploads.

## Controls and indicators

The button gestures and LED patterns are in the [primary README](../README.md#controls-and-indicators).
Firmware-specific notes:

- Hold thresholds (2 s / 10 s), the pairing window, and the LED enable are Kconfig knobs.
- The button window ends on the first of: a new bond, an enroll, a Wi-Fi change (station lease or
  saved AP), a short press (`CONFIG_APP_CANCEL_PAIRING_ON_PRESS`), or the timeout
  (`CONFIG_APP_PAIRING_WINDOW_SEC`; `CONFIG_APP_SETUP_WINDOW_SEC` on Wi-Fi builds).
- A hard crash halts the LED task — the strip just reboots rather than lying with a stale pattern.

## Power

- **Release**: light sleep + DFS + BT modem sleep, external 32 kHz crystal as LPCLK, 2M PHY. Console
  off.
- **Debug**: PM off (USB-Serial-JTAG stays up), verbose logs, test hooks.

## Setup

Install host tools yourself (bootstrap touches nothing global), then bootstrap the toolchain:

```sh
brew install cmake ninja git python@3.10           # macOS
sudo apt install cmake ninja-build git python3.10  # Debian/Ubuntu

cd firmware && make bootstrap
```

Installs pinned ESP-IDF + RISC-V toolchain + a gcovr venv into `.toolchain/` (gitignored,
idempotent; pinned versions at the top of `scripts/bootstrap.sh`).

## Commands

```sh
make build              # debug build  (release = profile modifier: `make release build`)
make flash              # flash, builds if stale  (make flash monitor = + serial monitor)
make openocd            # OpenOCD for JTAG (or use the .vscode debug config)
make test               # host unit tests
make coverage           # tests + ≥95% line / 85% branch + HTML report
make ota                # build + push over the air, same profile rules as flash (ADDRESS= or HOST=, KEY=)
make help               # all targets
```

First flash must be wired (USB/JTAG); after that `make ota` updates over the air with the case
closed. If a release build won't flash (light sleep confuses esptool sync), hold **BOOT** + tap
**RESET**, then `make release flash`.

Which link does what (Wi-Fi rows need a Wi-Fi build; `logs` a debug build):

| Operation         | USB            | BLE                         | Wi-Fi                                |
| ----------------- | -------------- | --------------------------- | ------------------------------------ |
| flash             | `make flash`   | `make ota [ADDRESS=…]`      | `make ota HOST=<host>`               |
| logs              | `make monitor` | `art-ac-strip logs`         | `art-ac-strip -H <host> logs`        |
| control, settings | —              | `art-ac-strip …`            | `art-ac-strip -H <host> …`           |

## Build variants

One make setting per axis; leave one out for its default. The Makefile layers the matching
`sdkconfig.<axis>-<value>` fragment and gives every non-default variant its own build dir (IDF caches
`sdkconfig` per dir), so switching variants never reuses a stale config.

| Setting     | Values (default first)                         | What it picks                                   |
| ----------- | ---------------------------------------------- | ----------------------------------------------- |
| `TRANSPORT` | `ble` · `wifi` · `ble-wifi`                    | the radios; Wi-Fi adds the API in [`WIFI.md`](../docs/WIFI.md) |
| `BLE_AUTH`  | `bonded` · `open` · `hmac`                     | who may control over BLE ([`SECURITY.md`](../docs/SECURITY.md)) |
| `WIFI_AUTH` | `open` · `hmac`                                | who may write over Wi-Fi                        |
| `BOARD`     | `strip` · `bare`                               | `bare`: a dev board with no strip (the button pin floats) |

```sh
make release flash                                                   # BLE, bonded → .build/release
make release flash BLE_AUTH=hmac                                     # BLE, signed control (open+hmac-cmd)
make release flash TRANSPORT=wifi WIFI_AUTH=hmac                     # Wi-Fi only, signed writes
make release flash TRANSPORT=ble-wifi BLE_AUTH=hmac WIFI_AUTH=hmac   # both radios, signed on both
```

An auth setting for a radio the build lacks is an error, not a no-op. One enrolled secret signs on
both radios: `hmac` on BLE and on Wi-Fi share the key table and the replay counter. `make menuconfig`
is the interactive alternative (it edits the build dir's `sdkconfig`, not the defaults).

To push a variant over the air, give `ota` the same settings, plus `HOST=` for Wi-Fi. Over BLE,
`bonded` pushes over the already-bonded link (pair once first). On an `hmac` radio the push is signed
with the enrolled key, taken from `KEY=<64 hex>` or a gitignored `.ota-key` file (`echo <hex> >
firmware/.ota-key` once, then plain `make ota`). Hold the button while it pushes and the key is
enrolled first, so a fresh or factory-reset strip comes up over the air:

```sh
make ota                                              # BLE, bonded (or hmac via firmware/.ota-key)
make ota BLE_AUTH=hmac KEY=<hex>                      # BLE, hmac, key inline instead of the file
make ota TRANSPORT=ble-wifi HOST=art-ac-strip-a1b2c3.local   # Wi-Fi
```

The pusher is `tools/ota.py` — a self-contained `uv run --script` (its own `bleak` for BLE, the
standard library for Wi-Fi; no CLI, no `pip install`); run it directly for a bench push:
`uv run --script tools/ota.py <image.bin> [-a <address> | -H <host>]`.

Debug builds of a Wi-Fi strip with nothing saved raise the setup network at boot with no button press
(`CONFIG_APP_WIFI_AUTO_SETUP`, for e2e) — never ship one. `ble-wifi` builds also take Wi-Fi over BLE
(`CONFIG_APP_BLE_WIFI_SETUP`, on by default).

## Layout

```
firmware/
├── Makefile / CMakeLists.txt / partitions.csv / sdkconfig.defaults[.debug|.release]
├── main/                 application + drivers (pin map in pins.h)
├── tests/                host unit tests
├── scripts/bootstrap.sh  toolchain installer
└── .toolchain/           gitignored; populated by bootstrap
```

Modules: `relay` ← `ports`/`ports_sm` ← `api` ← `ble`/`ble_proto` and `rest`/`rest_*`; `auth`
(secrets, counter); `pairing` (the button window); `wifi`/`wifi_sm`; `config` (NVS);
`button`/`button_sm`, `led`; `ota`/`ota_sm`; `debug`/`debug_log` (debug builds); `device_id`, `pm`.
Each `*_sm` is a pure, host-tested core under a thin IO wrapper.

## References

- [`BLE.md`](../docs/BLE.md) — GATT services, payloads, validation, security
- [`HARDWARE.md`](../docs/HARDWARE.md) — teardown, rework, GPIO map, mains safety
- [ESP-IDF v6.0.1](https://docs.espressif.com/projects/esp-idf/en/v6.0.1/esp32c3/)
