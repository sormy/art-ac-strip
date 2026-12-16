# art-ac-strip — firmware

ESP-IDF v6.1 firmware for a 6-outlet smart AC strip on a **Seeed XIAO ESP32-C3**, in place of the
stock Tuya CB2S module. Local control over BLE, and over Wi-Fi in Wi-Fi builds; no cloud. The wire
specs are [`BLE.md`](../docs/BLE.md) and [`WIFI.md`](../docs/WIFI.md); the rework is in
[`HARDWARE.md`](../docs/HARDWARE.md).

## What it does

- Switches **6 AC outlets** through relays. The strip's 2 always-on outlets and 4 USB ports aren't
  wired to anything we control.
- **Control** over BLE GATT, and over the REST API on Wi-Fi builds: read state, switch one outlet, a
  mask, or all of them, and subscribe to changes. Bad input is rejected, never clamped.
- **Power-on policy** per outlet: `OFF`, `ON`, `LAST_STATE`, or `INHERIT` (follow the strip-wide
  policy). Relays boot off, then apply the resolved state; the last state is saved to NVS, debounced.
- **Advertised status** — scanners see the outlets without connecting (`CONFIG_APP_ADV_STATUS_BYTE`).
- **Security modes** — `bonded` (default), `open+hmac-cmd`, or `open` on BLE; `open` or `hmac` on
  Wi-Fi. Bonds and secrets are admitted only while the button window is open. Up to
  `CONFIG_BT_NIMBLE_MAX_CONNECTIONS` BLE clients at once (default 5).
- **OTA** over BLE or Wi-Fi into a spare app slot, with automatic rollback on a bad image. Images are
  unsigned; an `hmac` strip accepts only signed uploads.

## Setup

Install the host tools yourself (bootstrap touches nothing global), then bootstrap:

```sh
brew install cmake ninja git python@3.14           # macOS
sudo apt install cmake ninja-build git python3.14  # Debian/Ubuntu

cd firmware && make bootstrap
```

That installs the pinned ESP-IDF, the RISC-V toolchain, and a gcovr venv into `.toolchain/`
(gitignored, safe to rerun; the pins are at the top of `scripts/bootstrap.sh`). Bumping a pin and
rerunning upgrades in place.

## Commands

```sh
make build        # debug build (`make release build` for release)
make flash        # flash, building if stale (`make flash monitor` adds the serial console)
make ota          # build and push over the air (ADDRESS= or HOST=, KEY=)
make test         # host unit tests
make coverage     # tests + the ≥95% line / 85% branch gate + an HTML report
make openocd      # OpenOCD for JTAG (or the .vscode debug config)
make help         # everything else
```

The first flash needs a cable; after that, `make ota` works with the case closed. If a release build
won't flash (light sleep confuses esptool), hold **BOOT**, tap **RESET**, and try again.

| Operation         | USB            | BLE                    | Wi-Fi                         |
| ----------------- | -------------- | ---------------------- | ----------------------------- |
| flash             | `make flash`   | `make ota [ADDRESS=…]` | `make ota HOST=<host>`        |
| logs (debug)      | `make monitor` | `art-ac-strip logs`    | `art-ac-strip -H <host> logs` |
| control, settings | —              | `art-ac-strip …`       | `art-ac-strip -H <host> …`    |

## Build variants

One make setting per axis; leave one out for its default.

| Setting     | Values (default first)      | Picks                                                                 |
| ----------- | --------------------------- | --------------------------------------------------------------------- |
| `TRANSPORT` | `ble-wifi` · `ble` · `wifi` | the radios; Wi-Fi adds the API in [`WIFI.md`](../docs/WIFI.md)        |
| `BLE_AUTH`  | `bonded` · `open` · `hmac`  | who may control over BLE ([`SECURITY.md`](../docs/SECURITY.md))       |
| `WIFI_AUTH` | `open` · `hmac`             | who may write over Wi-Fi                                              |
| `BOARD`     | `strip` · `bare`            | `bare`: a dev board with no strip attached (the button pin floats)    |

```sh
make release flash                                    # BLE bonded + open Wi-Fi
make release flash TRANSPORT=ble                      # BLE only, bonded
make release flash BLE_AUTH=hmac WIFI_AUTH=hmac       # both radios, signed on both
make release flash TRANSPORT=wifi WIFI_AUTH=hmac      # Wi-Fi only, signed writes
```

Each setting layers its `sdkconfig.<axis>-<value>` fragment, and each variant builds in its own
directory, rebuilt from scratch when a fragment or the ESP-IDF version changes. An auth setting for a
radio the build lacks is an error. With `hmac` on both radios, one enrolled secret signs both: they
share the key table and replay counter. `make menuconfig` edits the build directory's `sdkconfig`, not
the defaults.

