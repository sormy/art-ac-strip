**art-ac-strip** is open firmware for a cheap 6-outlet smart power strip: its Tuya Wi-Fi module comes
out, a Seeed **XIAO ESP32-C3** goes in, and the strip answers to Bluetooth, your Wi-Fi, and Home
Assistant. No cloud, no account, no app. Everything you need to get one running is on this page;
the [repository](https://github.com/${REPO}) has the rest.

> ⚠️ **Mains voltage.** The strip switches 120/230 V. Unplug it before you open it, and keep it
> unplugged until it's closed again.

## The 15-minute checklist

The soldering takes as long as it takes; everything else fits in 15 minutes.

### ☐ 1. Get the parts

- **A strip with a Tuya CB2S module** inside — tested on the Yozisital 6-outlet + 4-USB strip (Amazon
  `B0DZWLRKGW`). Other CB2S strips with 3.3 V relay drivers work once a meter agrees.
- **A Seeed XIAO ESP32-C3**, a USB-C **data** cable, a soldering iron, solder wick, thin wire, a
  multimeter.
- **[uv](https://docs.astral.sh/uv/getting-started/installation/)** on your computer — it runs every
  tool below, Python included: `curl -LsSf https://astral.sh/uv/install.sh | sh` (macOS, Linux).

### ☐ 2. Pick your firmware

| You want                                                                       | `<name>`                                  |
| ------------------------------------------------------------------------------ | ----------------------------------------- |
| **Most people:** Home Assistant over your Wi-Fi, phone or laptop over Bluetooth | `ble-wifi.ble-auth-bonded.wifi-auth-open` |
| No Wi-Fi on the strip: Home Assistant over its Bluetooth                        | `ble.ble-auth-bonded`                     |
| Home Assistant through several Bluetooth adapters or ESPHome proxies            | `ble.ble-auth-hmac`                       |
| Every write on your network signed too (you don't trust your LAN)               | `ble-wifi.ble-auth-bonded.wifi-auth-hmac` |

The name reads: radios, then the Bluetooth mode, then the Wi-Fi mode. `bonded` pairs like headphones
and encrypts; `hmac` signs each command with a key you enroll; `open` checks nothing (bench only).
All 11 combinations are attached below, each also as a `-debug` build — skip those unless you're
testing (see [Debug builds](#debug-builds)).

### ☐ 3. Flash the XIAO, on your desk

Plug the bare XIAO into your computer and run, with your `<name>` from step 2:

```sh
curl -LO https://github.com/${REPO}/releases/download/${TAG}/art-ac-strip-ble-wifi.ble-auth-bonded.wifi-auth-open-factory.bin
uvx esptool --chip esp32c3 write-flash 0x0 art-ac-strip-ble-wifi.ble-auth-bonded.wifi-auth-open-factory.bin
```

Port not found? Use a data cable, and hold the XIAO's **BOOT** button while you plug it in. This is
the only time you need the cable: later updates go over the air.

### ☐ 4. Swap the brain

1. **Unplug the strip**, open it, and desolder the CB2S module (solder wick, ordinary iron).
2. **Find the nets** with a meter, unpowered: the six relay-driver inputs, the button, the status LED,
   3.3 V, and ground — wherever the CB2S pads led.
3. **Wire the XIAO** with short jumpers:

```
                       XIAO ESP32-C3, top view
                         ┌────[USB-C]────┐
                (unused) │ D0         5V │ (unused)
   relay 0 ──────────────│ D1        GND │────────────── ground
   relay 1 ──────────────│ D2        3V3 │────────────── 3.3 V rail
   relay 2 ──────────────│ D3        D10 │────────────── relay 5
   relay 3 ──────────────│ D4         D9 │────────────── status LED
   relay 4 ──────────────│ D5         D8 │ (unused)
                (unused) │ D6         D7 │────────────── button
                         └───────────────┘
```

- Feed the XIAO from the strip's **3.3 V** rail into **3V3**. 5 V on the 3V3 pin destroys it.
- Relay *n* becomes outlet *n* in every app; which socket that is depends on your strip, so label
  them once it runs.
- Tape the XIAO inside the top cover, antenna away from the mains board. Close the strip.

Full teardown notes and the reasoning behind each pin:
[HARDWARE.md](https://github.com/${REPO}/blob/main/docs/HARDWARE.md).

### ☐ 5. Plug it in

Every outlet starts off, and nothing should click until you tell it to — a relay that clicks on its
own means a wiring slip: unplug and recheck step 4. The status LED stays dark while idle and lights
solid once something connects.

### ☐ 6. Connect it

**Home Assistant, Wi-Fi strip** (the "most people" file):

1. Install the CLI once: `uv tool install "git+https://github.com/${REPO}#subdirectory=cli"`
2. Hold the strip's button **~2 s**, until the LED breathes (not 10 s — that's a factory reset).
3. Run `art-ac-strip scan`, then `art-ac-strip -a <address> wifi station "<your Wi-Fi name>"`. It asks
   for the Wi-Fi password, your computer asks to pair — accept — and it prints the strip's address
   once it's on your network.
4. In Home Assistant, install the integration through HACS:
   [![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=sormy&repository=art-ac-strip-hass&category=integration)
   — or **HACS → ⋮ → Custom repositories**, add `https://github.com/sormy/art-ac-strip-hass` as an
   _Integration_, then **Download** — and restart Home Assistant.
5. **Settings → Devices & services** shows the strip as discovered: **Add**. You get a switch per
   outlet and a power-on policy (off, on, last state) per outlet.

**Home Assistant, Bluetooth-only strip:** skip 1–3. Home Assistant finds the strip over its own
Bluetooth; when it asks, hold the button ~2 s and **Submit**. An `hmac` strip asks for a key: hold the
button and submit the field blank to enroll a new one.

**No Home Assistant:** steps 1–2, then `art-ac-strip ui` gives you arrow-key control.

## Living with it

| Button               | Does                                                                     |
| -------------------- | ------------------------------------------------------------------------ |
| Short press          | closes the pairing window; otherwise nothing                             |
| Hold 2–10 s, release | pairing window and Wi-Fi setup network for 5 min (Bluetooth-only: 30 s)  |
| Hold ≥ 10 s, release | factory reset: forgets Wi-Fi, bonds, and keys (the LED slow-blinks first) |

The button never switches outlets. LED: off = idle, solid = connected, breathing = pairing window,
double-blink = updating, fast blink = fault.

```sh
art-ac-strip status          # outlets and power-on policies
art-ac-strip on 2            # also: off 2, toggle 2, all-on, all-off
art-ac-strip port-policy 2 last
art-ac-strip name "Grow lights"
```

With one strip in range the CLI finds it; with several it asks. `-a <address>` (Bluetooth) or
`-H <strip-ip>` (Wi-Fi) picks one directly.

## Updating

Flash the **same `<name>`** you installed — the plain `.bin`, not `-factory`:

```sh
uv tool upgrade art-ac-strip-cli
curl -LO https://github.com/${REPO}/releases/download/${TAG}/art-ac-strip-<name>.bin
art-ac-strip -a <address> ota art-ac-strip-<name>.bin     # or -H <strip-ip> over Wi-Fi
```

Settings, bonds, and keys survive; a bad image rolls back on its own. Home Assistant updates the
integration through HACS.

## Debug builds

> ⚠️ **A debug build has a backdoor, on purpose.** Don't use one if you want any security.

Every `<name>` also comes as `<name>-debug`, the build the test suite runs. It adds what makes a strip
testable, with no authentication in any security mode:

- **Test hooks** over Bluetooth and the network: anyone in range, or on your network, can reboot or
  factory-reset the strip, or open its pairing window and pair or enroll themselves.
- **The firmware log**, streamed to anyone who asks.
- **A Wi-Fi setup network at boot** whenever no network is saved — no button needed.
- **No power saving and no watchdog**, plus verbose logs.

Use one on a bench, to debug a strip, or to run the test suite. To leave it, flash a plain build of
the same `<name>` over the air ([Updating](#updating)).

## When it doesn't work

- **Home Assistant doesn't find a Wi-Fi strip** — it reaches Wi-Fi strips over the network only, so
  join it first (step 6.3); HA and the strip must be on the same network.
- **Home Assistant doesn't find a Bluetooth strip** — the HA host needs Bluetooth (or an ESPHome
  proxy) within a few metres.
- **"Couldn't bond" or a new phone can't connect** — hold the button ~2 s first; a bonded strip only
  takes new devices while the LED breathes.
- **Start over** — hold the button 10 s: Wi-Fi, bonds, and keys are wiped; outlets keep working.
- More: [the README](https://github.com/${REPO}#readme), [Home Assistant
  notes](https://github.com/${REPO}/tree/main/hass#readme), [issues](https://github.com/${REPO}/issues).

## Files

- `art-ac-strip-<name>-factory.bin` — the first flash over USB, written at `0x0` (bootloader,
  partition table, app).
- `art-ac-strip-<name>.bin` — over-the-air updates.
- `art-ac-strip-<name>-debug-factory.bin`, `art-ac-strip-<name>-debug.bin` — the same, as a
  [debug build](#debug-builds): for testing only.
- `SHA256SUMS` — check a download with `sha256sum -c SHA256SUMS --ignore-missing`. Images aren't
  signed; the checksums and GitHub's HTTPS are the trust.
