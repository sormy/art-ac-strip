# art-ac-strip TODO

Order: **stabilize the wire contract → split into three repos → refine docs.** Rest is backlog.

Status markers: `[ ]` open · `[x]` done & verified (or no hardware needed) · `[?]` **done + unit-tested,
awaiting hardware/e2e confirmation** (each carries a **Confirm** note) · `[~]` partially done.

A bench run of the `e2e/` suite closes most `[?]` items, but **not all**. The 2026-07-07 3-mode green run
(open/hmac/bonded) marked the **Covered** items below `[x]`; the map still records which test closes which:

- **Covered** by `e2e/test_regression.py` (+ `test_bonded.py`, `test_lifecycle.py`) — a clean run closes:
  `enc_change`-terminate & window-survives-reconnect (`test_window_survives_a_returning_bonded_client`,
  `test_reconnect_restores_does_not_repair`), NVS-churn (`test_reconnect_does_not_rewrite_unchanged_cccd`),
  track-on-first-sight / notify-silently-dead (`test_notify_alive_after_reconnect`), bonds-persist
  (`test_new_bond_increments_from_zero`), log-framing (`test_log_stream_is_clean_lines`), and LED-priority
  — breathe survives a mid-window connect (`test_window_survives_a_returning_bonded_client`) + factory-arm
  slow-blink outranks a held link (`test_factory_arm_blinks_slow_while_connected`).
