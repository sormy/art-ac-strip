# art-ac-strip TODO

Order: **stabilize the wire contract → split into three repos → refine docs.** Rest is backlog.

## Bugs to check (live hardware)

- [ ] **Connection LED never goes green on a HASS flip.** Firmware holds `LED_SOLID` from connect to
  disconnect, so a write's 30 s held link should show green — it doesn't, so the link is likely
  opened/closed per-write. Check `connected`/`disconnected reason=R` logs; suspect the proxy ignoring
  the idle hold.
- [ ] **Notify reliability (unconfirmed).** Earlier "dead `ports` notify" most likely came from flashing
  the wrong build (old `make clean ota` pushed *release*); a fresh-subscribe probe on the current debug
  build works (initial push + echoes). One real thing to check: the firmware clears `s_subscribed` on
  every connect, so a bonded peer that doesn't re-subscribe on reconnect may get nothing — test
  reconnect-without-resubscribe; if dead, restore from NimBLE's persisted CCCDs.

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

- [x] **Flaky OTA — resolved.** Dropping the `store_write_cb` wrapper (pairing-window rework) cleared the
  mid-flash store-write path. Reopen if it recurs.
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
- [ ] **HASS load mode: notify vs read (productionize).** Ship read only on a confirmed-bonded link
  (encrypted read on unbonded wedges BlueZ); skip if should-be-bonded-but-isn't; cancel in-flight reads
  before unbond. Expose as a real option, not the `LOAD_VIA_READ` const.
- [ ] **Reevaluate HASS log levels** (currently off) — `DEBUG` noisy-only, `INFO` trace, `WARN`/`ERROR`
  by severity, per `firmware/CLAUDE.md`.
- [ ] **Extract power-on-policy logic** out of `switch.py`/`select.py` into `power_on_policy.py` (HA
  mandates those filenames — leave them thin shims).
- [ ] **Verify bond-per-controller roaming.** Re-bond near each adapter/proxy; confirm each then works.
- [ ] **Adverts-off live check.** With `CONFIG_APP_ADV_STATUS_BYTE=n`, HASS+CLI subscribe to `CHR_PORTS`
  notify. Verify on hardware.
- [ ] **Watchdog** — reboot the firmware if it stops responding.
- [ ] **10 kΩ relay pull-downs** — boot-flicker mod; doc'd in HARDWARE.md.
