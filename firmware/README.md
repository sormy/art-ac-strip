# art-ac-strip - Firmware

ESP-IDF v6.0 firmware for a 6-outlet smart AC strip on a **Seeed XIAO ESP32-C3**, replacing the
stock Tuya CB2S Wi-Fi module. Local control over BLE, or local Wi-Fi in Wi-Fi builds
([`LAN.md`](../docs/LAN.md)); no cloud. Protocol: [`BLE.md`](../docs/BLE.md).
Hardware/rework: [`HARDWARE.md`](../docs/HARDWARE.md).

## What it does

- Switches **6 AC outlets** via relays (the 2 non-smart outlets + 4 USB ports are always-on, out of
  scope).
- **BLE GATT** control: read status, switch per-port / mask / all, subscribe to changes. Validated,
  never clamped.
- **Per-port power-on policy** — OFF / ON / LAST-STATE / DEFAULT. Relays boot OFF, then apply the
  resolved state; LAST-STATE restores from NVS (debounced). DEFAULT inherits a runtime system
  policy.
- **Advertised status byte** — scanners see outlet state without connecting
  (`CONFIG_APP_ADV_STATUS_BYTE`).
- **Three security modes** — `bonded` (default: encrypted link, the strongest), `open+hmac-cmd`
  (plaintext but control writes signed with HMAC + a replay counter, no bond — roams freely), or
  `open`. Secrets/bonds are admitted only in a button-opened enrollment window. Up to
  `CONFIG_BT_NIMBLE_MAX_CONNECTIONS` clients (default 5).
- **BLE OTA** — dual app-slot, pushed from the CLI over Bluetooth; auto-rollback on a bad image.
  Unsigned (single-user).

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
make ota                # build + push over BLE, same profile rules as flash (ADDRESS=, KEY= optional)
make help               # all targets
```

First flash must be wired (USB/JTAG); after that `make ota` updates over BLE with the case closed.
If a release build won't flash (light sleep confuses esptool sync), hold **BOOT** + tap **RESET**,
then `make release flash`.

## Security mode at build time

The default is `bonded` (see [`../docs/SECURITY.md`](../docs/SECURITY.md)). Opt into a
different mode with `EXTRA_SDKCFG=` — no need to edit the committed defaults. Use a **separate
`BUILD_DIR` per mode** (idf caches `sdkconfig` per build dir, so reusing one won't switch the choice):

```sh
make release flash                                                            # bonded (default)
make release flash EXTRA_SDKCFG=sdkconfig.openhmac-cmd BUILD_DIR=.build/openhmac-cmd  # open+hmac-cmd (signed, roams)
make release flash EXTRA_SDKCFG=sdkconfig.open     BUILD_DIR=.build/open      # open, no auth
```

`make menuconfig` is the interactive alternative (it edits the build dir's `sdkconfig`, not the
defaults). To push a non-default mode over BLE, give `ota` the same `EXTRA_SDKCFG=` and a `BUILD_DIR=` of its
own — IDF caches `sdkconfig` per build dir, so reusing one keeps the old mode. `bonded` pushes over the already-bonded link
(pair once first); `open+hmac-cmd` signs each write with the enrolled key, taken from `KEY=<64 hex>` or a
gitignored `.ota-key` file (`echo <hex> > firmware/.ota-key` once, then plain `make ota`). Hold the
button while it pushes and the key is enrolled first, so a fresh or factory-reset strip comes up over
the air:

```sh
make ota                                            # bonded image (or open+hmac-cmd via firmware/.ota-key)
make ota EXTRA_SDKCFG=sdkconfig.openhmac-cmd KEY=<hex>  # open+hmac-cmd, key inline instead of the file
```

The pusher is `tools/ota.py` — a self-contained `uv run --script` (its own `bleak`, no CLI, no
`pip install`); run it directly for a bench push: `uv run --script tools/ota.py <image.bin>`.

## Transport at build time

Bluetooth only is the default. Wi-Fi builds add the LAN API ([`LAN.md`](../docs/LAN.md), in
progress) — Wi-Fi only, or both radios:

```sh
make release flash EXTRA_SDKCFG=sdkconfig.wifi     BUILD_DIR=.build/wifi      # Wi-Fi only
make release flash EXTRA_SDKCFG=sdkconfig.ble_wifi BUILD_DIR=.build/ble_wifi  # BLE + Wi-Fi
```

`EXTRA_SDKCFG` takes several files, `;`-separated, to combine a transport with a security mode:
`EXTRA_SDKCFG="sdkconfig.ble_wifi;sdkconfig.open"`, or `"sdkconfig.wifi;sdkconfig.lan-hmac"` for
signed LAN writes. Debug builds of a Wi-Fi strip with nothing saved raise the setup network at boot
with no button press (`CONFIG_APP_WIFI_AUTO_SETUP`, for e2e) — never ship one. BLE + Wi-Fi builds
also take Wi-Fi over BLE (`CONFIG_APP_BLE_WIFI_SETUP`, on by default).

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