- **Partial** — bonds-persist covers new-bond 0→1 but not the pool-overflow eviction (needs 7 bonded
  peers — can't force from one host).
- **No e2e** — stale-armed-LED-at-press-start (repro needs a factory-arm *without* the reset, which a
  timed hold can't produce); the **OTA** pusher (manual: real image + 2nd adapter); **HASS**
  idle-disconnect (needs a HASS instance — the suite is bleak-direct).

## e2e gaps (found during the 3-mode validation, 2026-07-05)

- [~] **No mode runs from a guaranteed-clean bond slate — clean-slate DONE 2026-07-07, `bonds=0` assert
  pending.** `_clean_slate` (conftest `pytest_sessionstart`) now factory-resets the strip and clears any
  host bond before every run, so no run false-passes on leftover state (validated across the 3-mode run).
  Residual: it doesn't yet *assert* the strip booted `bonds=0` (read the debug char) — a failed reset
  would surface only via later test failures, not loudly at session start.
- [ ] **open/hmac never assert "the strip refuses to bond".** The strip is SM-configured (pairable) in
  *all* modes, yet no open/hmac test checks that a client cannot form a bond (`bonds` stays 0 even if a
  central tries to pair). So a security regression that let an open/hmac strip bond would pass unnoticed
  — exactly the hole that hid the macOS pairing behaviour. Add a test per non-bonded mode.
- [x] **Bonded workflow leaks into non-bonded modes via the fixtures — DONE 2026-07-07.** The bond-state
  helpers are now mode-aware: `ensure_unpaired` and `_clean_slate` call `hostbt.forget` only when a host
  bond can exist (`if _bonded` / `mode == "bonded"` / a stale-bond connect failure), and `has_bond` isn't
  reached in open/hmac. Confirmed by the 3-mode green run: open and hmac touched no macOS UI.
- [x] **hmac reboot test hit the 30 s FAST timeout despite `@slow` — AUDITED 2026-07-07, wiring is
  correct.** `pytest_collection_modifyitems` gives any `@slow`/`@destructive` test with no explicit
  `@timeout` the 120 s `SLOW_TIMEOUT_S`; there's no global `timeout` config to override the marker, and
  `test_key_persists_and_counter_resyncs_across_reboot` (`@slow @destructive`) now completes well under
  cap (boot-delay 0 + 0.5 s settle). No wiring defect remains.
- [ ] **Rework test markers/names into a simpler taxonomy.** The current set (smoke/main/extended/
  regression/bonded/hmac/open/destructive/slow/pairing_poison/window) is sprawling. Collapse to a small
  set — e.g. `basic` (control/state/policy), `auth` (bond/hmac/enroll/window), `misc` — plus the mode
  gates. Fewer, clearer buckets.
- [ ] **Per-characteristic coverage: a read/write/notify test for every char, incl. `debug`.** Today
  chars are exercised incidentally. Add a systematic test per characteristic covering each supported
  operation (read / write / notify) in each mode, and explicit tests for the `debug` char itself (state
  read/notify, button/reboot injection) — it's the oracle for everything else yet isn't tested directly.

## macOS pairing dialog in hmac mode — RCA + fix (2026-07-05)

- [x] **hmac mode returned `INSUFFICIENT_AUTHEN` (0x05) for a wrong key / shut enroll window — FIXED +
  hardware-verified.** 0x05 is a *link-security* code: per the ATT spec a central that gets it
  authenticates then retries, so macOS/BlueZ open the pairing dialog and the write hangs (~12 s, proven
  with a wrong-key probe on the bench). But hmac never bonds — it authenticates by HMAC. Fix: a bad tag →
  new `AUTH_FAILED` (0x80, ATT application-error range 0x80–0x9F — centrals never pair on it); a shut
  enroll window → `WRITE_REQ_REJECTED` (0xFC). Bonded mode keeps 0x05 (there the pair *is* the intent).
  Coordinated across firmware (`ble_proto.h`, `ble.c`), `docs/BLE.md`, cli (`_is_auth_refusal` recognises
  0x80 → `NotAuthorized`, skips the counter-resync), hass README, and the e2e comments. Verified: the
  wrong-key write now rejects in 0.06 s with no dialog.
- [ ] **Fold bond-state detection into an auth-error probe.** Mode/bond detection could lean on the codes
  above: a control-char read that comes back with an auth-related ATT error ⇒ the strip is bonded and we
  are not bonded to it; a clean read ⇒ open/hmac. Simpler than the current per-char probing. **Caveat:**
  on a *bonded* strip that read returns 0x05, which makes macOS/BlueZ pair (or hang — BlueZ #21), so the
  probe is only clean where the stack surfaces 0x05 as an error rather than acting on it. Evaluate per
  platform before folding; the hmac side (0x80) is always clean.
- [ ] **hass: map `AUTH_FAILED` (0x80) → `ConfigEntryAuthFailed` (reauth prompt).** Today hass raises
  reauth only for the *no-key* case (`device._signed`); a *wrong* key just surfaces a raw `BleakError`
  after `MAX_ATTEMPTS` retries. Recognise the 0x80 rejection on a signed write and route it to the
  existing reauth flow, so a bad key prompts for the right one instead of failing opaquely.
- [ ] **Host-test the hmac ATT-code mapping.** `unwrap_signed`'s AUTH_FAILED/REJECTED mapping is only
  exercised on hardware — the host test build (`tests/stubs/sdkconfig.h`) is bonded-only, so
  `CONFIG_APP_BLE_HMAC_AUTH` paths never compile in unit tests. Add an hmac-config host target (or a
  second build) so the wrong-key → 0x80 and enroll-window-closed → 0xFC returns are unit-covered.

## e2e runtime — where the ~7 min goes, and how to ~halve it (measured 2026-07-06)

Bonded run, 34 tests: 399s pytest + ~21s session clean-slate (~7 min). `pytest --durations=0`: setup
126s (connects + pairing + destructive factory-resets), call 273s. Buckets as a share of the ~420s wall
clock; fixes highest-impact first. #1–#4 project ~420s → ~180s (~55% cut), no coverage lost — each is a
test-build knob or a faster path to the same state. Don't sum the percentages: #1/#2/#4 all touch
reboots and overlap; the ~180s already nets it out.

Buckets: factory-reset+forget in destructive setups & clean-slate ~31%; reboot-and-wait persistence
tests ~27%; `test_window_times_out` waiting out the full window ~15%; per-test connects + regression
reconnects + real button-gesture holds ~27%.

- [x] **Fast debug factory-reset — DONE 2026-07-06, measured ~6% (26s), not the estimated ~21%.** A
  `factory` command on the debug char wipes NVS + reboots at once; `_clean_slate`/`factory_reset()`/the
  destructive fixtures use it, while the two gesture-asserting tests (`test_factory_arm_blinks_slow`,
  `test_factory_reset_forgets_bonds`) keep the real 10.5s hold. Setups dropped `test_new_bond` 36→27s,
  `test_window_shuts` 23→17s, `test_unbonded_read` 19→10s (34 passed, hardware-verified). The estimate was
  high: the old button-hold *overlapped* the reboot settle (not additive), and two resets keep the slow
  path on purpose. **Must defer the wipe off the host task** — a first cut that called
  `config_factory_reset()` (→`nvs_flash_erase`) synchronously in the GATT callback wedged the strip (USB
  *and* BLE dropped, needed a physical replug); a 50 ms `esp_timer` one-shot runs it on the esp_timer
  task, like a button hold runs on the button task. Full payoff needs #2: each fast reset is still 8s, 5s
  of which is the boot delay.
- [x] **`CONFIG_APP_BOOT_DELAY_MS=0` — DONE 2026-07-06, measured ~17% (62–68s), beat the ~12% estimate.**
  Set in the shared debug profile (not a separate overlay — simplest, reversible with one line; a dev
  raises it back to 5000 to catch boot logs). On its own it saves nothing — the tests slept a fixed 8s
  after each reboot regardless — so the payoff came from also cutting the settle to `REBOOT_SETTLE_S`
  (one named constant, replacing the scattered `sleep(8/9/14)`; 2.0, later hardened to 0.5 once `connect()`'s
  re-advertise scan proved to be the real readiness wait); `connect()`'s retries absorb variance.
  The WDT-init stays off (JTAG halts, not the boot delay, are its standing reason now). 34 passed, no
  connect-timeout flakes at 2s.
- [x] **Pairing window default 60 → 30 s — DONE 2026-07-06, ~30s off (62 → 32s on `test_window_times_out`).**
  Cut the real product default, not a test-only override — so the test measures shipped behaviour, and a
  shorter window is also a smaller Just-Works opening (a security plus). 30s clears the bonded pairing
  automation (needs ~8s) comfortably. `sdkconfig` untouched; the change is the Kconfig default + the docs
  that cited 60s + the test's own 90 → 45s timeout. 10s (the min) would save more but risks the pairing UI.
- [x] **Poll-for-ready instead of fixed post-reboot sleeps — DONE 2026-07-06/07.** The 8–14 s worst-case
  `asyncio.sleep()`s collapsed into one `REBOOT_SETTLE_S = 0.5` (a small margin over the fast `factory`
  reboot's 50 ms defer); `connect()` then blocks until the strip is reachable again, so it *is* the
  reconnect-until-ready wait — no separate loop needed. `test_replay_delivers_since_boot` was profiled: the
  cost is a real replay-disconnect bug (own item above), not padding.
- [ ] **(Held — design tension) Per-test fresh connect (~27%, the bucket left after the above).** ~34
  connects + regression reconnects. README says function-scoped is deliberate (it tests connection
  races), so only pure read/control tests (control, policy round-trip, smoke) could safely share a link.
  Revisit only if sub-3-min still isn't enough.

Wiring note: the Makefile takes one `EXTRA_SDKCFG`; composing `sdkconfig.e2e` with a per-mode overlay
(open/hmac) needs a semicolon list or a second knob.

## `logs` replay disconnects the link on a fresh boot (found 2026-07-06 via profiling)

- [ ] **The since-boot backlog `replay()` drops the link on the first post-reboot connect.** Reproduced:
  reconnect + `start_notify(logs)` both succeed, then the replay write (`\x00` to `CHR_LOGS`) →
  `BleakError: disconnected`. `test_replay_delivers_since_boot` survives only on its 2nd attempt, costing
  ~30s (its whole 37s call time) — the single biggest reducible item in the run, and pre-existing (46s at
  the original baseline). Likely the full debug-level boot backlog (up to the 32 KB ring) floods notifies
  faster than mbufs free → the firmware's notify path fails and the link drops (matches the known
  `notify: mbuf alloc failed`). Fix in firmware: pace the replay drain (yield between chunks / respect
  buffer availability) or cap the replayed volume; the harness retry then becomes unnecessary. Fixing it
  both reclaims ~30s and hardens the `logs` feature.

## Bugs to check (live hardware)

- [ ] **Rapid connect/cancel from the harness triggers a connect hang — trigger is the test; deeper
  root not isolated (2026-07-04).** The e2e retry loop bounds a slow connect with `wait_for`, cancelling
  it mid-flight — an abnormal rapid connect+abort pattern no real client produces. After ~8 of these the
  next connect hangs in service discovery and times out. Serial shows the strip **accepting every connect
  and disconnecting cleanly** (`conn_handle=N connected … disconnected reason=0x13 (0/5 slots used)`), so
  it's not slot saturation — but `notify: mbuf alloc failed` fires on the aborted connects, so the
  firmware's mbuf/GATT responsiveness under abort is a suspect. **Fix the trigger first (harness):** don't
  cancel connects mid-flight — a slow connect should tear down cleanly, not spawn an abort. If hangs
  persist, dig into the firmware mbuf/GATT-under-abort path with serial.
- [x] **`logs` char — since-boot backlog now delivered via control-point replay (2026-07-04).** The
  backlog was lost because the on-subscribe push lands before the OS arms the notify handler. Fix: the
  `logs` char is writable; a client subscribes, then writes to replay the backlog. CLI `logs` and the e2e
  `LogSink` do this; `test_logs.py::test_replay_delivers_since_boot` verifies it on hardware — with NimBLE
  logging intact (an earlier NimBLE-to-WARN "storm fix" was unverified and unnecessary; reverted).

- [x] **Connection LED green tracks the open link — FIXED (connect-status tracking) + CONFIRMED on HASS
  2026-07-04.** Root was the untracked-conn bug: the old `connect.status == 0` gate dropped links BlueZ
  reports with a non-zero Read-Remote-Features status (0x1A on a live link), so `connection_count()`
  stayed 0 and the LED never went SOLID. Fixed by trusting `ble_gap_conn_find` (`ble.c:776` →
  `store_connection` → `refresh_led`); `led_set_connected(connection_count() > 0)` is purely link-driven,
  refreshed on connect + disconnect. **Confirmed:** green shows while a HASS link is held and disappears
  the moment it closes.
- [x] **Notify-only client lights the connection LED — FIXED (same root).** The LED path is
  `led_set_connected(connection_count() > 0)` with no write activity in it, refreshed on CONNECT (once the
  conn is tracked via `conn_find`) and DISCONNECT — so any open link lights it, writes or not. Resolved by
  the same connect-status tracking as the green-LED item above; link-driven by construction.
- [x] **Pairing/factory-reset LED now outranks the connection — single owner + real priority.** Root was
  two uncoordinated writers: ble.c's `update_connection_led` and direct `led_set_pattern` pokes in app.c,
  so any connect re-derived to `LED_SOLID` and clobbered the breathe/armed feedback (no cross-cutting
  priority existed). Fixed by extracting the indicator into `led.c`: semantic setters
  (`led_set_fault/ota/pairing/connected/armed`), one priority chain (fault > armed-factory > armed-pairing
  > OTA > pairing > connected > off), `led_set_pattern` made private. ble.c forwards flags (`refresh_led`);
  app.c sets `led_set_armed`. Resolver is unit-tested (priority order + armed-survives-connect + pairing/
  factory/OTA scenarios); `fake_led` mirrors it so `test_ble` stays end-to-end. **Confirmed via e2e
  2026-07-07** (3-mode green): breathe survives a mid-window connect
  (`test_window_survives_a_returning_bonded_client`) and factory-arm slow-blink outranks a held link
  (`test_factory_arm_blinks_slow_while_connected`).
- [?] **Stale armed-LED bled into the next hold's first ~2 s (looked like a factory-reset warning).**
  `s_armed` was a latch cleared only on release-to-pair or reboot — nothing disarmed it at press-start, so
  a prior factory-arm (or a hold whose release wasn't delivered) left `LED_ARM_FACTORY` (slow blink)
  showing during the first ~2 s of the next pairing hold, until it crossed the threshold and flipped to
  breathe. Fix: `button_sm` emits `BTN_PRESS_START` on the debounced press edge; `app.c` clears the armed
  indicator on it, so every hold starts clean. Unit-tested (`test_button_sm` + `test_button`). **Confirm
  on hardware:** a pairing hold right after a factory-arm/abort shows no slow blink in the first 2 s —
  steady → breathe at 2 s.
- [x] **LED breathe starts from full-on, not off — FIXED (2026-07-04).** Seed the breathe phase at its
  peak on entry (`s_tick = BREATHE_HALF_TICKS`) so a switch from SOLID eases down instead of flashing to
  black; unit-tested (`test_breathe_starts_full_and_eases_down`). Original:
  (pairing window opens / armed-pairing) from `LED_SOLID` (connected), the breathe begins at
  brightness 0 (`breathe_brightness(s_tick=0)=0`), so the LED jumps on → instant-off → ramp-up — an
  unnatural flash. Seed the phase at its peak on the switch into breathe (e.g. `s_tick = BREATHE_HALF_TICKS`
  when `s_applied` becomes `LED_BREATHE`) so it eases *down* from full-on instead.
- [?] **Notify load on BlueZ/HASS — resolved by contract change; awaiting hardware confirm.** RCA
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
  shut it, terminate an out-of-window pair; `enc_change` is now log-only. **Confirmed via e2e 2026-07-07**
  (3-mode green): a reconnect with the window CLOSED connects + controls and restores without re-pairing
  (`test_reconnect_restores_does_not_repair`, `test_window_survives_a_returning_bonded_client`).
- [x] **HASS read-fallback if the initial notify push is dropped — MOOT (superseded 2026-07-04).** The
  notify-load contract change already made HASS **read** the initial value and use notify for changes
  only, so there's no initial-notify-push to wait on or drop — this defense-in-depth is now the default
  path.
- [x] **RPA reconnect — the retracted "fix" was later built properly; CONFIRMED on iOS.** The original
  claim (a stray `ble_hs_pvcy_set_resolve_enabled(1)` in `on_sync`) was rightly retracted — it resolved
  nothing, and the dev Mac connects **public** (`type 0`), so Mac testing never exercised RPA at all. RPA
  was then built for real — `KEY_DIST_ID` both directions + `resolve_enabled(1)` at sync (`ble.c:963`,
  `1082-83`) — and confirmed on iOS: nRF Connect (2026-07-03) and a **native bonded iPhone reconnecting
  without a re-pair** (2026-07-04). The definitive signal is a reconnect after an RPA rotation logging
  `enc_change bonded=1` with no fresh pairing. Caveat kept: a bonded **public** Mac re-pairing on
  reconnect is NOT an RPA problem — re-diagnose from the connect logs.
- [x] **FIXED + hardware-verified 2026-07-05: a fresh pair did NOT close the window (stayed breathing).**
  Root cause (by evidence, not the earlier guess): the `store_write` wrapper was **not installed at runtime**.
  `ble_hs_pvcy`'s startup privacy setup calls `ble_store_config_init()` (gated on `BT_NIMBLE_STATIC_TO_DYNAMIC=y`,
  a default-y *memory* option, not address privacy), which re-registers the default `store_write_cb` *after*
  `ble_init` wrapped it — dropping our wrapper. So `s_bond_persisted` was never set, `enc_change` logged
  `(restored)` on a genuine new bond, and the window only closed on the 60s timeout. Proof: serial showed
  0× our `descriptor persisted` log while the default `NIMBLE_NVS` handler ran. Fix: (1) window-close moved to
  the `ENC_CHANGE` handler gated on `fresh` (mainstream — persist runs before enc_event in `ble_sm_process_result`);
  (2) the wrapper is (re)installed in `on_sync`, after the privacy clobber, and the store lifecycle lives there
  once (no more double `ble_store_config_init`). Verified on hardware: `enc_change … (new bond)` →
  `enrollment window closed (new bond)`, LED stops. Regression-guarded by `test_sync_reinstalls_store_wrapper`.
- [x] **Pairing window no longer closes on a bonded reconnect — only a NEW bond closes it.** Root: a
  bonded peer re-pairing fires `REPEAT_PAIRING` (delete-peer + RETRY inside the window) → `PARING_COMPLETE
  status=0` → `close_pairing_window`, so an open window shut on any re-pair (LED jumped breathe→solid on a
  bonded `make ui`). Fix: `REPEAT_PAIRING` stamps `s_repair_conn`; `PARING_COMPLETE` closes the window only
  when the conn is NOT that re-pair (a genuinely new arrival). Unit-tested
  (`test_repeat_pairing_keeps_window_open`); **confirmed via e2e 2026-07-07** (3-mode green): a returning
  bonded client keeps the window breathing (`test_window_survives_a_returning_bonded_client`).
- [x] **Why does a bonded peer re-pair on every reconnect instead of restoring? — CONFIRMED restores, no
  re-pair.** Update 2026-07-04: the leading fix below (distribute `KEY_DIST_ID`) has
  since landed with the RPA work (`ble.c:1082-83`, both directions). **Confirmed via e2e 2026-07-07**
  (3-mode green): a bonded reconnect restores rather than re-pairs (`test_reconnect_restores_does_not_repair`).
  Original:
  `REPEAT_PAIRING` fires
  only when the peer sends a fresh **SMP Pairing Request** and a bond already exists — so the **Mac is
  re-pairing**, not encrypting with its stored LTK (a clean restore is `ENC_CHANGE bonded=1`, no SMP). It's
  central-driven; the strip can't force a restore. Leading, actionable hypothesis: we distribute **EncKey
  only** (`sm_*_key_dist = BLE_SM_PAIR_KEY_DIST_ENC`, `ble.c:891`) — no **Identity (IRK + identity addr)**,
  so the central may not record a reusable bond and re-pairs. That's the **same `KEY_DIST_ID` the RPA item
  needs**, so it likely fixes both. **Disambiguate:** reconnect from a non-Mac central (nRF Connect / BlueZ)
  — restores cleanly ⇒ macOS/CLI quirk, our keys are fine; also re-pairs ⇒ our side, add `KEY_DIST_ID`.
  Highest-value next step (unblocks RPA too). See the RPA-support backlog item.
- [x] **NVS write churn on the bond partition — FIXED (2026-07-03) with same-value dedup.** `store_write`
  wrapper now reads the stored entry first (via the raw `store_read_cb` — `ble_store_write()` holds
  `ble_hs_lock` around the wrapper, so `ble_store_read()` would deadlock) and skips byte-identical
  CCCD/CSFC persists; sec/IRK always write (fresh keys are never identical, keeps the window-close
  sound). Suppresses both halves of the backend's delete+rewrite sync. Unit-tested (identical
  CCCD/CSFC skipped, changed CCCD writes, sec never deduped). **Confirmed via e2e 2026-07-07** (3-mode
  green): a bonded reconnect rewrites no unchanged CCCD (`test_reconnect_does_not_rewrite_unchanged_cccd`);
  a multi-reconnect churn budget is still open (item below). Original analysis: Two sources, both real writes (the `D nvs:`/`NIMBLE_NVS`
  flood itself is debug-log-only — release is `LOG_MAXIMUM_LEVEL_INFO`, strips it). (1) `CONFIG_BT_NIMBLE_
  NVS_PERSIST=y` persists each bonded peer's **CCCD on every subscribe** (`cccd_sec_N` blob write) — benign
  at normal connect rates, but multiplies under a churning link. (2) The **re-pair-on-reconnect** above
  deletes + recreates the bond each reconnect → repeated `nimble_bond` rewrites. Fixing #2 removes the
  bigger source. Levers if it still matters: a custom store-write filter that no-ops CCCD persists while
  keeping bond persists (clients re-subscribe anyway in the read-initial+subscribe contract). **Don't** set
  `NVS_PERSIST=n` — that also drops the bonds (LTK/IRK). **Update (2026-07-03, re-pair fixed): NOT
  cosmetic — fix it.** Source #2 is gone; the remaining source is NimBLE **delete+re-persisting IDENTICAL
  CCCD + CSFC (obj_type 8, Client Supported Features) values on every bonded reconnect** (no same-value
  dedup). Wear math: ~9 NVS entries/reconnect; 24 KB partition = 6 pages, live data pins most of them so
  GC concentrates on ~2 free pages → ~25 yr at today's ~12 reconnects/hr, but **~2.5 yr at the 10×
  cadence the eager-subscribe design implies, and months under a bonded reconnect loop**. Writes scale
  with reconnects on a reconnect-heavy design = structural flaw. **Fix: same-value dedup in our
  `store_write` wrapper** — `ble_store_read` the current entry, skip byte-identical writes (also
  suppresses the paired delete, both live inside the wrapped cb). Keeps first-time/changed persists and
  GATT-mandated bonded-CCCD persistence (Core v3.G.3.3.3.3). Rejected alternative: not persisting
  CCCD/CSFC at all (3 lines, but spec-violating and breaks non-resubscribing clients across reboot).
- [ ] **e2e: assert no excessive NVS churn.** `test_reconnect_does_not_rewrite_unchanged_cccd` covers a
  single unchanged-CCCD reconnect; generalise it to a churn budget — subscribe to `logs`, drive N
  reconnects (and a subscribe/read-initial cycle), count `NIMBLE_NVS: Persisting`/`Deleting` lines, and
  fail if writes-per-reconnect exceeds a small constant. The `logs` char already streams the backend's
  persist lines, so it's the oracle. Guards the dedup (and any future store change) against wear regressions.
- [x] **FIXED (2026-07-03): track-on-first-sight.** `set_subscription` now tracks a not-yet-seen conn
  itself when `ble_gap_conn_find` confirms it's live (and `store_connection` is idempotent, so the
  late CONNECT re-uses the slot without clearing the subscription); a handle `conn_find` rejects is
  still dropped. Unit-tested (`test_subscribe_before_connect_still_notifies`); **confirmed via e2e
  2026-07-07** (3-mode green): change-notifies flow after a bonded reconnect
  (`test_notify_alive_after_reconnect`). This also fixes the
  logs-dead-until-reconnect symptom and the review finding below. Original analysis:
  SUBSCRIBE (the persisted-CCCD restore) — and even the SMP/`enc_change` events — are processed *before* the
  CONNECT handler tracked the connection in `s_conns`, so the subscription is dropped and `conn_handle=N
  connected …` logs late. A dropped subscription = no `ports` notifications on a restored link. Fix:
  track the conn on the CONNECT event before any later event can reference it, or tolerate a not-yet-tracked
  subscribe (queue it pending). Reproduces on every bonded Mac reconnect; capture the CONNECT/SUBSCRIBE/
  `enc_change` order in `on_gap_event`.
- [x] **Bonds don't persist — new bond gone after disconnect (2026-07-03 incident, concurrent logs-watcher
  + bonded client).** Source-verified mechanism: we never set
  `ble_hs_cfg.store_status_cb`, and NimBLE leaves it NULL — so on a store-pool overflow
  `ble_store_status()` returns `BLE_HS_ENOTSUP` (`ble_store.c:121`) and the **persist fails silently**:
  the pairing completes live (encrypted, `bonded=1`) but no keys reach NVS → the bond evaporates on
  disconnect. Pools: sec = `MAX_BONDS` 6 (likely full of stale test bonds — the strip only deletes a
  peer on in-window REPEAT_PAIRING or factory reset), CCCD = `BT_NIMBLE_MAX_CCCDS` 8 — and the incident
  log shows the CCCD pool at its last slot (`Empty NVS index found = 7`); 3 notify chars (debug) ×
  3 bonded peers = 9 > 8. (For contrast: the NimBLE examples install `ble_store_util_status_rr`, which
  on CCCD overflow **unpairs the oldest peer** (`ble_store_util.c:427-429`) — we do NOT, so no silent
  eviction; our failure mode is the silent non-persist.) The "unbonded logs connection" may actually
  have been bonded (NVS persisted its CCCD, which NimBLE does only for bonded peers) — it consumes pool
  slots like any other. **Fixed (2026-07-03):** (1) `store_write` wrapper W-logs any failed persist —
  the silent failure is now loud; (2) boot logs `bonds N/6`; (3) `BT_NIMBLE_MAX_CCCDS=24` (4 CCCDs/peer:
  ports+policy+logs+GATT-svc-changed × 6 bonds; was 8); (4) full-pool policy via our `store_status_cb`:
  sec overflow **evicts the oldest bond** (chosen over hard-reject for consistency with the hmac table's
  `EVICT_OLDEST=y` rolling allow-list, and safe — new bonds only persist in-window, so eviction is
  button-gated), CCCD overflow drops just the descriptor, never a bond (unlike NimBLE's stock
  `status_rr`, which trades a whole bond for a CCCD slot). Unit-tested: failed persist keeps the window
  open; sec overflow → `unpair_oldest`; CCCD overflow → no eviction. **Confirmed via e2e 2026-07-07**
  (3-mode green): a new in-window bond survives disconnect (`test_new_bond_increments_from_zero`, 0→1).
  Still unconfirmed on hardware (can't force from one host): the 7th-bond-evicts-oldest pool-overflow path.
- [x] **FIXED (2026-07-03), and it was four bugs. Confirmed via e2e 2026-07-07** (3-mode green):
  clean log framing (`test_log_stream_is_clean_lines`) + live notifies after reconnect
  (`test_notify_alive_after_reconnect`). (1) logs-dead-until-reconnect = the restored-CCCD
  SUBSCRIBE race above (`has_subscriber` stayed false → drain never activated) — fixed by
  track-on-first-sight. (2) a truncated long line emitted its NUL terminator and lost its newline
  (`log_hook` stored `sizeof line` bytes incl. the NUL) — now clamps to `CHUNK_MAX-1` and forces a
  trailing `\n`. (3) the drain cut chunks at a flat 180 B mid-line — now cuts at the last newline in
  the window (an unbroken over-long run still forwards whole). (4) `flush_backlog`/overrun rewound
  the cursor to a byte offset mid-line → replay opened with a garbage partial line — now resyncs to
  the next line start (best-effort, one chunk). CLI was already byte-faithful (`print(line, end="")`).
  Unit-tested (3 new cases in `test_debug_log`, 1 in `test_ble`). Original analysis:
  nothing prints until a reconnect — suspect the drain task / `debug_log_set_active` not picking up the
  first subscribe (race between the SUBSCRIBE event and the drain enabling); (2) sometimes extra blank
  lines appear — suspect newline framing in the `esp_log` hook or per-notify chunking. Investigate
  `debug_log.c` (queue drain + per-line framing) and the `logs` subscribe path in `ble.c`. **RCA
  lead (2):** the ring is byte-oriented and `debug_log_drain_step` chunks at a fixed 180 B ignoring
  `\n`, so one notify can carry a partial line + the head of the next; and a line ≥ 180 B is
  `vsnprintf`-truncated with the terminating NUL landing inside the emitted bytes → a stray NUL in
  the stream. Frame on line boundaries (or strip trailing NUL) to fix the blank-line artifacts.

## BLE review findings (2026-07-01)

Audit of the bonding/BLE stack against the NimBLE state machine. Verdict: the bonding model is
correct (bond-gated read/write/notify, one bond per window, restore never re-opens the window,
window-close driven by the `sec` persist which precedes `enc_change` in `ble_sm.c:1121→1126`).
The items below are the gaps found, most-severe first.

- [x] **(Bug, FIXED 2026-07-03 via track-on-first-sight; confirmed via e2e 2026-07-07,
  `test_notify_alive_after_reconnect`, 3-mode green.)
  Notify silently dead on a bonded reconnect.** Same root as the `W subscribe for
  unknown handle` item above: the restored-CCCD SUBSCRIBE is processed before CONNECT tracks the
  conn in `s_conns` (and/or before the link re-encrypts, so `peer_is_bonded` is briefly false), so
  `set_subscription` drops it. Because the client's CCCD is already set it never re-subscribes →
  live `ports`/`policy` change-notifies never reach that peer for the whole session (read-first
  masks only the *initial* value, not later changes). Fix with the subscribe-ordering race above.
- [x] **(Bug, `open+hmac-cmd` only) Stack-overflow risk on the NimBLE host task — FIXED 2026-07-04.** The
  `ota_data` write path held two fixed ~½ KB buffers *simultaneously* on the 4 KB host stack —
  `ota_data_access` `buf[512+overhead]` and, via `UNWRAP`→`auth_check`, `msg[512+8]` — plus mbedtls
  HMAC state, frames deep in NimBLE's ATT server. Both moved to `static` (ATT callbacks are serialized
  on the host task, so one shared scratch buffer each is safe), dropping ~1 KB of stack pressure; the
  `buf` move also helps the `bonded` build. Host tests pass. **Confirm headroom:** `uxTaskGetStackHighWaterMark`
  on a bench `open+hmac-cmd` OTA.
