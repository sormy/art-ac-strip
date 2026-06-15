# art-ac-strip

**A reliable, local power strip: no Wi-Fi, no cloud, no Thread — just BLE.** The best part is no part:
fewer moving parts, so an outlet switches the instant you ask.

ESP-IDF firmware that turns a Seeed **XIAO ESP32-C3** into a relay controller over an **open,
documented GATT API** that any BLE central can drive (phone, home-automation hub, another ESP32);
the included Python CLI is just a reference client.

Use it on your own hardware, or as a drop-in **brain for an existing smart AC power strip** — cheap
(~$30) 6 smart outlet Chinese strips are a great base: desolder the stock Tuya cloud module, wire in
the XIAO, and you have full local control in under an hour.

**Donor strip, 3 steps**: desolder the stock module → flash the XIAO over USB → wire it to the same
pads. Done. (Map the pads first — [`docs/HARDWARE.md`](docs/HARDWARE.md).)

> 💡 **VS Code**: build / flash / JTAG-debug / test tasks ship in `.vscode/` (open the repo root).

> ⚠️ **Mains voltage.** The relay side switches live AC — keep the strip unplugged during the
> rework. Wiring + safety notes in [`docs/HARDWARE.md`](docs/HARDWARE.md).

## Features

- **Deliberately minimal** — no Wi-Fi, cloud, Matter, Thread or border router; just BLE and the
  on-device button. Reuses the strip's hardware — swap the module, keep the rest.
- **Per-outlet control** — read, write and notify each of the 6 outlets; changes push live (including
  the physical button).
- **Power-on policy** — per outlet: ON, OFF, or LAST state, with an inheritable global default.
- **Open BLE protocol** — fully documented GATT; any BLE central can drive it.
- **Python CLI** — reference client: scan, switch, set defaults, OTA update.
- **Home Assistant** — HACS custom component with BLE auto-discovery and live push.

## Hardware

- **MCU:** Seeed XIAO ESP32-C3 (drop-in for CB2S module if used).
- Designed for a strip whose **6 relays + 1 status LED + 1 button** are driven directly from 3.3 V
  GPIO (no I/O expander or shift register).

## Compatibility

Tested:

- ✅ **Yozisital** 8-outlet station — 6 smart + 2 non-smart outlets, 2 USB-C, 2 USB-A (Amazon
  `B0DZWLRKGW`). Replaces its Tuya **CB2S** module.

Any **6-relay strip with one LED and one button** should work with only wiring/config tweaks — relay
GPIOs in `firmware/main/pins.h`, relay/LED polarity in Kconfig/`led.c`. A different outlet count
needs the firmware's `PORTS_COUNT` **and** matching `RELAY_GPIO[]` entries, plus the CLI's
`PORTS_COUNT` (`cli/…/protocol.py`) — max 8 (status is a 1-byte mask). See
[`docs/HARDWARE.md`](docs/HARDWARE.md).

## Contents

- [`firmware/`](firmware/) — ESP-IDF firmware; build/flash/usage inside.
- [`cli/`](cli/) — Python CLI; reference/debug BLE client, not required at runtime, contains OTA
  update CLI.
- [`hass/`](hass/) — Home Assistant integration (HACS custom component), BLE auto-discovery + live
  push.
- [`docs/BLE.md`](docs/BLE.md) — BLE protocol: GATT services, payload formats, validation, security,
  OTA.
- [`docs/HARDWARE.md`](docs/HARDWARE.md) — hardware: teardown, CB2S rework, GPIO map, relay drive,
  mains safety.

## License

MIT.
