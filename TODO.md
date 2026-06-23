# art-ac-strip TODO

Order: **stabilize the wire contract → split into three repos → refine docs.** Rest is backlog.

## Bugs to check (live hardware)

- [ ] **Connection LED never goes green on a HASS flip.** Firmware holds `LED_SOLID` from connect to
  disconnect, so a write's 30 s held link should show green — it doesn't, so the link is likely
  opened/closed per-write. Check `connected`/`disconnected reason=R` logs; suspect the proxy ignoring
  the idle hold.
- [ ] **A notify-only client doesn't light the connection LED.** A subscribed/streaming client (no
  write) leaves the LED off — seems to track write activity, not an open link/subscription. Likely the
  same root as the green-LED item above (and the connect-status bug below — untracked conn → no LED).
- [ ] **Pairing + factory-reset LED indications must outrank the connection (solid) LED.** A client
  connecting mid-pairing (or a factory-reset gesture in progress) must not clobber the breathe/reset
  pattern with `LED_SOLID`. `update_connection_led` orders fault > OTA > pairing > connected, but confirm
  nothing sets `LED_SOLID` directly on connect/disconnect bypassing that order, and that the factory-reset
  indication is represented in the priority (it currently isn't). Matches the breathing→connected jump
  seen when a central connects mid-bond.
- [ ] **Notify load on BlueZ/HASS — resolved by contract change; awaiting hardware confirm.** RCA
  (workflow + esp-nimble source): (A) `BLE_GAP_EVENT_CONNECT` status carries the read-remote-features
  result; BlueZ reports `0x1A` on a live link, and the `status==0` store gate dropped it → untracked →
  change-notifies dead. **Fixed** (Fix A): store on `ble_gap_conn_find`, not `status==0`. (B) The
  initial-value-on-subscribe push can't be made reliable on a bonded reconnect: NimBLE restores the
  persisted CCCD and fires SUBSCRIBE `reason=RESTORE`, but that push lands before BlueZ arms its handler
  (dropped), and the central's same-value `StartNotify` is suppressed (XOR gate) → no second push. So
  **clients now READ the initial value and use notify for changes only** — HASS hybrid (read + subscribe)
  and CLI both do this; `LOAD_VIA_READ` toggle removed; `docs/BLE.md` updated. Change-notifies still flow
  (`s_subscribed` set by the RESTORE event). **Confirm on hardware:** HASS load no longer times out;
  a flip from another client notifies in while the link is held. Firmware still pushes on subscribe
  (`notify_initial`/Fix B) — now dead vs the read contract; candidate for removal.
- [x] **`enc_change` terminate replaced — bonded reconnect no longer needs the pairing window.** The
  old `!bonded`-at-`enc_change` drop killed a bonded reconnect whenever `sec_state.bonded` wasn't set yet
  at that event (the "needs pairing on 100 %" symptom). New-bond gating moved to `PARING_COMPLETE` (fires
  only on a *fresh* pair — a reconnect re-encrypts and never lands there): admit one inside the window and
  shut it, terminate an out-of-window pair; `enc_change` is now log-only. **Confirm on hardware:** a
  reconnect with the window CLOSED connects + controls; firmware log shows `enc_change ok` and NO
  `pairing … status=0` on reconnect.
- [ ] **HASS read-fallback if the initial notify push is dropped.** Defense-in-depth: if
  `_event.wait()` times out once, read the (now-subscribed, encrypted) char once before disconnecting —
  so a dropped push can't churn the link even if some BlueZ version still races.
- [ ] **RPA reconnect "fix" retracted — the premise was wrong.** Previously marked fixed via
  `ble_hs_pvcy_set_resolve_enabled(1)` in `on_sync`. Two problems: (a) that call was **removed** in the
  textbook-public `on_sync` cleanup (no `pvcy`/resolving code in `ble.c` now), and (b) the dev Mac
  connects **public** (`f4:d4:88:…` type 0), not RPA — so there was never an RPA to resolve and the
  original symptom wasn't RPA. Real RPA support is unbuilt; see **RPA support** in the backlog. If a
  bonded **public** Mac still re-pairs on reconnect, the cause is NOT RPA — re-diagnose from the connect
  logs.
- [ ] **Re-verify pairing-window closure under a concurrent connection.** With one host holding an
  active link, confirm closing the window (timeout / new bond / button) behaves correctly — no mis-close
  or leak.
- [ ] **Pairing window seems to close on *any* successful connection, even an already-bonded reconnect.**
  Only a fresh bond should close it: in bonding mode nothing closes the window on CONNECT/ENC_CHANGE/
  SUBSCRIBE — only `PARING_COMPLETE` (`status==0` inside the window → `close_pairing_window("paired")`),
  the timeout, or the button. So a bonded reconnect closing the window means that "reconnect" is actually
  **re-pairing** (fresh SMP → `PARING_COMPLETE` fires → closes). For the **public** dev Mac that's NOT an
  RPA-resolution issue (a public bond needs no resolving) — suspect the central cleared its bond
  (→ `repeat_pairing`) or a stray close. Capture the `pairing` / `repeat_pairing` / `enc_change` lines on
  the reconnect: a `pairing … status=0` confirms a re-pair, its absence points to a stray close to hunt
  down.
- [ ] **Log streaming flaky — likely two separate bugs.** Over the `logs` notify char: (1) sometimes
  nothing prints until a reconnect — suspect the drain task / `debug_log_set_active` not picking up the
  first subscribe (race between the SUBSCRIBE event and the drain enabling); (2) sometimes extra blank
  lines appear — suspect newline framing in the `esp_log` hook or per-notify chunking. Investigate
  `debug_log.c` (queue drain + per-line framing) and the `logs` subscribe path in `ble.c`.

## 1. Stabilize the firmware contract (target: 16 ports max)

Freeze the wire shape before the split. Nothing's published, so break it freely now. 16 ports fits
direct GPIO and the default MTU (state stays one integer). The DC-strip fork keeps its own contract in
an isolated encode/decode layer. `BLE.md` is canonical.

      info            (read)              [version=1] [port_count 1–16]
      power_on_policy (read/write/notify) [system_policy] [per_port: ceil(N/4) B, 2-bit packed]
      ports           (read/notify/write) ceil(N/8) status bitmask + control (op|index|value)

- [x] **`info` char** (slot `d05e0008`): `[version=1][port_count]`, read first post-bond.
- [x] **`defaults` → `power_on_policy`** (UUID `d05e0003`): `[system_policy][per_port ceil(N/4) B]`.
- [x] **Bit-pack per-port policy** 2 bits/port, LSB-first; decode reads only N fields. Round-trip test.
- [x] **Rename "default" → policy** across firmware/CLI/HASS/`BLE.md`; follow-system = Inherit.
- [x] **`ports` status → `ceil(N/8)` bitmask** LE; control write stays `op|a|b` (`ALL_MASK` = 16-bit).
- [x] **Widen mask `uint8_t`→`uint16_t`** (NVS last-state u16, schema 2→3); `PORTS_COUNT` → Kconfig
  `APP_PORTS_COUNT` (range 1 16, default 6).
- [x] **`pins.h` sized to N** — `_Static_assert` rejects `PORTS_COUNT` past the wired pins.
- [x] **Advert status always fits** (≤2 B at 16); `CONFIG_APP_ADV_STATUS_BYTE` stays a privacy toggle.
- [x] **CLI + HASS decoders** unpack 2-bit policies + size status off `PORTS_COUNT`/`port_count` in one
  layer. Deferred: HASS reading `info` to add/remove entities on a reflash.
- [ ] **Forward-compat review** before freezing. Past 16 ⇒ expander + byte arrays + MTU; bump `info`
  version then.

## 2. Split the monorepo and author the three repos

- [ ] **Split into `art-ac-strip` / `-cli` / `-hass`** — `-hass` needs `custom_components/` + `hacs.json`
  at root. One commit, so each repo is `git init` + subdir (no `subtree split`).
- [ ] **Per-repo `.vscode/`** — split the mixed config; pick one firmware C/C++ language server.
- [ ] **Repoint GitHub links** to `sormy/art-ac-strip`/`-cli`/`-hass`; manifest links move to `-hass`.
- [ ] **Standalone OTA pusher in the firmware repo** — `make ota` shells into `../cli`, which vanishes
  after the split. Add a trimmed BLE OTA script (BEGIN/DATA/END/REBOOT + retry), no CLI dependency.
- [ ] **Tag releases** — `-hass` v1.0.0 (HACS), `-cli` (PyPI), `art-ac-strip` (OTA images).

## 3. Refine docs

- [ ] **Distribute `docs/`** — firmware repo is the hub (`BLE.md`/`HARDWARE.md`/`SECURITY.md`);
  repo-specific bits live with their repo.
- [ ] **Split `README.md`** into a front-door per repo.
- [ ] **Distribute logos** into each repo.

## Backlog (after the wrap-up)

- [ ] **OTA unreliable — reopened.** Recurred after the earlier `store_write_cb`-drop fix, so that wasn't
  the (whole) root. Symptoms: mid-flash drops / stalls. Re-investigate: NimBLE buffer/flow during the
  large DATA stream, the store-write path during a flash, MTU/throughput, and whether the resolvable-RPA
  / address-resolution changes affect it. Capture an OTA-with-`logs` trace when it fails.
- [x] **BLE log streaming (`CONFIG_APP_BLE_LOGS`) — done.** `debug_log.c`: `esp_log` hook → drop-on-full
  queue → low-prio drain task notifies the `logs` char (slot `d05e0009`); hook never touches NimBLE
  (deadlock). Idle with no subscriber, debug-only. `art-ac-strip logs`; unit-tested (`test_debug_log.c`,
  8 cases).
- [x] **OTA both profiles — done.** `make ota` follows the profile like `flash` (`release ota` for
  release).
- [ ] **Debug stub characteristic (debug-only).** Write-to-trigger char to inject test events head-less:
  simulate a button press (open the pairing window) + report LED state over notify. Lets the integration
  suite drive button-gated paths. Compile out of release.
- [ ] **End-to-end integration test suite (no manual steps).** Drives a real strip over BLE, asserts the
  contract live (connect, `info`, flip ports, read-back + notify echo, policy round-trip, advert). Cover
  all three modes. Bonding automation is the hard part — try BlueZ `bluetoothctl`/agent head-less (HA
  host as runner) + the debug stub char to open the window. `cli/notify_probe.py` seeds the asserts.
- [ ] **Security modes as make-modifiers (`open`/`hmac`/`bonding`) + README.** Replace
  `make flash EXTRA_SDKCFG=…` with phony goals like `make hmac ota` (each picks its `sdkconfig.*`),
  composing with the profile. Document in README.
- [ ] **Gate OTA chars behind `CONFIG_APP_BLE_OTA`** (default y) — `ota_ctrl`/`ota_data` are always
  compiled in unlike the other optional chars. Wrap the chars + skip `ota_init()` when off.
- [ ] **CLI `ui` misses `power_on_policy` changes** — TUI subscribes to `ports` notify only; add a
  `CHR_POLICY` subscription + re-render.
- [ ] **Rename CLI `make run` → `make status`** (it scans + prints state).
- [ ] **Rename per-port policy "Inherit" → "System"** (HASS label at least) — `PORT_POLICY_OPTIONS` in
  `const.py`; wire value unchanged. Align CLI too.
- [x] **HASS load mode — settled on read-initial + notify-changes.** Load reads the value (reliable on
  the always-bonded link), then subscribes for live changes; `LOAD_VIA_READ` toggle removed. Reads are
  safe here (bonding build is bonded once connected; open build is plaintext) — *except* the lost-bond
  case below. The held link drops after `DISCONNECT_DELAY` (30 s) idle and the subscription dies with it
  — status stays fresh via adverts, policy via the 300 s re-poll.
- [ ] **Guard the HASS read against a lost bond (strip factory-reset).** Read-initial is safe only while
  the bond holds. If the strip is factory-reset its bond vanishes, but HASS still believes it's bonded, so
  an encrypted read on the now-unbonded link **hangs BlueZ** (#21). Detect the mismatch — advert mode-byte
  says bonded but the link isn't encrypted/bonded — and skip the read (re-bond via the window)
  instead of wedging; cancel any in-flight read before unbond.
- [ ] **Reevaluate HASS log levels** (currently off) — `DEBUG` noisy-only, `INFO` trace, `WARN`/`ERROR`
  by severity, per `firmware/CLAUDE.md`.
- [ ] **Extract power-on-policy logic** out of `switch.py`/`select.py` into `power_on_policy.py` (HA
  mandates those filenames — leave them thin shims).
- [ ] **RPA (resolvable private address) support — not implemented.** iOS/Android/BlueZ-privacy
  centrals rotate RPAs; the strip can't resolve them, so a bonded RPA central looks like a stranger on
  reconnect (fresh SMP, no LTK match). The dev Mac connects **public**, so this was never exercised —
  don't infer RPA behaviour from it. To add (bonded build): request/store the peer IRK
  (`BLE_SM_PAIR_KEY_DIST_ID` in `sm_their_key_dist`, persisted in the bond store) and enable controller
  resolution (`ble_hs_pvcy_set_resolve_enabled(1)` in `on_sync`; `restore_irks()` already loads stored
  IRKs into the resolving list). Own address stays public, so the HASS public bond is unaffected.
  **Prereq** for the bonded-only accept-list — whitelisting an RPA central needs resolution first.
  **Test (no Apple-side knob forces a Mac to RPA):** a Linux/BlueZ adapter with `btmgmt privacy on`
  (forceable rotation, scriptable, headless) or an iPhone via nRF Connect; the open `logs` notify is the
  oracle — a resolved reconnect shows `enc_change … bonded=1` with NO `pairing … status=0`.
- [ ] **Verify bond-per-controller roaming.** Re-bond near each adapter/proxy; confirm each then works.
- [ ] **Adverts-off live check.** With `CONFIG_APP_ADV_STATUS_BYTE=n`, HASS+CLI subscribe to `CHR_PORTS`
  notify. Verify on hardware.
- [ ] **Watchdog** — reboot the firmware if it stops responding.
- [ ] **10 kΩ relay pull-downs** — boot-flicker mod; doc'd in HARDWARE.md.
