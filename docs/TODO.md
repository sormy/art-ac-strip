# art-ac-strip TODO

Open work by area; the history lives in git. `[ ]` open · `[?]` done, needs a hardware check.

## e2e

- [ ] **open and hmac builds: assert a pair attempt is refused.** `test_open` checks `bonds == 0` but never
  tries to pair; hmac checks nothing. Add a pair attempt per non-bonded mode.
- [ ] **Assert the clean slate.** `_clean_slate` factory-resets at session start but doesn't check the
  strip came back with `bonds=0`; a failed reset surfaces only as later failures.
- [ ] **Don't cancel connects mid-flight.** `harness.connect` bounds `client.connect()` with `wait_for`;
  after ~8 aborted connects the next one hangs in discovery (`notify: mbuf alloc failed` on the aborts).
  Let a slow connect finish and tear down; if hangs persist, trace the firmware's GATT-under-abort path.
- [ ] **NVS churn budget.** Generalise `test_reconnect_does_not_rewrite_unchanged_cccd`: N reconnects and
  subscribe cycles, count `NIMBLE_NVS: Persisting`/`Deleting` in `logs`, fail above a small constant.
- [ ] **Per-characteristic coverage**: read/write/notify per characteristic per mode, and the `debug`
  characteristic itself (button/reboot injection), which today is only the oracle.
- [ ] **The macOS pair accepter presses Return blind.** `_MAC_CLICK` sends `key code 36` to whatever is
  key; when the Bluetooth alert isn't, Enter lands in the user's window, and it accepts any strip's
  dialog. Click the alert's Connect button by HID coordinates, or activate it first, and match its
  title to the bench strip's name (the forget already does).
- [ ] **The past-release upgrade test.** Flash the oldest supported release over USB (the release
  assets; until then `cda7229`, ESP-IDF v6.0.1, the in-use strip), OTA the current image with the current
  `cli/` over each transport, smoke-test. A USB flash writes a fresh bootloader, so an old bootloader
  under a new app is never run today.
- [ ] **The `logs` replay retry.** `test_replay_delivers_since_boot` retries because the replay used to
  drop the link; the drain now waits for pool room (`logs_have_pool_room`). Check whether the retry still
  fires; drop it if not, else pace the replay harder.
- [ ] **Fewer markers.** smoke/main/extended/regression/destructive/slow/window/… → a few buckets
  (`basic`, `auth`, `misc`) plus the mode gates.

## Firmware