- [x] **(BUILT 2026-07-04 to the BLE.md spec — see the backlog item.) `debug` char specced but
  unbuilt.** `docs/BLE.md` fully documents slot `0A`
  + `CONFIG_APP_BLE_DEBUG` (notify state line + write-to-drive), but neither the characteristic nor
  the Kconfig exists yet. Build it (see "Debug stub characteristic" in the backlog) or mark the doc
  section as planned so a client reading `BLE.md` doesn't expect slot `0A`.
- [ ] **(Minor) Window globals — mostly mis-diagnosed; a lock is the wrong fix.** Re-analysed 2026-07-04:
  - `s_bond_persisted` is NOT a cross-task race — both its writer (`store_write`) and reader
    (`enc_change`) run on the NimBLE host task, so they're already serialized. It's per-pairing state
    ("did *this* pairing write a sec entry?") conflated into one global; two pairings overlapping in
    one window mislabel the `enc_change new bond/restored` **log line** (cosmetic; the window shuts on
    the first persist, so overlap is already narrow). Correct fix = **per-connection**, not a mutex.
    Wrinkle: `store_write` gets `val->sec.peer_addr` but no conn_handle and runs under `ble_hs_lock`,
    so it can't `ble_gap_conn_find` there (deadlock) — per-conn means stashing each peer's identity
    addr in the `s_conns` slot at connect and matching our own array. Real plumbing for a log label;
    deferred.
  - `s_pairing_open` IS genuinely device-global and cross-task (button opens, host/timer close). Benign
    (single-word writes atomic; `close_pairing_window` idempotent). Strict multi-core rigor here is an
    atomic/barrier question, not per-conn. `sm_bonding` is NimBLE's own `ble_hs_cfg.sm_bonding`.
