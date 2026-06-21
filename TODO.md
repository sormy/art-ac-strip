# art-ac-strip TODO

Wrapping up. Order of operations: **stabilize the wire contract → split into three repos → refine
docs.** Everything else is backlog.

## 1. Stabilize the firmware contract (target: 16 ports max)

Freeze the wire shape before the split — afterward a change is a coordinated 3-repo PR. Nothing is
published (one "first version" commit), so break the contract freely now and re-flash all three
together. 16 ports fits direct GPIO on a full-spec ESP32 (no expander — we have no code for one) and
keeps every payload inside the default MTU, so the state stays a single integer (no byte arrays). A
planned DC-strip fork has its own contract — keep the encode/decode in one isolated layer per codebase
so the fork is a small diff, not a shared wire. `BLE.md` (canonical) is updated to match.

Three characteristics, read in order:

      info            (read)              [version=1] [port_count 1–16]
      power_on_policy (read/write/notify) [system_policy] [per_port: ceil(N/4) B, 2-bit packed]
      ports           (read/notify/write) ceil(N/8) status bitmask + control (op|index|value)

- [x] **New `info` characteristic** (read-only, slot `d05e0008`): `[version(1B)=1] [port_count(1B, 1–16)]`
  — device/protocol facts, read first on connect (post-bond, so no unbonded-read wedge). Version byte
  just exists in v1; centrals skip it — validation lands only when a v2 contract diverges.
- [x] **Rename `defaults` characteristic → `power_on_policy`** (precise, not the vague `settings`); UUID
  stays (`d05e0003`). New layout `[system_policy(1B)] [per_port: ceil(N/4) B, 2 bits/port]` — version +
  port_count moved to `info`, so this is pure policy. N=16 → 5 B; N=6 → 3 B.
- [x] **Bit-pack per-port policy** — values already 0–3 (`Inherit/Off/On/LastState`) → 4/byte. Port p →
  byte 1 + p/4, bits (p%4)*2, LSB-first; decode reads only N fields (padding ignored). Parametrized
  pack/unpack round-trip test in `test_ble_proto.c`.
- [x] **Rename per-port "default" → policy** vocabulary: `PortPowerOnPolicy {Off, On, LastState,
  Inherit}` + `SystemPowerOnPolicy {Off, On, LastState}`; follow-system is **Inherit**. Done across
  firmware (`*_policies`/`*_system_policy`, Kconfig `APP_FACTORY_SYSTEM_POLICY`), CLI (`port-policy`/
  `system-policy` commands), HASS (`PowerOnPolicy`, `port-policy` unique_id), and `BLE.md`.
- [x] **`ports` status → `ceil(N/8)`-byte bitmask** (1 B for ≤8 ports, 2 B for 9–16), LE. Control write
  stays 3 B: `op | a | b`; `SET_MASK` now reads `a‖b` as a 16-bit LE mask (was a single byte).
- [x] **Widen the runtime mask `uint8_t` → `uint16_t`** — `ports_get_state()`/`ports_event_cb_t`/NVS
  last-state (now `u16`, schema bumped 2→3) stay a single integer. `PORTS_COUNT` → Kconfig
  `APP_PORTS_COUNT` (`int range 1 16`, default 6).
- [x] **`pins.h` relay map sized to N** — `RELAY_GPIO[]` is the board pin list; `_Static_assert`
  rejects `PORTS_COUNT` past the pins wired. The XIAO ESP32-C3 board wires 6.
- [x] **Advert: status always fits** (≤2 B at 16 ports), so `CONFIG_APP_ADV_STATUS_BYTE` stays a plain
  privacy on/off — no port-count gating. Name stays in the primary advert; discovery is two-stage —
  name filters the advert passively, then `CHR_PORTS` presence confirms identity on connect (the gate;
  name is the shortlist, not proof).
- [x] **Update CLI + HASS decoders** — both unpack the 2-bit policies and size the status bitmask off a
  per-codebase `PORTS_COUNT`/`port_count`, in one thin layer (`protocol.py` / hass `device.py`), so the
  DC fork swaps only that. CLI surfaces `info` (version + count) in `version`; HASS takes `port_count`
  from config (`CONF_PORT_COUNT`) and decodes bounded by the payload. Still deferred: HASS reading
  `info` to add/remove entities when N changes on a reflash (today config is the source of truth).
- [ ] **Forward-compat review** before freezing. Past 16 ⇒ GPIO expander + byte arrays + MTU
  negotiation; bump the `info` version byte then. Out of scope now.

## 2. Split the monorepo and author the three repos

- [ ] **Split into `art-ac-strip` (firmware) / `art-ac-strip-cli` / `art-ac-strip-hass`** — the `-hass`
  split needs `custom_components/` + `hacs.json` at repo root (only layout HACS accepts). One commit
  ("first version"), so each repo is `git init` + subdir contents — no `subtree split`/`filter-repo`.
- [ ] **Per-repo `.vscode/`** — split today's mixed firmware/Python config; also pick one firmware
  C/C++ language server (MS C/C++ vs clangd) and ship only that.
- [ ] **Repoint GitHub links** to `sormy/art-ac-strip`/`-cli`/`-hass`; manifest
  `documentation`/`issue_tracker` move to `-hass`.
- [ ] **Tag releases** — `-hass` `v1.0.0` (HACS), `-cli` (PyPI), `art-ac-strip` (OTA images).

## 3. Refine docs

- [ ] **Distribute `docs/`** — `art-ac-strip` is the hub and keeps the majority (`BLE.md`,
  `HARDWARE.md`, `SECURITY.md`); only repo-specific bits (E2E checklists) live with the repo that
  exercises them, or link back.
- [ ] **Split `README.md`** into a front-door per repo.
- [ ] **Distribute logos** — `logo.png` / `images/logo-*.png` into each repo.

## Backlog (after the wrap-up)

- [ ] **Fix flaky OTA.** "Retry 10 times and pray" — link drops mid-flash. Root cause still at large.
- [ ] **BLE log sink (debug builds only).** `esp_log_set_vprintf` hook → RAM ring buffer, drained over
  a read-only `debug` characteristic (OTA is BLE-only, no serial). Debug profile only. Keep it short
  and lock-light (runs in the caller's task, incl. NimBLE host); notifying *from the sink* deadlocks.
  `logs` dumps the buffer, `logs --follow` streams; drain via CLI poll or a low-prio firmware task.
- [ ] **OTA both profiles.** `make ota PROFILE=debug` to push the log-sink build over the air, then
  OTA release back — no USB. Pairs with the BLE log sink.
- [ ] **Extract power-on-policy logic out of `switch.py`/`select.py`** into `power_on_policy.py`; HA
  mandates those filenames, so leave them as thin platform shims.
- [ ] **Verify bond-per-controller "roaming."** Move the strip near each adapter / ESPHome proxy,
  re-bond — confirm any of them then works (presumed, untested).
- [ ] **Adverts-off, live check.** With `CONFIG_APP_ADV_STATUS_BYTE=n`, HASS + CLI subscribe to
  `CHR_PORTS` notify (a read on an unbonded link wedges BlueZ). Tests pass; verify on hardware.
- [ ] **Watchdog** — notice firmware stopped responding and quietly reboot it.
- [ ] **10 kΩ relay pull-downs** — the boot-flicker mod. Doc'd in HARDWARE.md; just solder it.
