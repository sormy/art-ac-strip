# art-ac-strip

<img src="logo.png" alt="art-ac-strip" width="256px" align="left" style="padding: 1em">

**A power strip that does exactly one thing and refuses to phone home about it.** No cloud, no
Thread, no Matter, no monthly "smart home" newsletter — just Bluetooth (or local Wi-Fi, when you need
the range) and a relay that clicks when you tell it to. The best part is no part: nothing to
subscribe to, nothing to go down at 2 a.m., no server in another country deciding whether your grow
lights come on tonight.

Under the hood it's ESP-IDF firmware that turns a Seeed **XIAO ESP32-C3** into a relay controller
behind an **open, documented GATT API** any BLE central can drive — your phone, your home-automation
hub, another ESP32 you had lying around feeling unloved. The included Python CLI is just a reference
client; the protocol is the product.

> ⚠️ **Mains voltage.** The relay side switches live AC, which does not care how good a programmer
> you are. Keep the strip unplugged during the rework. Full wiring + safety notes in
> [`docs/HARDWARE.md`](docs/HARDWARE.md).

## Why this exists

Somewhere out there is a $30 Chinese smart strip whose stock firmware wants your Wi-Fi password, an
account, an app with 200 reviews averaging 2.1 stars, and a sporting chance to join a botnet. This
project performs a lobotomy: desolder the Tuya cloud module, wire in a XIAO, and walk away with a
strip that takes orders only from devices in your own home — over a protocol you can actually read.

Total time: under an hour. Total cloud dependencies afterward: zero. Total feelings hurt: one Tuya
module's.

**Donor strip, 3 steps:** desolder the stock module → flash the XIAO over USB → wire it to the same
pads. Done. (Meter the pads first, unless you enjoy surprises —
[`docs/HARDWARE.md`](docs/HARDWARE.md).)

## Why Bluetooth first

This strip isn't built for a bedside lamp — it's built to run a **smart farm**: grow lights on a
photoperiod, irrigation and nutrient pumps on a schedule, exhaust fans that have to kick in before
the tent cooks. Loads where "switched when told, **every time**" is the entire job, and a missed
switch is a dead crop by morning — not a mildly dark living room. That raises the bar on the one
thing that actually matters: the link has to **show up every single time**.

A wire never fails to switch because a router rebooted. BLE is the closest a wireless link gets to
that wire: your phone, your Mac, or your Home Assistant hub talks **straight to the strip**, with
nothing in between that can be the thing that's down. Count the moving parts between "the timer
fired" and "the pump ran":

- **Cloud Wi-Fi (the stock firmware):** join the AP, hold a DHCP lease, cross the router, out to a
  vendor server on another continent and back. Any one down at 2 a.m. and the lights never came on.
  Four or five single points of failure between a schedule and a relay.
- **Thread / Matter:** nicer mesh, but the **border router** bridges Thread onto your IP LAN — so
  you're right back on the same router and Wi-Fi you thought you'd left behind, now with a hub and a
  fabric controller stacked on top. Every always-on box in that chain is one more thing to reboot,
  re-provision, or watch drop off the network — and take your pumps down with it.
- **BLE:** two endpoints — the controller and the strip in the wall. No LAN, no network to join,
  nothing to provision, no third box to keep alive. The only parts that can fail are the two you
  already have.
- **Local Wi-Fi (this firmware, optional):** for when the strip lives past Bluetooth range — the far
  end of the greenhouse, the barn. In **AP mode** the strip runs its own network and the controller
  joins it directly: still two endpoints, no router, just Wi-Fi range. **Station mode** joins your
  network instead — convenient, but the router is back in the chain. Either way, nothing leaves the
  building.

And the radio is already everywhere: every phone, laptop, and hub built this decade speaks BLE, so
there's **no dongle, no custom radio, no bridge** to buy — Home Assistant, a Mac, or a spare ESP32
all drive the same GATT API out of the box. The link is encrypted and authenticated on top (bonding,
or signed commands — [`docs/SECURITY.md`](docs/SECURITY.md)), so "direct" doesn't mean "wide open."

The one honest cost is **range**: BLE is a room, not a farm. Big grow? Put a cheap always-on central
— a spare ESP32, a Pi — in each zone, driving the strips in its own room over the same GATT API. You
scale by adding radios you own, not by routing through someone else's.

## What to buy

> Somewhere in a warehouse, a Tuya CB2S wifi chip sits soldered to a power strip, blissfully unaware
> that you are coming for it with a desoldering iron and a NimBLE GATT vendetta.

Tested donors — strips cut open, rewired, and running this firmware:

| Photo                                                                              | Strip                                                                                 | Outlets              | USB              | Stock module | Caveats                                                                                                                                                         |
| ---------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- | -------------------- | ---------------- | ------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| <img src="images/donor-yozisital.webp" alt="Yozisital 8-outlet strip" width="200"> | **Yozisital** 8-outlet station ([`B0DZWLRKGW`](https://www.amazon.com/dp/B0DZWLRKGW)) | 6 smart, 2 always-on | 2 USB-A, 2 USB-C | Tuya CB2S    | No pull-downs on the relay lines: 3 outlets can blip on at power-on, before the firmware takes the pins ([why, and the fix](docs/HARDWARE.md#boot-safe-relays)) |

Converted another one? Add a row: the photo goes in `images/`, the pin and polarity changes in
[HARDWARE.md](docs/HARDWARE.md).

Any **6-relay strip with one LED and one button** comes along quietly with minor tweaks — relay
GPIOs in `firmware/main/pins.h`, relay/LED polarity in Kconfig/`led.c`. A different outlet count is a
**firmware-only** change: set `CONFIG_APP_PORTS_COUNT` and map that many `RELAY_GPIO[]` pins. **Build
the firmware once; the CLI and Home Assistant auto-adjust** — they read the count from the strip and
need no rebuild. The default 6-of-8 build spends one status byte; the protocol scales to 255 outlets
(above 16, state moves off the advert onto the connection), though the current firmware mask caps a
build at 16 and >~8 physical relays need a GPIO expander. Details:
[`docs/HARDWARE.md`](docs/HARDWARE.md) and [`docs/BLE.md`](docs/BLE.md#outlet-count--scaling).

## Quick start

Boxed strip → couch-controlled outlets, five steps (six with Wi-Fi):

1. **Transplant** — evict the stock module, wire in the XIAO. The one step with mains and solder, so
   it gets adult supervision: [`docs/HARDWARE.md`](docs/HARDWARE.md).

2. **Flash** (USB cable, just this once — after that it's decorative):

   ```sh
   cd firmware && make bootstrap && make release flash
   ```

3. **Pair it** — the default firmware is `bonded`: hold the button till the LED breathes
   (don't oversell it to a factory reset), then let your OS or Home Assistant bond. No key, no enroll.

   (Built `open+hmac-cmd` instead? Hold the button and hand it a secret — `cd cli && make sync` then
   `uv run art-ac-strip enroll` generates a key and saves it locally. See
   [`docs/SECURITY.md`](docs/SECURITY.md).)

4. **Boss it around** — later commands reuse the saved key automatically:

   ```sh
   uv run art-ac-strip ui     # arrow-key control
   ```

   Home Assistant finds it on its own — paste the same key into its setup ([`hass/`](hass/));
   rolling your own client? [`docs/BLE.md`](docs/BLE.md).

5. **Wi-Fi build?** Hand it your network, over BLE or (hold the button) its setup network:
   `uv run art-ac-strip wifi station home-wifi`. Home Assistant then finds it on the LAN.

6. **Update later** — `cd firmware && make ota`. New firmware over the air, cable still in the
   drawer.

## Features

- **Aggressively minimal** — no cloud, Matter, Thread, or border router. One button handles pairing,
  Wi-Fi setup, and factory reset (not the outlets — the outlets are the radio's job). Reuses the
  strip's own hardware — swap the brain, keep the body.
- **Local Wi-Fi, when BLE runs out of range** — three builds: BLE only (the default), BLE + Wi-Fi, or
  Wi-Fi only. The strip joins your network or runs its own (no router at all), serves a small REST API
  with a live event stream, and announces itself over mDNS. Set it up over BLE, or hold the button and
  join its setup network from a phone. See [`docs/WIFI.md`](docs/WIFI.md).
- **Per-outlet control** — read, write, and notify each of the 6 outlets; flip one over BLE and
  every subscribed client hears about it before the relay's done clicking.
- **Power-on policy** — per outlet: ON, OFF, or "whatever you were doing before the power blinked,"
  with an inheritable global default for the indecisive.
- **A name** — "Grow lights" instead of `art-ac-strip-a1b2c3`, set once and shared by BLE, the LAN,
  and mDNS. Discovery keys on the fixed id, so renaming never orphans a client.
- **Open BLE protocol** — fully documented GATT, no reverse-engineering required. Any BLE central
  can drive it; see [`docs/BLE.md`](docs/BLE.md).
- **Three security modes** — `bonded` (the default: encrypted link, strongest), `open+hmac-cmd`
  (signed, replay-protected commands over a no-bond link that roams), or wide-`open` for the bench.
  Details and the threat model in [`docs/SECURITY.md`](docs/SECURITY.md).
- **OTA updates** — over BLE or Wi-Fi, into a spare app slot; a bad image rolls back on its own.
- **Python CLI** — reference client over BLE or Wi-Fi: scan, switch, name, set defaults, set up
  Wi-Fi, stream logs, push OTA updates.
- **Home Assistant** (2025.8+) — HACS custom component: discovered on the LAN over zeroconf, or over
  BLE for a strip without Wi-Fi; live push either way; bonds natively.

## Which security mode?

There's no golden bullet — pick by how you'll actually use the strip:

- **Default — `bonded`.** The strongest (an encrypted link, the only mode with
  confidentiality), and it pairs cleanly with a phone, a Mac, _and_ Home Assistant (the integration
  bonds natively — no out-of-band dance). The one limit: a bond lives on the one controller that
  paired and can't roam, so if the strip moves between adapters or ESPHome proxies, bond each one
  (**Reconfigure** in HA).
- **Need it to roam — `open+hmac-cmd`.** Plaintext link, but every control write is signed with HMAC + a
  replay counter. No bond, no per-connection session, so the secret rides each command across any
  adapter or proxy. Authenticates _who_ may switch your outlets; doesn't hide traffic (status is in
  the advert anyway).
- **Bench / fully trusted — `open`.** No keys, no enrollment, any BLE central writes two bytes —
  the cleanest possible protocol. Fine on a trusted network; don't ship your house on it.

Wi-Fi builds pick the LAN's mode on its own: `open`, or `hmac` (every write signed, the same secret as
BLE `open+hmac-cmd`). Anything sent over BLE — Wi-Fi setup and OTA included — is only as protected as
the BLE mode, so an `hmac` LAN wants a BLE mode other than `open`.

The full reasoning and threat model are in [`docs/SECURITY.md`](docs/SECURITY.md).

## Controls and indicators

The entire user interface is one button and one green LED. There is no app to install, no QR code to
scan, no account — just a button that does three things depending on how long you can commit to
pressing it:

| Gesture     | Hold   | Action                                                                                 |
| ----------- | ------ | -------------------------------------------------------------------------------------- |
| Short press | < 2 s  | cancel pairing if it's open; otherwise does nothing                                    |
| Medium hold | 2–10 s | open the pairing window (30 s, or until one client enrolls); Wi-Fi builds: 5 min, with the setup network up |
| Long hold   | ≥ 10 s | factory reset — wipe config + credentials, then reboot                                 |

The button changes outlets for exactly nobody — that's the radio's job. It only handles pairing,
Wi-Fi setup, and the nuclear option.

The LED tells you what the button is _about_ to do, so you can let go in time. At 2 s it starts
breathing (release now → pairing); keep holding to 10 s and it drops to a slow blink (release now →
factory reset). The action fires on release, matching whatever the LED was just doing — so the strip
always warns you before it forgets your life.

| LED pattern  | What it means                                                                  |
| ------------ | ------------------------------------------------------------------------------ |
| Off          | idle (advertising, on BLE builds)                                              |
| Solid        | connected: a BLE client, a Wi-Fi lease, or a device on the strip's own network |
| Breathe      | pairing armed (held to 2 s, window open)                                       |
| Double-blink | OTA flash in progress                                                          |
| Fast blink   | fault — latched until a BLE client reconnects                                  |
| Slow blink   | factory-reset armed (held to 10 s)                                             |

That green status LED is the only light the firmware drives; the outlet and power/surge LEDs are
pure hardware (wiring details in [`docs/HARDWARE.md`](docs/HARDWARE.md)).

## Hardware

- **MCU:** Seeed XIAO ESP32-C3 (drops straight into the CB2S module's footprint).
- Built for a strip whose **6 relays + 1 status LED + 1 button** hang directly off 3.3 V GPIO — no
  I/O expander, no shift register, no drama.

## Contents

- [`firmware/`](firmware/) — ESP-IDF firmware; build/flash/usage inside.
- [`cli/`](cli/) — Python CLI; reference/debug client over BLE or Wi-Fi, not required at runtime,
  includes the OTA updater.
- [`hass/`](hass/) — Home Assistant integration (HACS custom component), discovered over zeroconf or
  BLE, live push.
- [`docs/BLE.md`](docs/BLE.md) — the BLE protocol: GATT services, payload formats, validation, OTA.
- [`docs/TESTING.md`](docs/TESTING.md) — unit and hardware-in-the-loop testing: one command per layer.
- [`docs/WIFI.md`](docs/WIFI.md) — the Wi-Fi side: modes, setup, discovery, the REST API.
- [`docs/SECURITY.md`](docs/SECURITY.md) — the three security modes and an honest, wrench-aware
  threat model.
- [`docs/HARDWARE.md`](docs/HARDWARE.md) — teardown, CB2S rework, GPIO map, relay drive, and the
  mains safety you will actually read.

## License

MIT. Do what you like; the smoke is on you.
