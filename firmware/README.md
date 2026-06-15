# art-ac-strip firmware

ESP-IDF v6.0 firmware for a 6-outlet smart AC strip on a **Seeed XIAO ESP32-C3**, replacing the
stock Tuya CB2S Wi-Fi module. Local BLE control, no Wi-Fi/cloud. Protocol:
[`BLE.md`](../docs/BLE.md). Hardware/rework: [`HARDWARE.md`](../docs/HARDWARE.md).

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
- **Just-Works bonding** — control needs a bonded link; new bonds only in a button-opened pairing
  window. Up to `CONFIG_BT_NIMBLE_MAX_CONNECTIONS` clients (default 5).
- **BLE OTA** — dual app-slot, pushed from the CLI over Bluetooth; auto-rollback on a bad image.
  Unsigned (single-user).

## Controls and indicators

One button, three gestures (hold thresholds are Kconfig knobs):

| Gesture     | Hold   | Action                                      |
| ----------- | ------ | ------------------------------------------- |
| Short press | < 2 s  | cancel pairing if open; else nothing        |
| Medium hold | 2–10 s | pairing mode (60 s, or until one bonds)     |
| Long hold   | ≥ 10 s | factory reset — wipe config + bonds, reboot |

The LED is a **release cue**: at 2 s it starts breathing (release → pair); hold to 10 s and it
switches to a slow blink (release → factory reset). The action fires on release, matching the
pattern shown.

Status LED (green, D9):

| Pattern      | State                               |
| ------------ | ----------------------------------- |
| Off          | idle / advertising                  |
| Solid        | client connected                    |
| Breathe      | pairing (armed at 2 s, window open) |
| Double-blink | OTA flash in progress               |
| Fast blink   | fault — latched until reconnect     |
| Slow blink   | factory-reset armed (at 10 s)       |

Disable the LED with `CONFIG_APP_LED_ENABLE=n`. A hard crash halts the LED task (the strip just
reboots). The 6 outlet LEDs are wired straight to the relays (no GPIO); the power/surge LEDs are
hardware-only.

Pairing ends on the first of: a new bond (`CONFIG_APP_BLE_CLOSE_PAIRING_ON_BOND`), a short press
(`CONFIG_APP_BLE_CANCEL_PAIRING_ON_PRESS`), or the `CONFIG_APP_BLE_PAIRING_WINDOW_SEC` timeout.

## Power

- **Release**: light sleep + DFS + BT modem sleep, external 32 kHz crystal as LPCLK, 2M PHY. Console
  off.
- **Debug**: PM off (USB-Serial-JTAG stays up), verbose logs, 5 s boot delay.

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
make ota                # build release + push over BLE (ADDRESS=AA:BB:.. optional)
make help               # all targets
```

First flash must be wired (USB/JTAG); after that `make ota` updates over BLE with the case closed.
If a release build won't flash (light sleep confuses esptool sync), hold **BOOT** + tap **RESET**,
then `make release flash`.

## Layout

```
firmware/
├── Makefile / CMakeLists.txt / partitions.csv / sdkconfig.defaults[.debug|.release]
├── main/                 application + drivers (pin map in pins.h)
├── tests/                host unit tests
├── scripts/bootstrap.sh  toolchain installer
└── .toolchain/           gitignored; populated by bootstrap
```

Modules: `relay` ← `ports`/`ports_sm` ← `ble`/`ble_proto`; `config` (NVS); `button`/`button_sm`,
`led`; `device_id`, `pm`. Each `*_sm` is a pure, host-tested core under a thin IO wrapper.

## References

- [`BLE.md`](../docs/BLE.md) — GATT services, payloads, validation, security
- [`HARDWARE.md`](../docs/HARDWARE.md) — teardown, rework, GPIO map, mains safety
- [ESP-IDF v6.0](https://docs.espressif.com/projects/esp-idf/en/v6.0/esp32c3/)
