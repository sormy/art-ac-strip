# art-ac-strip hardware

> ⚠️ **MAINS VOLTAGE.** Everything past the relay coils is at line potential. Work on it
> **unplugged**; use an isolation transformer for any powered testing; keep it in its enclosure in
> normal use.

This documents the **reference build** — one specific strip. Any 6-relay strip with a button and a
status LED driven directly from 3.3 V GPIO works the same way; only the pad mapping and polarities
change.

## Bill of materials

- **Example strip**: "Yozisital" 6-smart-outlet + 4-USB station (Amazon `B0DZWLRKGW`) — 6 relay
  outlets, 2 always-on outlets, 2 USB-C, 2 USB-A, one button, one status LED.
- **Stock control**: Tuya **CB2S** Wi-Fi module (BK7231-class), soldered to flat PCB pads.
- **Replacement MCU**: Seeed **XIAO ESP32-C3**.

The board keeps its mains supply (5 V SMPS → coils, 3V3 LDO), relay driver transistors, LED, and
button — all 3.3 V logic. We only swap the brain: desolder the CB2S and wire the XIAO to the same
relay nets + LED + button + 3V3 + GND. The USB ports and non-smart outlets are untouched.

## Rework

1. **Unplug**, confirm no mains, discharge the 5 V bulk cap.
2. Open the enclosure; expose the CB2S board.
3. **Desolder the CB2S** with solder wick and a regular iron — wick each pad, then lift the module;
   clean the pads, check for bridges.
4. **Map the pads** with a meter (unpowered): each relay driver input, LED, button, 3V3, GND.
5. **Wire the XIAO** to those nets with short jumper wires. Power it from the board's 3V3 rail into
   the XIAO's 3V3 pin — short run, it's right there. (The XIAO's onboard LDO would also accept 5 V
   on its 5V pin, but that's a needless long wire; never feed 5 V to the **3V3** pin.) Common
   ground. Tape the XIAO and its antenna to the inside of the top cover, antenna clear of the
   mains/relay board.
6. **Confirm relays OFF at rest** (see Boot-safe relays) before any mains test.
7. _(Optional)_ relay-GPIO pull-downs — see Boot-safe relays.

## GPIO map

Pin assignment for this build (authoritative in `main/pins.h`):

| Function   | GPIO         | Pad        | Notes                                   |
| ---------- | ------------ | ---------- | --------------------------------------- |
| RELAY_0–5  | 3,4,5,6,7,10 | D1–D5, D10 | plain GPIO                              |
| BUTTON     | 20           | D7         | active-low; board has an ext 1k pull-up |
| STATUS_LED | 9            | D9         | active-low, open-drain (shares BOOT)    |

Relays avoid the strapping pins (GPIO2/8/9) and USB-JTAG (18/19); UART0 (20/21) is free because the
console is USB-JTAG. GPIO21 (D6) is spare. Relay/button/LED polarity and internal pulls are Kconfig
knobs — remap pins in `pins.h` for a different board.

## LEDs

- **6 outlet LEDs** — wired to the relay outputs, so each lights with its relay (no GPIO).
- **Status LED** (D9) — the one MCU-driven indicator; patterns in
  [`README.md`](../firmware/README.md).
- **Power + surge LEDs** — driven by the strip's own circuitry, not the MCU.

## Relay drive

Each 5 V coil is switched by a transistor off a 3.3 V GPIO; a Kconfig knob sets which level
energises it, and firmware drives every relay OFF at init. Keep the coil flyback diode. On this
board the driver is active-high — verify yours and set the polarity to match.

### Boot-safe relays

From reset until firmware drives the pins, the relay GPIOs are high-Z. If the board doesn't pull a
channel to its OFF level, that relay can briefly close at power-on (operate time ~5–10 ms ≪ the
~100–200 ms boot window); on the example board, three channels do. **Harmless in practice** — a
sub-second make doesn't power up SMPS/button-logic loads; only a resistive load (e.g. a lamp)
flickers. Firmware drives all relays OFF as its first init, but can't act during the bootloader
window.

Optional fix: a 10 kΩ pull-down from each relay GPIO to its OFF level holds them through that
window. The reference build skips it — no spare board area, and the make is harmless.

## Power management

Mains-powered, so PM is modest. The release profile uses DFS + light sleep + BT modem sleep; relay
GPIO latches survive light sleep (energised outlets stay on) and the button wakes the core. The
XIAO's 32.768 kHz crystal serves as the BLE low-power clock — if it was removed in rework, switch
the clock source to the RC fallback (Kconfig) and accept higher sleep current. The debug profile
keeps PM off so USB-JTAG stays up.

## Flash wear

Last outlet state is persisted to NVS **only when a port's policy is LAST_STATE** — otherwise it's
never read at boot, so nothing is written. When it is used, writes go through a debounce window (not
per toggle) and NVS wear-levels them across the partition; a hard power cut can lose up to one
window.

## Mains safety

- Never work powered without isolation; never touch the relay/AC side energised.
- Keep creepage/clearance between the XIAO wiring and mains traces; route jumpers away from the AC
  side.
- Keep the original fusing + enclosure; strain-relieve added wiring.
- Hobbyist rework of a mains appliance — you assume the risk.