- [x] **(Not an issue, confirmed 2026-07-04) `logs` exposes peer MACs + lifecycle to unbonded peers —
  by design, debug-only.** The `logs` char is gated behind `CONFIG_APP_BLE_LOGS` (off in release), so
  a shipped strip has no `logs` characteristic at all — nothing leaks. In a debug build the open stream
  is the deliberate diagnostic (watch the pairing handshake without bonding). No action.
- [x] **(FIXED 2026-07-04) `auth.c: already_have()` now uses `const_time_eq`, not `memcmp`.** Enrollment leaked
  per-byte timing when comparing a new secret against stored ones — negligible (window-gated, and an
  attacker would already need the secret), but inconsistent with the constant-time tag check right
  below it. Align for uniformity.
- [x] **(FIXED 2026-07-04) counter reserve overflow saturated.** `commit_counter()` now caps the floor at
  `UINT64_MAX` instead of wrapping; unit-tested (`test_counter_reserve_saturates_near_max`). Original:
  `s_counter + COUNTER_RESERVE`; a signed command with `counter` near `UINT64_MAX` wraps the floor to
  a tiny value, then rejects legit writes as replay. Needs a valid secret (an already-trusted client),
  so not a real attack — one `if (s_counter > UINT64_MAX - COUNTER_RESERVE)` guard closes it.
