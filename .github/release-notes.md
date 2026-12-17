**art-ac-strip**: open firmware for a 6-outlet smart power strip. Its Tuya module comes out, a Seeed
**XIAO ESP32-C3** goes in, and the strip answers to Bluetooth, Wi-Fi, and Home Assistant. No cloud, no
app. More in the [repository](https://github.com/${REPO}).

> ⚠️ **Mains voltage.** Unplug the strip before opening it; keep it unplugged until it's closed.

## The 15-minute checklist

### ☐ 1. Parts

- A strip with a **Tuya CB2S** module (tested: Yozisital 6-outlet + 4-USB, Amazon `B0DZWLRKGW`).
- A **XIAO ESP32-C3**, a USB-C **data** cable, an iron, solder wick, wire, a multimeter.
- [**uv**](https://docs.astral.sh/uv/getting-started/installation/) on your computer.

### ☐ 2. Pick firmware

| You want                                                                   | `<name>`                                  |
| -------------------------------------------------------------------------- | ----------------------------------------- |
| **Most people:** Home Assistant over Wi-Fi, phone or laptop over Bluetooth | `ble-wifi.ble-auth-bonded.wifi-auth-open` |
| No Wi-Fi: Home Assistant over Bluetooth                                    | `ble.ble-auth-bonded`                     |
| Several Bluetooth adapters or ESPHome proxies                              | `ble.ble-auth-hmac`                       |
| Signed writes on your LAN too                                              | `ble-wifi.ble-auth-bonded.wifi-auth-hmac` |
| No Bluetooth: Wi-Fi only, set up from a phone                              | `wifi.wifi-auth-open`                     |

All 11 combinations are attached. ⚠️ **`-debug` builds carry a test backdoor** (anyone nearby can
reset or pair the strip): bench only.

### ☐ 3. Flash the XIAO on your desk

```sh
curl -LO https://github.com/${REPO}/releases/download/${TAG}/art-ac-strip-ble-wifi.ble-auth-bonded.wifi-auth-open-factory.bin
uvx esptool --chip esp32c3 write-flash 0x0 art-ac-strip-ble-wifi.ble-auth-bonded.wifi-auth-open-factory.bin
```

Port not found? Use a data cable, and hold **BOOT** while plugging in. Later updates go over the air.

### ☐ 4. Swap the brain

Desolder the CB2S, find its nets with a meter (unpowered), and wire the XIAO:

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

Power it from the strip's **3.3 V** rail into **3V3**; 5 V there kills it. Details:
[HARDWARE.md](https://github.com/${REPO}/blob/main/docs/HARDWARE.md).

### ☐ 5. Plug it in

Outlets start off. A relay that clicks on its own means a wiring slip: unplug and recheck.

### ☐ 6. Connect

**Home Assistant** (with Bluetooth near the strip: an adapter or an ESPHome proxy):

1. Install through HACS
   [![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=sormy&repository=art-ac-strip-hass&category=integration)
   and restart.
2. **Settings → Devices & services** → the discovered strip → **Add**.
3. Hold the button **~2 s** until the LED breathes (10 s is a factory reset), then **Submit**.
4. A Wi-Fi strip asks for your network, joins it, and runs over the LAN from then on.

**No Bluetooth near the strip:** hold the button, join `art-ac-strip-XXXXXX` from a phone (password:
the same name). A page asks for your Wi-Fi; once the strip joins, Home Assistant discovers it there.

**No Home Assistant:** `uv tool install "git+https://github.com/${REPO}#subdirectory=cli"`, hold the
button, then `art-ac-strip ui`.

## After

- **Button:** hold 2–10 s opens pairing and the Wi-Fi setup network; hold ≥ 10 s factory-resets.
- **LED:** solid = connected, breathing = pairing, double-blink = updating, fast blink = fault.
- **Update** with the same `<name>`'s plain `.bin`: `art-ac-strip ota art-ac-strip-<name>.bin`; a bad
  image rolls back.
- **Files:** `-factory.bin` for the first USB flash, `.bin` for OTA, `SHA256SUMS` to verify.
- **Stuck?** [README](https://github.com/${REPO}#readme) · [issues](https://github.com/${REPO}/issues)