- [ ] **Decompose `ble.c` (1228 lines)** into `ble_conn` and `ble_bond`, leaving the GATT table, adverts,
  and GAP dispatch. Plan in the [appendix](#appendix-blec-decomposition).
- [ ] **Migrate the config schema instead of wiping it.** `config_init` erases the namespace (policies,
  name, last state) when `SCHEMA_VERSION` changes, so such an OTA loses the user's settings.
- [ ] **Host-test the BLE hmac paths.** `test_ble` builds bonded only, so `unwrap_signed`'s wrong-key →
  0x80 and window-shut → 0xFC never compile in unit tests. Add an hmac `test_ble` target, as
  `test_rest_hmac` does for Wi-Fi.
- [ ] **Drop the push-on-subscribe for `ports`/`policy`?** Clients read the initial value instead
  (BLE.md); `notify_initial`/`defer_initial` remain for them. Keep it for `debug`, whose state line
  relies on it.
- [ ] **(Low) BLE Long Range (Coded PHY).** Needs extended advertising (`CONFIG_BT_NIMBLE_EXT_ADV`, off)
  plus a legacy 1M advert kept for scanners without Coded support, and OTA back on 1M/2M. Worth it only
  if the range beats losing passive-scanner compatibility.
- [ ] **(Low) `open+hmac-conn`.** Authenticate once per connection (nonce challenge over the enroll
  table) so writes and OTA chunks go unsigned and the persisted counter goes. Accepted residual: live
  injection into an authed link (document in SECURITY.md). Needs a per-conn auth flag, an auth timeout
  that drops squatters, and re-auth on every reconnect in CLI and HA. Open: gate reads too?

## CLI

- [ ] **Picking among several strips.** Non-interactive, `_pick_address` fails with "invalid selection"
  on EOF: say to pass `-a`, as `firmware/tools/ota.py` does. Interactive, show RSSI (add it to
  `ble_client.Found`).

## Home Assistant

- [ ] **A wrong hmac key → reauth.** Only a missing key raises `ConfigEntryAuthFailed`; a strip refusing
  the key (ATT 0x80) surfaces as a `BleakError` after `MAX_ATTEMPTS`. Route 0x80 to reauth.
- [ ] **Heal a stale BlueZ bond at runtime.** When the strip loses its bond (factory reset) BlueZ keeps
  the LTK + Trusted and reconnects ~3×/s forever, each failing encryption. Op timeouts already turn the
  BlueZ #21 hang into errors; still missing: detect N encryption failures in a row, `remove_bond()`, and
  raise a repair issue asking for a re-pair in the window.

- [ ] **Set up a Wi-Fi-only build without the CLI.** With no BLE, its first join runs over its own setup
  network, which HA can't reach; today that takes the CLI (or `curl`). A small setup page on the setup
  network would let a phone do it.

## Release

- [ ] **Monorepo releases beyond firmware** (weekly firmware releases ship from `release.yml`):
  - `ci.yml` on every push: firmware tests + coverage, every variant compiles, CLI and hass `make`;
    toolchain, ccache, and uv caches so a warm run takes minutes.
  - One version: the tag stamps `cli/pyproject.toml` (and PyPI) and the hass `manifest.json`; `ota` and
    HA show the firmware's.
  - A release in the HACS mirror at each tag (needs a fine-grained token).
  - Browser flasher: a Pages site with ESP Web Tools and per-variant manifests, refreshed per release.

## Hardware checks

- [?] **OTA**: completes without reconnects (`OTA_WITH_SEQUENTIAL_WRITES` skips the up-front erase), and a
  second held link survives. If drops persist: move flash writes to an OTA task, then raise the
  supervision timeout. `SPI_FLASH_AUTO_SUSPEND` is a no-op on the XIAO's W25Q32 (`0xEF4016` isn't in
  IDF's list).
- [?] **`make ota`** completes end to end, and enrolls + flashes an hmac strip in its pairing window.
- [?] **LED**: a pairing hold right after a factory-arm shows no slow blink in its first 2 s.
- [?] **HA notify**: a flip from another client lands while HA holds the link.
- [?] **HA idle**: the link drops ~30 s after the last op; a flip still lands via the advert.
- [?] **Wi-Fi-only builds** run with 16 RX buffers (down from 32).
- [?] **Release images** flash onto a real XIAO from the release page's commands.
- [ ] **Bond roaming**: re-bond near each adapter/proxy; each then works.
- [ ] **Adverts off** (`CONFIG_APP_ADV_STATUS_BYTE=n`): HA and the CLI follow via `ports` notify.
- [ ] **10 kΩ relay pull-downs** — the boot-flicker mod in HARDWARE.md.

## Appendix: `ble.c` decomposition

Measured 2026-12-15: 1228 lines, 60 functions, 48 `#if`s. Two pieces have already left: the pairing
window is `pairing.c` (shared with Wi-Fi), and `auth.c` signs for both radios, so it stays standalone.
Most `#if`s are feature toggles (OTA, Wi-Fi setup, debug logs and hooks), each wrapping one handler
and its table row: they stay. Only ~12 pick the auth mode, so two modules replace the old macro-seam
plan.

| Module     | Takes from `ble.c`                                                                              |
| ---------- | ----------------------------------------------------------------------------------------------- |
| `ble_conn` | the connection + subscription registry and its `portMUX`; snapshot-then-notify; the deferred initial push (`defer_initial`, `send_initials_cb`) — ~270 lines |
| `ble_bond` | bonded builds: the read/notify gate (`peer_is_bonded`), `ENC_CHANGE` / `REPEAT_PAIRING` / MIC-failure handling, the `store_write` dedup + eviction (`store_status_cb`), boot bond count; no-op inline stubs otherwise — ~150 lines |
| `ble.c`    | GATT table and access callbacks (HMAC framing stays: `unwrap_signed` and the `counter`/`enroll` handlers are ~50 lines over `auth.c`), adverts, GAP dispatch, host lifecycle, LED forwarding |

Steps, one commit each, all 11 variants building and `test_ble` green throughout:

1. **`ble_conn`** + `test_ble_conn`: store/clear idempotent, subscription tracking, snapshot. No stack
   call under the lock.
2. **`ble_bond`** + `test_ble_bond`: gate, eviction, window closes on a new bond. Moves
   `s_bond_persisted` per connection (it's global today).
3. **Measure again**: if `ble.c` is still the largest module by far, split the feature handlers (OTA,
   Wi-Fi, debug) out with their table rows; otherwise stop.

Risks: the shipped event-ordering fixes (window survives a reconnect, repeat pairing inside the window,
track on first sight, eviction) cross the new boundaries, so keep `test_ble`'s regressions and run the
bonded e2e suite on hardware after step 2.
