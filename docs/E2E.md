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
  `EXTRA_SDKCFG=sdkconfig.openhmac-cmd` / `sdkconfig.open`.
- Run **Functional** plus the **one** security section for the mode you flashed.

## Functional (any mode)

### Control

- [ ] **Flip** — on / off / toggle each outlet → relay **clicks** (audible; the suite can't hear it),
      `status` reflects it **[auto: status half]**
- [ ] **All on / all off** — bulk commands flip every outlet **[auto]**
- [ ] **Set mask** — set all outlets to a bitmask in one command **[auto]**
- [ ] **Invalid rejected** — out-of-range port or bad mask → rejected, no outlet changes **[auto]**

### State reporting

- [ ] **Advertised status** — relay state reads from the advert with no connection (scan only) **[auto]**
- [ ] **Notify** — subscribe, then flip from CLI / HA / button → a notification arrives **[auto]**
- [ ] **External change** — flip from client A → client B and the advert reflect it
- [ ] **Private status (`CONFIG_APP_ADV_STATUS_BYTE=n`)** — no status in the advert whatever the
      outlets do; delivery falls to the notify channel **[auto]** (that CLI/HA still track it: manual)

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

- [ ] **No-auth control** — any client connects and flips outlets, no key / pairing / prompt **[auto]**
- [ ] **Reads open** — status / defaults / device info readable by anyone **[auto]**
- [ ] **Nothing stored** — the strip reports zero bonds; open builds bond nothing **[auto]**
- [ ] **No pairing** — connecting never raises a pairing or confirm dialog
- [ ] **Through a proxy** — works via an ESPHome Bluetooth proxy
- [ ] **Roams / reconnects** — works across adapters and after reboot, no re-pair (nothing stored) **[auto]**

### `open+hmac-cmd` (opt-in)

Open reads; control writes carry `command ‖ counter ‖ HMAC-SHA256(key, command‖counter)`; keys
enrolled in the window; monotonic counter for replay protection.

- [ ] **Reads open** — status / defaults / counter readable with no key **[auto]**
- [ ] **No / wrong key → no control** — unsigned or wrong-key write → rejected, no outlet change **[auto]**
- [ ] **Correct key → control** — signed command from the enrolled key flips outlets **[auto]**
- [ ] **Enroll in window** — hold the button, enroll a key → stored; control works after **[auto]**
- [ ] **No enroll outside window** — enroll with the window shut → rejected **[auto]**
- [ ] **Key persists** — strip reboot → key retained; control works without re-enroll **[auto]**
- [ ] **Second key** — enroll another key in a new window → both keys control **[auto]**
- [ ] **Table full** — enroll past the key-table limit → rejected, or oldest evicted (per build) **[auto]**
- [ ] **Replay rejected** — resend an accepted signed command (same counter) → rejected **[auto]**
- [ ] **Counter resync** — after a strip reboot, client reads the counter, resyncs, control works **[auto]**
- [ ] **Roams** — control works via an ESPHome proxy and whichever adapter HA picks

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
- [ ] **No NVS churn on reconnect** — a bonded reconnect restores CCCDs without re-writing the
      unchanged ones to flash (regression `store_entry_unchanged`) **[auto]**
- [ ] **Window timeout** — open window, wait 60 s without pairing → LED off, no bond
- [ ] **Cancel** — open window, short-press button → window closes, no bond
- [ ] **Second device** — open window again, pair device B → A and B both control (max 6)
- [ ] **OTA gated** — unbonded + window shut → OTA refused; bonded or window open → OTA works

## Home Assistant integration

The custom component (`hass/`). Run against a real HA instance with a Bluetooth adapter or ESPHome
proxy in range; the mode is detected from the strip, never chosen in the UI. The component has its own
unit suite (`hass/tests/`) — these are the on-hardware flow checks that unit tests can't reach.

### Add a device

- [ ] **Auto-discovery** — power a strip on in range → HA surfaces it under *Settings → Devices* to add
- [ ] **Manual add** — *Add integration → art-ac-strip* → discovered strips list; pick one
- [ ] **No devices** — none in range → "No art-ac-strip found nearby"
- [ ] **Already configured** — add a strip that's already set up → aborted, no duplicate
- [ ] **Can't connect** — strip out of range at submit → "Couldn't connect", retryable

Routing is per detected mode:

- [ ] **open** — confirm → added straight away, no key or bond prompt
- [ ] **open+hmac-cmd, enroll** — key screen, submit **blank** → HA enrolls a fresh random key (button
      held) → control works
- [ ] **open+hmac-cmd, custom key** — key screen, paste a 64-hex key already enrolled via the CLI →
      stored as-is, no enroll → control works
- [ ] **open+hmac-cmd, bad key** — paste non-hex / wrong-length → "must be 64 hex…", re-prompt
- [ ] **open+hmac-cmd, enroll fails** — submit blank with the window shut → "Couldn't enroll", re-prompt
- [ ] **open+hmac-cmd, table full** — enroll when the strip's 6-key table is full → "key table is full"
- [ ] **bonded, auto-bond** — bond dialog (hold button) → HA pairs via a Just-Works agent in one
      submit, no OS prompt → entities appear
- [ ] **bonded, already bonded** — re-add a strip the host still holds a bond for → added directly,
      no bond dialog
- [ ] **bonded, bond fails** — submit the bond dialog with the LED dark → "Couldn't bond", re-prompt
- [ ] **Detect doesn't wedge** — adding an unbonded bonding-strip routes to the bond dialog off the
      advert alone (no encrypted read on an unbonded link → no `org.bluez.Error.InProgress`)

### Entities (all modes)

- [ ] **Outlet switches** — one per outlet; toggle in the UI → relay follows; an external flip → the
      switch reflects it
- [ ] **Switch unavailable until known** — before the first state lands, switches show *unavailable*,
      not a false Off
- [ ] **System power-on select** — Off / On / Last state → writes the system policy
- [ ] **Per-outlet power-on select** — Off / On / Last state / Inherit → writes that outlet's policy
- [ ] **Selects populate** — after setup the selects fill from the strip (encrypted `defaults`
      subscribe lands) and refresh when changed elsewhere

### Reconfigure & re-auth

- [ ] **hmac reconfigure** — **⋮ → Reconfigure** → key screen pre-filled with the current key; submit
      keeps it, blank enrolls a new one (button held); device, entities, automations kept
- [ ] **hmac re-auth** — control fails for a wrong/missing key → HA raises a re-auth prompt → enter
      the enrolled hex key → stored, control resumes (fixes HA's copy; no strip window needed)
- [ ] **bonded reconfigure** — **⋮ → Reconfigure** → re-bond dialog clears the stale host bond and
      re-pairs in place; use after a factory reset, or to bond a second adapter for roaming
- [ ] **open reconfigure** — **⋮ → Reconfigure** → "Nothing to reconfigure" (no credential to re-establish)
- [ ] **Reflashed to another mode** — reconfigure detects the *live* mode, not the stored one (a strip
      reflashed bonded→hmac routes to the key screen)

### Remove

- [ ] **Remove device** — delete the integration → entities gone; on BlueZ the host bond is cleared
      too, so a re-add pairs clean (no leftover bond, no `make unbond`)

## Known limitations (expected, not failures)

- **A single bond doesn't roam.** A bond lives on the controller that paired. To roam, bond each
  reachable adapter (move the strip near each, **⋮ → Reconfigure**) — one bond alone won't follow the
  strip across adapters / proxies.
- **Just Works = no MITM.** An attacker present _during_ the pairing window could MITM that one
  bond.