- [x] **(FIXED 2026-07-04) `config.c` mutable state now mutex-guarded (core-count-agnostic).** `config_set_policies`
  (host task, from a BLE `power_on_policy` write) `memcpy`s into `s_policies` while `commit_if_dirty`
  (ports-commit task) and `config_get_policies` read it — a non-atomic 6–16 B array read that can
  tear. Each byte stays individually valid (0–3) and it self-heals on the next commit cycle, so it's
  benign, but it's the one place missing the cross-task discipline `ports.c` applies to the mask (its
  `s_mux`). A small lock or an atomic snapshot would align it. `s_last_state`/`s_system_policy` are
  fine (single-writer or scalar).
- [ ] **(Code org) Decompose the 1144-line `ble.c` monolith** into `ble_conn` / `ble_pairing` /
  `ble_bond_conn` / `ble_hmac_cmd` (absorbs `auth.{c,h}`) behind a `ble_auth.h` build-mode seam, leaving
  `ble.c` as thin BLE wiring. Detailed plan, steps, and the seam design in
  [BLE_REFACTOR.md](BLE_REFACTOR.md).
- [x] **(By design, not a bug) Just Works = first-pairer-wins in the window.** No MITM protection:
  whoever completes pairing first during the open window wins the bond, incl. an attacker who
  connects during your 30 s. Fundamental to a no-display device; the short button-gated window is
  the mitigation. No action — recorded so it isn't re-discovered as a bug.

## 1. Stabilize the firmware contract (default 6 outlets, protocol ceiling 255)

Freeze the wire shape. Nothing's published, so break it freely now. The default build is 6 outlets
(direct GPIO); the wire scales to 255 (`port_count` is a u8), state carried as a `ceil(N/8)`-byte
little-endian mask that clients size off `info`. The DC-strip fork keeps its own contract in an isolated
encode/decode layer. `BLE.md` is canonical.

      info            (read)              [version=1] [port_count 1–255]
      power_on_policy (read/write/notify) [system_policy] [per_port: ceil(N/4) B, 2-bit packed]
      ports           (read/notify/write) ceil(N/8) status bitmask + control (op|index|value)

- [x] **`info` char** (slot `d05e0008`): `[version=1][port_count]`, read first post-bond.
- [x] **`defaults` → `power_on_policy`** (UUID `d05e0003`): `[system_policy][per_port ceil(N/4) B]`.
- [x] **Bit-pack per-port policy** 2 bits/port, LSB-first; decode reads only N fields. Round-trip test.
- [x] **Rename "default" → policy** across firmware/CLI/HASS/`BLE.md`; follow-system = Inherit.
- [x] **`ports` status → `ceil(N/8)` bitmask** LE; control write stays `op|a|b` (`ALL_MASK` carries the
  `ceil(N/8)`-byte mask).
- [x] **Widen mask `uint8_t`→`uint16_t`** (NVS last-state u16, schema 2→3); `PORTS_COUNT` → Kconfig
  `APP_PORTS_COUNT` (range 1 16, default 6).
- [x] **`pins.h` sized to N** — `_Static_assert` rejects `PORTS_COUNT` past the wired pins.
- [x] **Advert status always fits** (≤2 B at 16); `CONFIG_APP_ADV_STATUS_BYTE` stays a privacy toggle.
- [x] **CLI + HASS decoders** unpack 2-bit policies + size status off `PORTS_COUNT`/`port_count` in one
  layer. HASS now reads `info` at setup and sizes entities to the count (persisted on the entry); a
  reflash to a different count needs a reconfigure to resize.
- [x] **Forward-compat — shipped past 16 via byte arrays + auto-discovery (2026-07-04).** `port_mask_t`
  is a `ceil(N/8)`-byte array (protocol ceiling 255, `_Static_assert`-gated); status and the per-op
  command frame are sized to it, clients auto-size off `port_count`, and adverts auto-drop status past
  16 (budget). `info` stayed version 1 — clients read the count, so nothing to bump. Remaining is
  firmware-only: a GPIO-expander driver to physically drive >16 (protocol and clients are already
  universal).

## 2. Split the monorepo — CANCELLED 2026-07-04: keeping the monorepo

