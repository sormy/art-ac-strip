# art-ac-strip TODO

Wrapping up. Order of operations: **stabilize the wire contract → split into three repos → refine
docs.** Everything else is backlog.

## 1. Stabilize the firmware contract

A frozen contract makes the split clean — afterward a wire change is a coordinated 3-repo PR, so lock
the shape now. `BLE.md` is canonical.

- [ ] **Rename per-port "default" → policy** (contract vocabulary). `port_default_t`/`PORT_DEFAULT_*`/
  cli `PortDefault`/hass `set_port_default` → `PortPowerOnPolicy` {Off, On, LastState, **Inherit**} +
  `SystemPowerOnPolicy` {Off, On, LastState}. Follow-system is **Inherit**, not "system default". Keep
  `CHR_DEFAULTS`/the blob; rename only the type + values across firmware/cli/hass + `BLE.md`. Zero
  wire impact.
- [ ] **Decide the port-count story.** Make the count a parameter, not the hand-carved "6" in three
  codebases (target 16–32); CLI auto-discovers it. At minimum bake the forward-compatible shape into
  the contract now even if the full 16–32 implementation lands later.
- [ ] **Add a protocol-version byte** so a mismatch across the soon-separate repos is caught at runtime.
- [ ] **Forward-compat review** — will a future 12-outlet strip curse this design? The pass you
  schedule, dread, and learn from. Do it before freezing.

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
