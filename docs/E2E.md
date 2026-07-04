# End-to-end testing

Real-hardware checks that unit tests can't cover: SMP bonding, NVS persistence, the button, OTA, the
radio. Two layers:

1. **Automated suite** (`cli/e2e/`, pytest over BLE) — the primary layer. Drives a live strip and
   asserts the contract, using the debug characteristic (slot `0A`, debug builds) as the oracle:
   it streams the strip's state and takes `button <ms>` / `reboot` writes, so the harness opens the
   pairing window and power-cycles headlessly. See `cli/e2e/README.md` to run. Suites: `smoke`,
   `main`, `extended`, `regression` (one test per shipped bug).
2. **Manual checklist** (below) — what still needs a human: audible relay clicks, the physical button
   feel, roaming a strip between adapters, the Home Assistant config-flow UI, and a real OTA image.
   Items the automated suite now covers are tagged **[auto]**; run the rest by hand for a release.

## Setup

- Client = CLI (`art-ac-strip -a <ADDR> …`) or Home Assistant.
- Open window = hold the button ~2 s (LED breathes). Factory reset = hold ~10 s. Reset =
  power-cycle.
- Flash the mode under test: default `bonded`, or
  `EXTRA_SDKCFG=sdkconfig.openhmac` / `sdkconfig.open`.
- Run **Functional** plus the **one** security section for the mode you flashed.

## Functional (any mode)

### Control

