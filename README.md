# art-ac-strip

<img src="logo.png" alt="art-ac-strip" width="180px" align="left" style="padding: 1em">

**A power strip that does one thing and doesn't phone home about it.** No cloud, no account, no app
with 2.1 stars. Bluetooth out of the box, your home Wi-Fi once you trust it with the password, and a
relay that clicks when you tell it to.

It's open ESP-IDF firmware for a Seeed **XIAO ESP32-C3** that replaces the Tuya module in a cheap
smart strip. Anything that speaks BLE can drive it — a phone, Home Assistant, a spare ESP32 — over a
documented GATT API, or REST over your Wi-Fi. The CLI is just a reference client; the protocol is the
product.

> ⚠️ **Mains voltage.** The relay side switches live AC, which does not care how good a programmer you
> are. Work on the strip unplugged. Wiring and safety: [`docs/HARDWARE.md`](docs/HARDWARE.md).

## Why

A $30 smart strip wants your Wi-Fi password, an account, a vendor app, and a server on another
continent to decide whether your grow lights come on tonight. This project desolders that module,
wires in a XIAO, and leaves you a strip that takes orders only from devices in your home. Under an
hour of work; zero cloud dependencies afterward.

### Why Bluetooth first

It's built for a **smart farm**: grow lights, pumps, fans — loads where a missed switch means a dead
crop, not a dim living room. So the link has to show up every time, and the fewest moving parts wins:

- **Cloud Wi-Fi** (the stock firmware): AP, DHCP, router, internet, vendor server. Any one down at
  2 a.m. and the pump never ran.
- **Thread / Matter:** a nicer mesh, but the border router puts you back on the same router and Wi-Fi,
  plus a hub.
- **BLE:** two endpoints — the controller and the strip. Nothing in between to reboot.
- **Local Wi-Fi** (this firmware, optional): for the far end of the greenhouse. In AP mode the strip
  runs its own network, so it's still two endpoints; station mode joins yours, router included.
  Either way nothing leaves the building.

Every phone, laptop, and hub already speaks BLE, so there's no dongle or bridge to buy. The one honest
cost is range: BLE covers a room, not a farm. Scale with a cheap always-on central (a spare ESP32, a
Pi) per zone, or build the strip with Wi-Fi.

## Features

- **Per-outlet control** — read, switch, and subscribe to each outlet; every connected client hears
  about a change before the relay finishes clicking.
- **Power-on policy** — per outlet: ON, OFF, or "whatever it was before the power blinked", with an
  inheritable strip-wide default.
- **A name** — "Grow lights" instead of `art-ac-strip-a1b2c3`, shared by BLE, the LAN, and mDNS.
  Clients key on the fixed id, so renaming never orphans them.
- **Local Wi-Fi** — idle until you hand it a network, over BLE or from a phone; then a REST API with
  a live event stream, found over mDNS. It can also run its own network. BLE-only and Wi-Fi-only
  builds are one setting away. See [`docs/WIFI.md`](docs/WIFI.md).
