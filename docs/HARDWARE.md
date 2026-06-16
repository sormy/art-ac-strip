# art-ac-strip hardware

> ⚠️ **MAINS VOLTAGE.** Everything past the relay coils sits at line potential — the kind that stops
> hearts, not the kind that tickles. Work on it **unplugged**. Use an isolation transformer for any
> powered testing. Keep it in its enclosure in normal use. The strip does not respect your
> confidence.

This is the story of one specific strip, gutted and given a new brain. Any 6-relay strip with a
button and a status LED driven straight off 3.3 V GPIO behaves the same — only the pad mapping and
polarities change, which is a polite way of saying _your wires will land somewhere else, so meter
before you believe this table._

## Bill of materials

The patient:

- **Example strip** — "Yozisital" 6-smart-outlet + 4-USB station (Amazon `B0DZWLRKGW`): 6 relay
  outlets, 2 always-on outlets, 2 USB-C, 2 USB-A, one button, one status LED.
- **Stock brain (evicted)** — Tuya **CB2S** Wi-Fi module (BK7231-class), soldered to flat PCB pads.
- **New brain (installed)** — Seeed **XIAO ESP32-C3**.

The board already knows how to be a smart power strip: mains supply (5 V SMPS → coils, 3V3 LDO),
relay driver transistors, LED, button — all 3.3 V logic. We're not redesigning any of that. We're
performing a brain transplant: evict the CB2S, wire the XIAO into the same relay nets + LED +
button + 3V3 + GND, and leave the USB ports and dumb outlets to mind their own business.

## Rework

1. **Unplug.** Then confirm it's unplugged. Then discharge the 5 V bulk cap, because capacitors hold
   grudges.
2. Open the enclosure; expose the CB2S board.
3. **Evict the CB2S** — wick each pad with solder wick and an ordinary iron, then lift the module.
   Clean the pads and hunt for bridges; a bridge you don't see now is a mystery you'll chase later.
4. **Map the pads** with a meter, unpowered: every relay driver input, LED, button, 3V3, GND. Trust
   the meter, not the silkscreen, not this doc.
5. **Wire the XIAO** to those nets with short jumpers. Feed it from the board's own 3V3 rail into
   the XIAO's 3V3 pin — it's right there, so don't make a long wire out of pride. (The onboard LDO
   would happily take 5 V on the _5V_ pin, but that's a needless run; and 5 V on the **3V3** pin is
   how you turn an ESP32 into a small, sad fuse.) Common ground. Tape the XIAO and its antenna
   inside the top cover, antenna well clear of the mains/relay board.
6. **Confirm relays OFF at rest** (see Boot-safe relays) _before_ anything sees mains.
7. _(Optional)_ relay-GPIO pull-downs — see Boot-safe relays.

## GPIO map

Pin assignment for this build (`main/pins.h` is the source of truth; this table is just its friendly
narrator):

| Function   | GPIO         | Pad        | Notes                                   |
| ---------- | ------------ | ---------- | --------------------------------------- |
| RELAY_0–5  | 3,4,5,6,7,10 | D1–D5, D10 | plain GPIO                              |
| BUTTON     | 20           | D7         | active-low; board has an ext 1k pull-up |
| STATUS_LED | 9            | D9         | active-low, open-drain (shares BOOT)    |

Relays steer clear of the strapping pins (GPIO2/8/9) and USB-JTAG (18/19); UART0 (20/21) is fair
game because the console rides USB-JTAG instead. GPIO21 (D6) is the lone spare. Polarities and
internal pulls are Kconfig knobs — point `pins.h` somewhere else for a different board.

## LEDs

- **6 outlet LEDs** — hardwired to the relay outputs, so each lights with its relay. Zero GPIO, zero
  firmware, zero opinions.
- **Status LED** (D9) — the one indicator the MCU actually controls; blink vocabulary in the
  [primary README](../README.md#controls-and-indicators). Mute it entirely with
  `CONFIG_APP_LED_ENABLE=n` if a glowing strip offends you.
- **Power + surge LEDs** — the strip's own circuitry runs these; the MCU never meets them.

## Relay drive

Each 5 V coil is switched by a transistor off a 3.3 V GPIO. A Kconfig knob says which logic level
energises it, and firmware slams every relay OFF at init. Keep the coil flyback diode — it's the
thing standing between an inductive kick and a dead transistor. This board drives active-high; yours
might not, so verify and set the polarity to match.

### Boot-safe relays

From reset until firmware grabs the pins, the relay GPIOs float (high-Z) — a brief lawless interval
before the firmware shows up to enforce order. If the board doesn't pull a channel to its OFF level,
a relay can twitch closed at power-on (operate time ~5–10 ms, comfortably shorter than the ~100–200
ms boot window); on the example board, three channels do exactly this.

**Harmless in practice** — a sub-second blip won't spin up an SMPS or button-logic load; only a
plain resistive load like a lamp gives a visible flicker. Firmware drives all relays OFF as its very
first act, but it simply isn't awake yet during the bootloader window.

Want it gone anyway? A 10 kΩ pull-down from each relay GPIO to its OFF level holds the line through
that window. The reference build skips it — no spare board area, and a harmless flicker isn't worth
the real estate.

## Power management

It lives on mains, so power management is a gentle affair, not a battery-life crusade. The release
profile runs DFS + light sleep + BT modem sleep; relay GPIO latches survive light sleep (your
energised outlets stay energised — no spooky midnight shutoffs) and the button wakes the core. The
XIAO's 32.768 kHz crystal doubles as the BLE low-power clock — if rework knocked it off, switch to
the RC fallback (Kconfig) and make peace with higher sleep current. The debug profile keeps PM off
so USB-JTAG stays awake and talkative.

## Flash wear

Last outlet state hits NVS **only when a port's policy is LAST_STATE** — otherwise it's never read
at boot, so nothing is ever written, and the flash lives a long quiet life. When it _is_ used,
writes go through a debounce window (not one-per-toggle, your flash will thank you) and NVS
wear-levels them across the partition. A hard power cut can cost you up to one window's worth — the
price of not writing flash on every click.

## Mains safety

Read this part twice; the strip only gives you one mistake.

- Never work on it powered without isolation; never touch the relay/AC side while it's energised.
- Respect creepage and clearance between the XIAO wiring and mains traces — route every jumper away
  from the AC side, not "mostly" away.
- Keep the original fusing and enclosure; strain-relieve anything you add.
- This is hobbyist rework of a mains appliance. You own the risk, the smoke, and the consequences.