`ble-wifi` builds take Wi-Fi settings over BLE too (`CONFIG_APP_BLE_WIFI_SETUP`, on by default). Debug
Wi-Fi builds with nothing saved raise the setup network at boot without a button press
(`CONFIG_APP_WIFI_AUTO_SETUP`, for the e2e suite) — never ship one.

## Updating over the air

Give `ota` the same settings as the build, plus `HOST=` for Wi-Fi. It refuses an image that would
change the strip's radios or modes — as the advert shows them over BLE, or the LAN mode over Wi-Fi —
until you pass `CHANGE=1`:

```sh
make ota                                          # over BLE (bonded: pair once first)
make ota HOST=art-ac-strip-a1b2c3.local           # over Wi-Fi
make ota TRANSPORT=ble BLE_AUTH=hmac KEY=<hex>    # a BLE-only hmac strip
make ota CHANGE=1                                 # turn a BLE-only strip into BLE + Wi-Fi
```

On an `hmac` radio the upload is signed with the enrolled key, from `KEY=<64 hex>` or a gitignored
`firmware/.ota-key` file (`echo <hex> > firmware/.ota-key` once, then plain `make ota`). Hold the
button while it pushes and the key is enrolled first, so even a fresh or factory-reset strip updates
over the air.

The pusher, `tools/ota.py`, is a self-contained `uv run --script` (bleak for BLE, the standard library
for Wi-Fi). Run it directly for a bench push:
`uv run --script tools/ota.py <image.bin> [-a <address> | -H <host>]`.

Any released firmware must be able to update to the current one this way — see the upgrade rule in
[`AGENTS.md`](../AGENTS.md).

## Releases

Every Monday, if `main` has moved, `.github/workflows/release.yml` builds every variant (`make
variants` lists them) in both profiles and publishes them under a date tag (`v2026.12.15`), which
becomes the firmware's version. Each ships twice: `make factory`'s single image to flash at `0x0`, and
the plain app image for OTA. Debug builds carry a `-debug` suffix and a warning: they contain the
`debug` backdoor. The notes are `.github/release-notes.md`, a one-page checklist from parts to Home
Assistant; keep it in step with the README and `hass/README.md`. Run it by hand from the Actions tab; untick _publish_ for a dry run.

## Button and LED

The gestures and LED patterns are in the [main README](../README.md#button-and-led). Firmware notes:

- The hold thresholds (2 s / 10 s), window lengths, and the LED are Kconfig settings.
- The window closes on the first of: a new bond, an enroll, a Wi-Fi change (a station lease or a
  saved AP), a short press (`CONFIG_APP_CANCEL_PAIRING_ON_PRESS`), or the timeout
  (`CONFIG_APP_PAIRING_WINDOW_SEC`; `CONFIG_APP_SETUP_WINDOW_SEC` on Wi-Fi builds).
- A hard crash stops the LED task too: the strip reboots rather than show a stale pattern.

## Power

- **Release:** light sleep, dynamic frequency scaling, BT modem sleep, the external 32 kHz crystal as
  the low-power clock, 2M PHY. No console.
- **Debug:** no power management (so USB stays up), verbose logs, test hooks, a free-heap log every
  second, and a core dump if an allocation fails.

## Layout

```
firmware/
├── Makefile, CMakeLists.txt, partitions.csv, sdkconfig.*   build and config
├── main/                 application and drivers (pin map in pins.h)
├── tests/                host unit tests
├── tools/ota.py          the OTA pusher
├── scripts/bootstrap.sh  toolchain installer
└── .toolchain/           gitignored; filled by bootstrap
```

Modules: `relay` ← `ports`/`ports_sm` ← `api` ← `ble`/`ble_proto` and `rest`/`rest_*`; `auth`
(secrets, counter); `pairing` (the button window); `wifi`/`wifi_sm`; `config` (NVS);
`button`/`button_sm`, `led`; `ota`/`ota_sm`; `debug`/`debug_log` (debug builds); `device_id`, `pm`.
Each `*_sm` is a pure, host-tested core behind a thin IO wrapper.

## References

- [`BLE.md`](../docs/BLE.md), [`WIFI.md`](../docs/WIFI.md) — the wire specs
- [`HARDWARE.md`](../docs/HARDWARE.md) — teardown, rework, GPIO map, mains safety
- [ESP-IDF v6.1.1](https://docs.espressif.com/projects/esp-idf/en/v6.1.1/esp32c3/)