- **Security per radio** — BLE is `bonded` (the default), `open+hmac-cmd`, or `open`; the LAN is
  `open` (the default, a trusted network) or `hmac`. See [below](#which-security-mode).
- **OTA updates** — over BLE or Wi-Fi, into a spare app slot; a bad image rolls back on its own.
- **One button** for pairing, Wi-Fi setup, and factory reset. It never switches outlets — that's the
  radio's job.
- **Home Assistant** (2025.8+) — a HACS integration. It finds the strip over Bluetooth, hands a
  Wi-Fi strip your network, and runs it over the LAN from then on. No CLI needed.
- **Python CLI** — scan, switch, name, set defaults, set up Wi-Fi, stream logs, push updates.

## What to buy

> Somewhere in a warehouse, a Tuya CB2S sits soldered to a power strip, unaware that you are coming
> for it with a desoldering iron.

Tested donors:

| Photo                                                                              | Strip                                                                                 | Outlets              | USB              | Stock module | Caveats                                                                                                                                                         |
| ---------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- | -------------------- | ---------------- | ------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| <img src="images/donor-yozisital.webp" alt="Yozisital 8-outlet strip" width="200"> | **Yozisital** 8-outlet station ([`B0DZWLRKGW`](https://www.amazon.com/dp/B0DZWLRKGW)) | 6 smart, 2 always-on | 2 USB-A, 2 USB-C | Tuya CB2S    | No pull-downs on the relay lines: 3 outlets can blip on at power-on, before the firmware takes the pins ([why, and the fix](docs/HARDWARE.md#boot-safe-relays)) |

Converted another one? Add a row: the photo goes in `images/`, pin and polarity changes in
[HARDWARE.md](docs/HARDWARE.md).

The brain is a **Seeed XIAO ESP32-C3**, wired to the CB2S's pads with short jumpers. Any strip with
**6 relays, one LED, and one button** on 3.3 V GPIO works with small tweaks: relay pins in
`firmware/main/pins.h`, polarity in Kconfig and `led.c`. A different outlet count is a firmware-only
change (`CONFIG_APP_PORTS_COUNT` plus that many pins in `RELAY_GPIO[]`); the CLI and Home Assistant
read the count from the strip. Up to 255 outlets work (the advert carries their state up to 16), though
past ~8 relays you'll want a GPIO expander. Details: [`docs/HARDWARE.md`](docs/HARDWARE.md),
[`docs/BLE.md`](docs/BLE.md#outlet-count--scaling).

## Quick start

1. **Transplant** — swap the stock module for the XIAO. The one step with mains and solder:
   [`docs/HARDWARE.md`](docs/HARDWARE.md).
2. **Flash** over USB, just this once. No toolchain needed: each
   [release](https://github.com/sormy/art-ac-strip/releases/latest) has prebuilt images and a
   15-minute checklist from wiring to Home Assistant. Or build it yourself:

   ```sh
   cd firmware && make bootstrap && make release flash
   ```

3. **Home Assistant** — in HACS, **⋮ → Custom repositories**, add
   `https://github.com/sormy/art-ac-strip-hass` as an _Integration_, download **art-ac-strip**, and
   restart. Under _Settings → Devices & services_ the strip is waiting: **Add**, hold its button until
   the LED breathes (about 2 s; 10 s is a factory reset), **Submit**. A Wi-Fi strip then asks for your
   network. More in [`hass/`](hass/README.md#install).
4. **Or the CLI** (needs [uv](https://docs.astral.sh/uv/)):

   ```sh
   uv tool install "git+https://github.com/sormy/art-ac-strip#subdirectory=cli"
   art-ac-strip ui                                   # hold the button first; your OS asks to pair
   art-ac-strip scan                                 # the strip's <address>
   art-ac-strip -a <address> wifi station home-wifi  # join your Wi-Fi over BLE
   ```

   On an `open+hmac-cmd` build, `art-ac-strip enroll` first. No Bluetooth? Hold the button and join the
   strip's [setup network](docs/WIFI.md#setting-it-up) from a phone: a page asks for your Wi-Fi. More
   in [`cli/`](cli/README.md).
5. **Update later** over the air: `art-ac-strip ota art-ac-strip-<name>.bin` from a release, or
   `make ota` from a checkout. The USB cable can stay in the drawer.

Writing your own client? [`docs/BLE.md`](docs/BLE.md) and [`docs/WIFI.md`](docs/WIFI.md) are the
contract; the latter starts with [curl examples](docs/WIFI.md#trying-it-with-curl).

## Which security mode?

Each radio has its own mode. Pick by how you'll use the strip.

**Bluetooth**

- **`bonded` (default)** — an encrypted link, the only mode that hides traffic. Pairs with a phone, a
  Mac, or Home Assistant. A bond belongs to the controller that made it, so if the strip moves between
  adapters or ESPHome proxies, bond each one.
- **`open+hmac-cmd`** — a plain link, but every command is signed with HMAC and a replay counter. No
  bond, so it roams across any adapter or proxy. It stops strangers from switching your outlets, not
  from watching them.
- **`open`** — no keys at all. For the bench, or a room you fully trust.

**Wi-Fi**

The strip joins your network (_station_) or runs its own (_AP_, no router). Either way, the same
three levels:

- **A network with a password** (WPA2/WPA3) — the Wi-Fi `bonded`: encrypted, and only those holding
  the password get on. Behind it, the default LAN mode (`open`) trusts everyone on the network.
- **`hmac` LAN mode** — the Wi-Fi `open+hmac-cmd`: every write is signed with the same secret as BLE,
  so only enrolled clients switch outlets, even on an open network. Anyone on that network can still
  watch them.
- **An open network with the `open` LAN mode** — the Wi-Fi `open`: anyone in range can switch the
  outlets.

Setup and OTA over BLE are only as safe as the BLE mode, so an `hmac` LAN wants a BLE mode other
than `open`.

The threat model is in [`docs/SECURITY.md`](docs/SECURITY.md).

## Button and LED

One button, one green LED, no app.

| Gesture     | Hold   | Action                                                                             |
| ----------- | ------ | ---------------------------------------------------------------------------------- |
| Short press | < 2 s  | close the pairing window if it's open; otherwise nothing                           |
| Medium hold | 2–10 s | open the pairing window and the setup network for 5 min (BLE-only builds: 30 s)    |
| Long hold   | ≥ 10 s | factory reset: wipe settings and keys, then reboot                                 |

The LED previews what letting go will do: it starts breathing at 2 s (pairing) and drops to a slow
blink at 10 s (factory reset). The action fires on release, so you always get a warning before the
strip forgets everything.

| LED          | Meaning                                                                         |
| ------------ | ------------------------------------------------------------------------------- |
| Off          | idle                                                                            |
| Solid        | connected: a BLE client, a Wi-Fi lease, or a device on the strip's own network |
| Breathe      | pairing window open (or the button held past 2 s)                               |
| Double-blink | firmware update in progress                                                     |
| Fast blink   | fault, until a BLE client reconnects                                            |
| Slow blink   | factory reset armed (button held past 10 s)                                     |

That's the only light the firmware drives; the outlet and surge LEDs are pure hardware.

## Repository

- [`firmware/`](firmware/) — the ESP-IDF firmware: build, flash, variants.
- [`cli/`](cli/) — the Python CLI over BLE or Wi-Fi, including the OTA updater.
- [`hass/`](hass/) — the Home Assistant integration (HACS).
- [`e2e/`](e2e/) — the on-hardware suite: real strip, real Home Assistant.
- [`docs/BLE.md`](docs/BLE.md) — the BLE protocol: services, payloads, OTA.
- [`docs/WIFI.md`](docs/WIFI.md) — the Wi-Fi side: modes, setup, discovery, the REST API.
- [`docs/SECURITY.md`](docs/SECURITY.md) — the security modes and an honest threat model.
- [`docs/HARDWARE.md`](docs/HARDWARE.md) — teardown, rework, GPIO map, and mains safety.
- [`docs/TESTING.md`](docs/TESTING.md) — unit and on-hardware tests, one command per layer.

## License

MIT. Do what you like; the smoke is on you.