Decided against the split. The primary driver (VSCode Python-vs-C autocomplete scoping) is solved by the
committed multi-root workspace; HACS is a *distribution* problem handled by a generated `-hass` mirror
(`hass/scripts/publish-mirror.sh`, ready), not a dev split — symlinks don't work
([HACS #3832](https://github.com/hacs/integration/issues/3832): the GitHub API serves a symlink as a text
file of its target). And splitting before the wire contract freezes would 3× every cross-cutting change
(the `open+hmac`→`open+hmac-cmd` rename was one atomic commit; three repos = three coordinated PRs). What
this section produced that we keep: the workspace, the mirror script, and the CLI-independent OTA pusher;
the rest was pure split-machinery and is dropped.

- [x] **(CANCELLED — keeping the monorepo) Split into `art-ac-strip` / `-cli` / `-hass`.** HACS is served
  instead by a generated mirror — `hass/scripts/publish-mirror.sh` subtree-splits `hass/` to
  [`sormy/art-ac-strip-hass`](https://github.com/sormy/art-ac-strip-hass) root (pure git, no `gh`); its HACS
  config lands correctly there (`hacs.json` `content_in_root:false` + `manifest.json` docs/issues → the
  monorepo; the two `hass/README` links absolutized so they don't 404). Nothing else needs its own repo.
- [x] **Per-repo `.vscode/` — DONE 2026-07-04 via a multi-root workspace (no split).**
  `art-ac-strip.code-workspace` lists firmware/cli/hass/e2e as roots; firmware keeps its C/C++ tooling in
  `firmware/.vscode/`, each Python project pins its own `.venv` in its `.vscode/settings.json`. The old
  repo-root `.vscode/` (one CLI-only interpreter for the whole tree) is gone — that mixed config was the
  autocomplete problem.
- [x] **(CANCELLED — no split) Repoint GitHub links.** All links stay on the monorepo `sormy/art-ac-strip`;
  the HA `manifest.json` already points there (docs/issues), which is also correct for the mirror.
- [?] **Standalone OTA pusher in the firmware repo (2026-07-04).** `firmware/tools/ota.py` — a
  self-contained PEP 723 script (`uv run --script`, inline `bleak` dep, no pyproject/venv, zero CLI
  import) driving BEGIN/DATA/END/REBOOT with the same 10× retry + open+hmac-cmd signing + reboot-confirm
  as the CLI. `make ota` now calls it (`ADDRESS=`, `KEY=`); the `../cli` dependency is gone. Kept
  non-assertive (its job is to write, not police the contract): it signs only when the strip speaks
  hmac (exposes the counter char) AND a key is supplied (`KEY=` or a gitignored `firmware/.ota-key`) —
  the counter probe picks the write format (bare vs signed), never a refusal, so a stray key can't
  wrap writes to an open/bonded strip. Best-effort enrolls the key first so a strip in pairing mode
  (fresh/factory-reset hmac) comes up over the air. API
  verified against bleak 3.0.2. **Confirm on hardware:** a bench `make ota` completes end to end, and
  an in-pairing-mode hmac strip enrolls + flashes.
- [ ] **Tag releases from the monorepo** — CLI to PyPI (from `cli/`), OTA images (from `firmware/`), and
  HACS via the mirror + a GitHub Release at `manifest.json`'s version. No per-repo split needed.

## 3. Refine docs — CANCELLED 2026-07-04 (split-predicated; moot in the monorepo)

- [x] **(Moot — monorepo) Distribute `docs/`** — stays central at the repo root (its own workspace root);
  nothing to distribute.
- [x] **(Moot — monorepo) Split `README.md`** — already effectively done: each sub-project has its own
  README, with the root `README.md` as the front door. The one front page that mattered (the HACS mirror's
  `hass/README`) is handled — main-repo pointer + absolutized links.
- [x] **(Moot — monorepo) Distribute logos** — one root `logo.png` serves the main README; the HA
  integration ships its own brand in `hass/custom_components/art_ac_strip/brand/` (HA 2026.3+ `brand/`
  folder, icon+logo from the same 512×512 logo), which travels into the HACS mirror automatically.

## Backlog (after the wrap-up)

- [?] **OTA unreliable — primary fix (fix 1) SHIPPED, awaiting hardware confirm.** Root cause found
  (source read, 2026-07-01); fix 1 below (`OTA_WITH_SEQUENTIAL_WRITES`) landed 2026-07-03 and is
  unit-tested — fixes 2–4 are conditional (only if drops persist on the bench). All flash I/O runs
  **synchronously on the NimBLE host task**, and
  `ota_begin()` passes the client's `total_size` to `esp_ota_begin()`, which does a **single blocking
  erase of the whole image region up front** (`esp_ota_ops.c:191-199` →
  `esp_partition_erase_range(0, ALIGN_UP(size, 4K))`). A ~1–1.5 MB image = hundreds of 4 KB sector
  erases (tens of ms each) → **seconds** of the host task stuck in flash. With **no
  `CONFIG_SPI_FLASH_AUTO_SUSPEND`**, that erase can't yield to the BLE controller ISR, so the radio
  misses connection events on EVERY link → all connections exceed the 4 s supervision timeout
  (`ble.c:37`) and drop; the OTA link drops too → client re-`BEGIN`s → another giant erase → loops.
  Profile-independent (repros with PM off in debug), so this — **not** light sleep (release-only,
  secondary) — is the real cause. **Fixes, in order of value:**
  1. **DONE (2026-07-03): `esp_ota_begin(s_part, OTA_WITH_SEQUENTIAL_WRITES, &h)`** instead of
     `total_size` — skips the upfront erase; IDF erases per-sector on demand during the (already
     in-order) writes (`esp_ota_ops.c:316-325`), turning one multi-second stall into many ~tens-of-ms
     ones (well under the 4 s supervision timeout). `ota_sm_begin(total_size, part->size)` still does
     the size check. Unit-tested (`test_begin_erases_incrementally`). **Confirm on hardware:** OTA
     completes without reconnects and a second held connection survives the flash.
  2. **`CONFIG_SPI_FLASH_AUTO_SUSPEND=y` — NOT a config flip on this board (checked 2026-07-03).**
     IDF's Winbond suspend allowlist contains ONLY `0xEF4017` (W25Q64) — the XIAO's W25Q32 is
     `0xEF4016`, so the capability flag never sets and the feature silently no-ops (while costing
     IRAM). The silicon supports suspend (75h/7Ah); Espressif just hasn't qualified it
     (`spi_flash_chip_winbond.c:179-186`). If fix 1 alone doesn't fully settle it: (a) read the boot
     log's detected flash chip id first (clone boards may carry a different, possibly qualified chip);
     (b) if it's really 0xEF4016, a custom chip driver via `SPI_FLASH_OVERRIDE_CHIP_DRIVER_LIST`
     (our component, not a toolchain patch) can whitelist it — at own risk, Espressif didn't qualify it.
  3. **Move flash writes off the host task** into a dedicated OTA writer task (ATT callback enqueues +
     returns fast; task drains to `esp_ota_write`) — keeps the host responsive to other links' ATT
     during the stream. Do after 1+2 if drops persist.
  4. Cheap insurance: bump `SUPERVISION_TO_MS` (4 s → 6–8 s) for the transfer; confirm the CLI pusher
     uses write-**with**-response so the ATT ack paces the stream to flash speed. Capture an
     OTA-with-`logs` trace before/after.
- [x] **BLE log streaming (`CONFIG_APP_BLE_LOGS`) — done.** `debug_log.c`: `esp_log` hook → drop-on-full
  queue → low-prio drain task notifies the `logs` char (slot `d05e0009`); hook never touches NimBLE
  (deadlock). Idle with no subscriber, debug-only. `art-ac-strip logs`; unit-tested (`test_debug_log.c`,
  8 cases).
- [x] **OTA both profiles — done.** `make ota` follows the profile like `flash` (`release ota` for
  release).
- [x] **Debug stub characteristic — BUILT (2026-07-04) to the BLE.md spec.** Slot `0A`,
  `CONFIG_APP_BLE_DEBUG` (on in debug profile; verified absent from the release BINARY via strings).
  Notify = state line `led=… window=… bonds=N conns=N`, pushed on subscribe (deferred-initial path)
  and on every change: `refresh_led` hook for conns/window/ota/fault + a new `led_set_observer`
  (led.c fires on resolved-pattern change) for button-task armed transitions; deduped against the
  last-sent line so blink frames stay silent. Write = `button <1..60000 ms>` → `button_inject_hold`
  (real debounce + gesture SM over real time) or `reboot`; anything else `WRITE_REQ_REJECTED`.
  Open/unbonded by design. 10 new unit tests (ble/button/led). **Next:** the integration suite that
  consumes it (backlog item below). Original spec:
  simulate a button press (open the pairing window) + report LED state over notify. Lets the integration
  suite drive button-gated paths. Compile out of release.
- [~] **End-to-end integration test suite — HARDWARE-VALIDATED 2026-07-07 (`e2e/`).** pytest over BLE,
  debug char (slot 0A) as the oracle; harness + fixtures + mode gating; every run starts from a
  factory-reset clean slate. Runs **green on hardware across all three firmware modes** (open 24 / hmac 33
  / bonded 34, ×3 each), optimized ~7→4.5 min. macOS pairing is fully unattended (`make bond`/`unbond`
  drive System Settings + the pair dialog), and hmac control tests sign transparently, so no suite is
  `skip`-blocked on macOS. `docs/E2E.md` split into automated-vs-manual. Independent of the CLI — its own
  `wire.py` re-implements the BLE.md contract (black-box second implementation). **Remaining:** (1) a
  Linux/BlueZ Just-Works agent so the same pair-a-fresh-client tests run unattended in CI (macOS already
  does); (2) the two-connection OTA test (real image + a second adapter/proxy — still manual).
- [ ] **`make bond`/`make unbond` should target only the strip at `STRIP_ADDR`, not any `art-ac-strip-*`.**
  Today unbond forgets *every* `art-ac-strip-*` row and the pair accepter presses Return on *any*
  `BluetoothUIServer` dialog. The strip name embeds its address — `art-ac-strip-<mac[3..5]>` (last three
  MAC bytes, see `device_id.c`) — so: Linux, match the exact name derived from the MAC; macOS, resolve the
  advertised name for the CoreBluetooth UUID via a scan and match/guard on that specific name (the forget
  row *and* the pair-dialog title both carry it). Prevents touching a second strip or a stranger's dialog.
- [ ] **macOS pair accepter presses Return without focusing the dialog → the keystroke can land in
  whatever window is active (types Enter into the user's editor/terminal).** `_MAC_CLICK` sends `key code
  36`; the BluetoothUIServer alert is only *sometimes* the key window, so a mis-timed press leaks. Can't
  `set frontmost` it (its AX is frozen while the modal is up — that was the whole hang saga). Options: a
  pure-HID mouse click at the Connect button's screen coords (needs coords + Quartz/cliclick), or activate
  the dialog via a non-AX path (`activate` Apple Event / `open -b com.apple.BluetoothUIServer`) before the
  Return. Check whether `forget-strip` (which uses real button `click`s, not keystrokes) has the same leak.
- [ ] **(Low priority) `open+hmac-conn` — connection-level (session) auth to lean the read/write protocol.**
  Naming: today's per-command mode is **`open+hmac-cmd`** (renamed 2026-07-04 across docs/strings/comments +
  `sdkconfig.openhmac-cmd`) and this session-auth mode will be **`open+hmac-conn`** — same `open+hmac-`
  family (plaintext link + enrolled-secret table), split by what's authenticated (each command vs the
  connection). The internal short `"hmac"` detection string stayed (it's a valid-identifier code + a pytest
  marker); THIS CR extends detection to tell `-conn` apart. Goal: authenticate **once per connection** via a
  challenge-response handshake, then trust the
  connection for its lifetime, so `ports`/`policy`/`ota_*` writes go back to **bare bytes** (no
  per-message `counter(8)‖tag(16)` wrap) and OTA chunks lose the +24 B/chunk overhead — "all the
  fuckery in one place." Reuse the `enroll` window + secret table as-is (shared secret, roams across
  adapters). Handshake: client reads a per-connection nonce (fresh `esp_random`, kept per
  `conn_handle`), writes `HMAC(secret, nonce)`, firmware flags the conn authenticated; gate writes
  (decide on reads) behind that flag in the existing `s_conns` table.
  **Fits the proxy topology (assumption holds):** app-layer auth is transparent to the ESPHome BT
  proxy (it just forwards GATT ops — unlike bonding, which needs the proxy to pair and can't roam),
  and HA always establishes a fresh connection it can auth on.
  **Concerns to handle:**
  - **Security downgrade vs hmac — ACCEPTED residual, just document it.** Session auth authenticates
    only the handshake, so the residual attack is live connection-INJECTION (ride an authed session).
    Decision (2026-07-02): **accepted** — injection needs specialist RF gear + proximity + connection-
    following + exact anchor timing, for a low payoff (flip an outlet); and session auth still closes
    the EASY vectors hmac protected against — drive-by connect (needs the handshake secret) and replay
    (fresh nonce/conn). Plaintext means an injected packet needs no valid MIC → a timing/RF problem,
    not crypto, but still specialist. Don't gold-plate; record it as the known residual in `SECURITY.md`.
  - **Hand-rolled session protocol — details are the risk.** Fresh unpredictable nonce/conn,
    constant-time compare, per-conn auth flag, and an **auth TIMEOUT that drops unauthed conns** (else
    a peer squats a connection slot = DoS). CLI **and** HASS must **re-auth on EVERY (re)connect** (HA
    drops the link after ~30 s idle) — never cache `authenticated=True` across reconnects.
  - **Complexity relocated, not removed.** Wins: kills the persisted replay counter (NVS churn + the
    post-reboot resync dance both gone), shrinks the write path, drops `unwrap_signed`/`auth_check`
    from the hot path, speeds OTA. Cost: per-connection session state + handshake + client re-auth.
  - **Scope:** replaces the `open+hmac-cmd` mode only; keep `bonded` for the encrypted use case. Update
    `BLE.md` (drop the signed-write/counter sections, add the handshake) + `SECURITY.md` threat table.
  - **Open decision:** keep reads open (state is public/advertised → passive scanning still works) vs
    gate reads behind auth too (uniform, but HA must connect+auth just to read).
- [ ] **Security modes as make-modifiers (`open`/`hmac`/`bonding`) + README.** Replace
  `make flash EXTRA_SDKCFG=…` with phony goals like `make hmac ota` (each picks its `sdkconfig.*`),
  composing with the profile. Document in README.
- [x] **Gate OTA chars behind `CONFIG_APP_BLE_OTA` (default y) — DONE 2026-07-04.** Wrapped the UUIDs,
  access callbacks, and GATT entries. NOT skipping `ota_init()` (the TODO's original suggestion) —
  rollback is enabled (`sdkconfig.defaults:17`), so its `mark_app_valid_cancel_rollback()` + version
  cache must run regardless of serving these chars, else an OTA'd image rolls back. OFF path
  syntax-checked clean.
- [x] **CLI `ui` misses `power_on_policy` changes — DONE 2026-07-04.** Added `subscribe_policy` to
  `ble_client` and wired it into the TUI: an external policy change now updates the local policy in
  place and re-renders. Unit-tested (decode+forward, bad-payload swallow).
- [x] **Rename CLI `make run` → `make status` — DONE 2026-07-04** (Makefile target + README).
- [x] **Rename per-port policy "Inherit" → "System" — DONE 2026-07-04.** HASS `PORT_POLICY_OPTIONS`
  label + CLI keyword/TUI label + help/tests. Wire value 3 and the internal `INHERIT` enum / BLE.md
  spec name unchanged (protocol identity); only the user-facing label changed.
- [ ] **CLI + OTA-pusher multi-device selection + RSSI.** When a scan finds more than one strip: in a
  non-interactive shell (no TTY) fail with a clear message to pick one by `--address` instead of
  blocking on `input()`; interactively, list them with RSSI and let the user choose. Add `rssi` to
  `ble_client.Found` (from `adv.rssi`) and show it in the picker. The standalone firmware OTA pusher
  (`firmware/tools/…`, PEP 723) does its own scan/select and needs the same treatment.
- [x] **HASS load mode — settled on read-initial + notify-changes.** Load reads the value (reliable on
  the always-bonded link), then subscribes for live changes; `LOAD_VIA_READ` toggle removed. Reads are
  safe here (bonding build is bonded once connected; open build is plaintext) — *except* the lost-bond
  case below. The held link drops after `DISCONNECT_DELAY` (30 s) idle and the subscription dies with it
  — status stays fresh via adverts, policy via the 300 s re-poll.
- [?] **HASS held link never idle-disconnected — root cause found (live-traced 2026-07-02) and fixed;
  confirm on HASS.** Symptom: the BLE link stayed connected for 20+ min (supposed to drop after 30 s
  idle). RCA, instrumented on the live host: HA **de-dups identical adverts** (`habluetooth/manager.py:847`
  — an advert whose mfg/service/name data is unchanged returns without dispatching callbacks), so the
  integration's advert callback fires only on *state change*. `_poll_status` misread "no callback in
  10 s" as "adverts missing" and pulled over a connection every 10 s; each pull reset the 30 s idle
  timer → link pinned forever on any stable strip. **The fallback was legit; the *detector* was wrong**
  — it couldn't distinguish "state unchanged" from "adverts gone". (Retracted along the way, all
  disproven by measurement: CSR8510-can't-scan-while-connected — it can, verified with a forced scan;
  connection-suppresses-advert-delivery — adverts stayed absent when disconnected too.) **Fix
  implemented:** `advert_count` freshness → `advert_has_status` (None = no advert yet / True / False);
  `_poll_status` holds a notify subscription only when adverts genuinely carry no status
  (`ADV_STATUS_BYTE=n` build), waits otherwise. Lifecycle logging added: connect/disconnect at INFO,
  idle-timer arm, raw `advert rx`, status/policy transitions. Unit-tested (89 pass). **Confirm on HASS:**
  link drops ~30 s after the last op; a flip from another client still lands instantly via the changed
  advert; `advert rx` lines appear on every state change.
- [x] **HASS: eager-subscribe on connect ("free train") — DONE 2026-07-04.** Any connection (command or
  poll) now pulls + subscribes the otherwise-polled state — power-on policy always, port status for
  advert-less builds — via `_refresh_polled_state(client)` called from `_execute` after a successful op,
  so an external change lands the moment HA next touches the strip (e.g. a switch toggle), not at the
  ≤300 s poll tick. Raw client reads/`start_notify` (not `async_load_*` — that would deadlock on the held
  `_operation_lock`), only on a fresh link (subscriptions persist while held, so a reused link does no
  extra I/O). Poll loops stay the idle-gap fallback; 89 tests + 95% gate hold. Original design (2026-07-03):
  (1) whenever a link exists (command, poll), subscribe status + policy on
  it → other-client changes land instantly while it's held; the link lifecycle stays owned by the 30 s
  idle timer (notify does NOT pin it). (2) With no link and no adverts, pull on the existing cadences
  (policy 300 s; status only in `ADV_STATUS_BYTE=n` builds, where the pull cadence correctly keeps the
  link held). Gap it closes: today subscriptions are established only at poll ticks, so a *write*-opened
  link carries no subscriptions and other-client changes are missed exactly while connected (policy up
  to 300 s stale). Implementation: subscribe after `_ensure_connected` on the RAW client
  (`read_gatt_char` + `start_notify` direct, or a post-connect task) — calling `async_load_*` from
  inside `_execute`'s connect path deadlocks on `_operation_lock`. **Prereq now met (2026-07-04):** the
  CCCD/bond-pool fix shipped (same-value dedup + `MAX_CCCDS=24` + `store_status_cb` eviction), so this is
  unblocked — the every-reconnect CCCD write no longer churns NVS or risks the silent bond-persist loss.
- [ ] **HASS: auto-heal a stale BlueZ bond — observed live as a reconnect STORM (2026-07-03).** When the
  strip loses its side of the bond (factory reset; or pre-fix silent non-persist + reboot) while BlueZ
  keeps LTK + Trusted, BlueZ auto-connects on every advert, encryption fails, link drops
  `reason=0x05` (auth failure; strip logs `enc_change failed status=7` ENOTCONN as the drop races SM) —
  ~3 connects/sec, forever, with no plugin involvement (Trusted = BlueZ-autonomous). Manual fix:
  `bluetoothctl remove <MAC>` + re-pair in-window. Auto-heal: detect the auth-fail loop (N
  `enc_change`/connect failures in a row, or HA's connect errors), then `remove_bond()` (the `RemoveDevice`
  D-Bus call, in `pairing_agent.py`) and raise an HA repair/reauth issue prompting a re-pair via the button
  window. Folds in the read-guard below (same stale-bond state; that item's BlueZ #21 hang is the other
  half — advert says bonded + link won't encrypt); `RemoveDevice` is the shared heal primitive.
- [ ] **Guard the HASS read against a lost bond (strip factory-reset) — root cause is BlueZ #21, unfixed.**
  Read-initial is safe only while the bond holds. If the strip is factory-reset its bond vanishes, but
  BlueZ still holds the LTK + Trusted, so an encrypted **read _or subscribe_** (a CCCD `WriteValue`)
  triggers [BlueZ #21](https://github.com/bluez/bluez/issues/21): the op needs auth → stale LTK rejected →
  pairing fallback → strip rejects (window shut) → bluetoothd **retries the op every ~1.2 s forever** and
  the D-Bus call **never returns** (no success, no error), wedging the `_operation_lock`
  (`org.bluez.Error.InProgress` on every later op). #21 is **unfixed** (opened 2020 on 5.54, closed
  not-planned/stale), and its title is *ReadValue AND WriteValue* — so subscribe-only can't dodge it (a
  subscribe is a CCCD `WriteValue`). Fix is entirely client-side:
  1. **Timeout every bond-gated op** (`asyncio.wait_for`) so a #21 hang becomes a caught error, not an
     indefinite wedge — never issue a read/subscribe without one.
  2. **On timeout/auth-fail: `Disconnect` then `RemoveDevice`** (= `remove_bond()` in `pairing_agent.py`;
     bleak-retry-connector exposes the same as `clear_cache()`/`close_stale_connections_by_address`) — the
     disconnect aborts the stuck ATT op via channel teardown, `RemoveDevice` clears BlueZ's stale LTK so
     the next connect re-pairs clean instead of re-looping.
  3. **Detect early to avoid triggering it:** advert mode-byte says bonded but the link won't encrypt / the
     read times out → skip the read, `RemoveDevice` + raise a reauth/repair issue (re-pair via the window).
     Cancel any in-flight read before unbond.
- [x] **HASS logging — descriptive + level-correct, DONE 2026-07-04.** Every action logs, traceable at
  INFO: setup/unload/remove, connect/disconnect, switch on/off, policy changes, bond, enroll, and each
  config-flow entry (discovery/manual/reconfigure/reauth) + outcome. WARNING for expected-recoverable
  (retry-exhausted, bond/detect/enroll failed, poll outage); DEBUG for noisy low-level (advert rx,
  state transitions, connecting, per-attempt retries, wire bytes). `switch.py`/`select.py` had zero logs
  — added. No secrets logged. 89 tests pass, coverage gate (95%) holds.
- [ ] **Extract power-on-policy logic** out of `switch.py`/`select.py` into `power_on_policy.py` (HA
  mandates those filenames — leave them thin shims).
- [x] **RPA (resolvable private address) support — implemented, CONFIRMED on iOS (2026-07-03): nRF
  Connect bonds and reconnects via a rotating RPA.** Shipped as described below (`KEY_DIST_ID` both
  directions + `ble_hs_pvcy_set_resolve_enabled(1)` at sync; own address stays public). Original
  analysis kept for reference: iOS/Android/BlueZ-privacy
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
- [ ] **BLE Long Range (LE Coded PHY) — enable if supported and the range beats the trade-offs.** The
  C3 supports Coded PHY (BLE 5.0) and the LL feature is already on
  (`CONFIG_BT_NIMBLE_LL_CFG_FEAT_LE_CODED_PHY`, default y). The gate is **advertising**: long-range
  discovery needs **extended advertising** (`CONFIG_BT_NIMBLE_EXT_ADV`, default **n**) on the Coded
  PHY — legacy advert PDUs are 1M-only. So this is a real refactor, not a flag flip: move the adv path
  from legacy `ble_gap_adv_*` (`set_primary_adv_fields`/`start_advertising`) to the extended
  `ble_gap_ext_adv_configure`/`_set_data`/`_start` APIs with primary/secondary PHY = Coded, and set the
  connection PHY preference (`ble_gap_set_prefered_default_le_phy` with `BLE_GAP_LE_PHY_CODED_MASK`).
  **Weigh first:** (1) many centrals — older phones, some HA/ESPHome/BlueZ proxies — don't do
  extended/Coded scanning, so a Coded-only advert is *undiscoverable* to them; keep a **legacy 1M
  instance too** (dual ext-adv instances, `BT_NIMBLE_MAX_EXT_ADV_INSTANCES≥2`) or accept reduced reach.
  (2) Coded PHY is low-throughput (S=8 ≈ 125 kbps) — do NOT run OTA on it; negotiate back to 1M/2M for
  the transfer. (3) the 31-byte legacy advert budget in `BLE.md` no longer applies to the ext-adv
  instance. Decide whether the range is worth losing passive-scanner compatibility before building it.
- [x] **Watchdog** — reboot the firmware if it stops responding. Release enables `CONFIG_ESP_TASK_WDT_PANIC`
  so the (already-running) task WDT reboots on a hung task instead of only logging. Catches idle-task
  CPU starvation, not a task blocked on a lock — a health-fed WDT would be the follow-up for that.
- [ ] **10 kΩ relay pull-downs** — boot-flicker mod; doc'd in HARDWARE.md.