- [ ] **Flip** — on / off / toggle each outlet → relay **clicks** (audible; the suite can't hear it),
      `status` reflects it **[auto: status half]**
- [ ] **All on / all off** — bulk commands flip every outlet **[auto]**
- [ ] **Set mask** — set all outlets to a bitmask in one command **[auto]**
- [ ] **Invalid rejected** — out-of-range port or bad mask → rejected, no outlet changes **[auto]**

### State reporting

- [ ] **Advertised status** — relay state reads from the advert with no connection (scan only)
- [ ] **Notify** — subscribe, then flip from CLI / HA / button → a notification arrives **[auto]**
- [ ] **External change** — flip from client A → client B and the advert reflect it
- [ ] **Private status (`CONFIG_APP_ADV_STATUS_BYTE=n`)** — no status in the advert; CLI `status`
      reads it, `subscribe` streams it, and HA still tracks switches (pull within ~10 s)

### Power-on policy

Per-port: Off / On / Last state / Inherit; system default: Off / On / Last state ("Inherit" follows
it). Changes take effect on the **next** power-up.

- [ ] **System On** — system = On, port = Inherit → reset → port powers up **On** **[auto]**
- [ ] **System Off** — system = Off, port = Inherit → reset → port powers up **Off** **[auto]**
- [ ] **Per-port override** — system = Off, port = On → reset → port powers up **On** (own policy
      wins) **[auto]**
- [ ] **Last state** — port = Last state; on → reset → on; off → reset → off **[auto]**
- [ ] **Policies persist** — set policies, reset → read back unchanged **[auto]**
- [ ] **Glitch-free boot** — outlets start Off on power-up, then settle to policy (no spurious On) —
      **manual only** (the sub-second transient is gone by the time BLE reconnects)

### OTA — manual only

Not automatable from the E2E suite (needs a real ~1 MB image, a second adapter, and watching the
flash). Run these by hand for a release; push with `art-ac-strip update <ADDR> <image.bin>`.

- [ ] **OTA works** — push an image → validates, reboots into the new firmware
- [ ] **State survives OTA** — outlet policies and last state intact after the update
- [ ] **OTA safety** — interrupt the transfer mid-way → strip stays on the **old** image (not
      bricked)
- [ ] **OTA holds other links** — push an image while a second client stays connected → the second
      link survives the flash (regression `0663604`: the upfront-erase radio-starvation storm)

### Misc

- [ ] **Outlet count** — the configured count (default 6) = the number of controllable outlets

## Security — run the section for your mode

### `open`

No auth; intentionally wide open. Bench / trusted environments only.

- [ ] **No-auth control** — any client connects and flips outlets, no key / pairing / prompt
- [ ] **Reads open** — status / defaults / device info readable by anyone
- [ ] **No pairing** — connecting never raises a pairing or confirm dialog
- [ ] **Through a proxy** — works via an ESPHome Bluetooth proxy
- [ ] **Roams / reconnects** — works across adapters and after reboot, no re-pair (nothing stored)

### `open+hmac` (opt-in)

Open reads; control writes carry `command ‖ counter ‖ HMAC-SHA256(key, command‖counter)`; keys
enrolled in the window; monotonic counter for replay protection.

- [ ] **Reads open** — status / defaults / counter readable with no key
- [ ] **No / wrong key → no control** — unsigned or wrong-key write → rejected, no outlet change
- [ ] **Correct key → control** — signed command from the enrolled key flips outlets
- [ ] **Enroll in window** — hold the button, enroll a key → stored; control works after
- [ ] **No enroll outside window** — enroll with the window shut → rejected
- [ ] **Key persists** — strip reboot → key retained; control works without re-enroll
- [ ] **Second key** — enroll another key in a new window → both keys control
- [ ] **Table full** — enroll past the key-table limit → rejected, or oldest evicted (per build)
- [ ] **Replay rejected** — resend an accepted signed command (same counter) → rejected
- [ ] **Counter resync** — after a strip reboot, client reads the counter, resyncs, control works
- [ ] **Roams** — control works via an ESPHome proxy and whichever adapter HA picks
- [ ] **(HA) Reconfigure re-enrolls the key** — factory-reset the strip (wipes the key table) →
      control fails → **⋮ → Reconfigure**, open window, submit → re-enrolls the stored key with **no
      key prompt**; control works; device, entities, automations kept

### `bonded`

Encrypted link; control gated by the button window. OTA is gated like any control (open the window).

- [ ] **Locked** — window shut, not bonded → connect + `on 0` → dropped, no control
- [ ] **Bond** — factory-reset, open window, pair → bonds in one confirm, LED goes off
- [ ] **No second bond** — right after, another client tries to pair → rejected (window shut)
- [ ] **Factory reset drops old client** — reset strip (keep the client's bond) → client can't
      connect
- [ ] **Client forgot** — remove bond on client, window shut → rejected; open window → re-pairs
      clean
- [ ] **No re-prompt** — bonded, rerun the client → connects silently
- [ ] **Power-cycle retains bonds** — power-cycle the strip → reconnects, no re-pair, control works
      **[auto: bonds count survives `reboot`, --destructive]**
- [ ] **Window survives a returning client** — open window, reconnect an already-bonded client →
      window stays open (only a NEW bond closes it) **[auto]**
- [ ] **Notify alive after reconnect** — bonded client reconnects, flip from elsewhere → notify still
      arrives (no re-subscribe) **[auto]**
- [ ] **Remove device clears bond** — remove the device in HA → host bond gone (re-add is clean, no
      `make unbond`)
- [ ] **Window timeout** — open window, wait 60 s without pairing → LED off, no bond
- [ ] **Cancel** — open window, short-press button → window closes, no bond
- [ ] **Second device** — open window again, pair device B → A and B both control (max 6)
- [ ] **OTA gated** — unbonded + window shut → OTA refused; bonded or window open → OTA works

HA integration specifics:

- [ ] **Detect doesn't wedge** — add an unbonded strip → routes to the Bond dialog with no stalled
      read; a later `defaults` read still works (no `org.bluez.Error.InProgress`)
- [ ] **Already-bonded skips pairing** — re-add a strip the host still holds a bond for → straight to
      added, no Bond dialog
- [ ] **Reconfigure re-bonds** — factory-reset the strip, **⋮ → Reconfigure**, open window → re-bonds
      in place; device, entities, automations kept
- [ ] **Reconfigure adds an adapter** — move strip near a second adapter, Reconfigure → both bonded,
      either controls (roaming)
- [ ] **Selects populate** — after bonding, the power-on selects fill in (encrypted `defaults` read
      lands), and refresh on a poll

## Known limitations (expected, not failures)

- **A single bond doesn't roam.** A bond lives on the controller that paired. To roam, bond each
  reachable adapter (move the strip near each, **⋮ → Reconfigure**) — one bond alone won't follow the
  strip across adapters / proxies.
- **Just Works = no MITM.** An attacker present _during_ the pairing window could MITM that one
  bond.
