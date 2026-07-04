# ble.c decomposition

Break the ~1144-line `ble.c` monolith into independently-testable modules, leaving `ble.c` as thin BLE
wiring. **Not started** — this is the agreed design, parked to execute later. Tracked in
[TODO.md](TODO.md) (the "Decompose `ble.c`" item).

## Why

`ble.c` carries ~10 responsibilities (~5× the next module): GATT access callbacks, connection registry,
subscription/notify fan-out, advertising, GAP events, the credential window, bonded gating, HMAC command
auth, LED forwarding, host lifecycle. The genuinely independent pieces — the connection registry and the
two auth mechanisms — are unit-testable only through the full `test_ble` today, and the module-independence
rule in [CLAUDE.md](../CLAUDE.md) wants the auth layers liftable into any NimBLE stack.

## Target modules

| Module | Owns |
| --- | --- |
| `ble_conn` | connection + subscription registry (+ its `portMUX`) |
| `ble_pairing` | the button-gated credential window; `app`/button opens, the compiled auth module closes |
| `ble_bond_conn` | connection-scoped auth via bonding — gate, eviction, `enc_change`/`PARING_COMPLETE` |
| `ble_hmac_cmd` | command-scoped auth via HMAC — table, verify, wire framing, `counter`/`enroll` chars (absorbs `auth.{c,h}`) |
| `ble_auth.h` | the ~6-hook seam selecting one auth mode at build time; `open` is the no-op baseline |
| `ble.c` | GATT table, advertising, GAP dispatch, host lifecycle, LED forwarding |

`_conn` vs `_cmd` encodes the auth **scope**: bonding authenticates the whole connection, HMAC each
command. That leaves the slot for a future `ble_hmac_conn` (the `open+hmac-conn` backlog mode —
connection-scoped HMAC).

## The auth seam (`ble_auth.h`)

Bonded, HMAC, and open are mutually-exclusive **build-time** modes. They plug into `ble.c` through one
small seam: `ble_auth.h` defines every hook as the open/no-op baseline, then each mode `#undef`/`#define`s
only the hooks it overrides, dispatching to its module. `ble.c`'s callbacks are written once, mode-agnostic
— `bonded`/`hmac` land on the open baseline.

```c
/* ble_auth.h — open baseline */
#define AUTH_INIT()             ((void)0)
#define AUTH_OVERHEAD           0
#define AUTH_READ_GATE(ch)      ((void)(ch))
#define AUTH_WRITE(ch,b,l,cl)   (*(cl) = (l))     /* no gate, no de-frame */
#define AUTH_ON_GAP(ev)         ((void)(ev))
#define AUTH_ADV_SETTINGS       0x00

#if   CONFIG_APP_BLE_SECURITY_BONDED              /* ble_bond_conn */
  #undef  AUTH_READ_GATE
  #define AUTH_READ_GATE(ch)  do { if (!bond_gate(ch)) return BLE_ATT_ERR_INSUFFICIENT_AUTHEN; } while (0)
  #undef  AUTH_WRITE
  #define AUTH_WRITE(ch,b,l,cl) do { AUTH_READ_GATE(ch); *(cl)=(l); } while (0)
  #undef  AUTH_ON_GAP
  #define AUTH_ON_GAP(ev)  ble_bond_conn_on_gap(ev)
  #undef  AUTH_ADV_SETTINGS
  #define AUTH_ADV_SETTINGS 0x01
#elif CONFIG_APP_BLE_SECURITY_HMAC_CMD            /* ble_hmac_cmd */
  #undef  AUTH_OVERHEAD
  #define AUTH_OVERHEAD  (8 + AUTH_TAG_LEN)
  #undef  AUTH_WRITE
  #define AUTH_WRITE(ch,b,l,cl)  do { int _rc = hmac_unwrap((b),(l),(cl)); if (_rc) return _rc; } while (0)
  #undef  AUTH_INIT
  #define AUTH_INIT()  hmac_cmd_init()
#endif
```

`ble.c`'s callbacks then read the same in every build: `AUTH_READ_GATE(ch);` … `uint8_t buf[N +
AUTH_OVERHEAD];` … `AUTH_WRITE(ch, buf, len, &cmd_len);`.

Two caveats, both real:

1. **Control-flow hooks must stay macros** — the gate early-`return`s from the caller, which a `static
   inline` can't do. Macros are thin **dispatch**; the logic lives in the module.
2. **The GATT-table extension doesn't macro cleanly** — HMAC adds the `counter`/`enroll` chars. Rather
   than a table-row macro, `ble_hmac_cmd` exports `const struct ble_gatt_chr_def *hmac_cmd_chars(size_t
   *n)` (empty for open/bonded) and `ble.c` splices it when it builds the service table.

## Steps

Safest-first. Full firmware suite (16 tests) green at each step; one commit each; all three modes compile
throughout.

**0. Baseline** — run the suite, record green + count. That's the invariant every step must hold.

**1. `ble_conn`** — connection + subscription registry.
- Move: `s_conns[]`, `s_subscribed`, `s_conn_generation`, `store`/`clear`/`count`/`set_subscription`/
  `snapshot`/`notify_subscribers` + its `portMUX`.
- Interface: `ble_conn_store`/`clear(handle)` (store idempotent), `ble_conn_count()`,
  `ble_conn_set_subscription(...)`, `ble_conn_snapshot(out, max)`, generation accessor.
- Lock discipline: keep collect-under-lock / notify-after-release — `snapshot()` returns handles under
  the mutex; the `ble_gatts_notify` fan-out runs after release. No stack call under the lock.
- Test: new `test_ble_conn` (store/clear idempotency, subscription tracking, snapshot).

**2. `ble_pairing`** — the shared button-gated credential window.
- Move: `s_pairing_open`, `s_pairing_timer`, `PAIRING_WINDOW_US`, `open`/`close`/`is_open`; fire a
  state-change callback (LED refresh / debug char).
- `app`/button opens it; the compiled auth module closes it (bond on new bond, HMAC on enroll).
- Unify the code's "enrollment window" log wording to the pairing term so the name and the logs agree.
- Test: new `test_ble_pairing` (open/close/timeout, idempotent close).

**3. `ble_bond_conn`** — connection-scoped auth via bonding (bonded builds).
- Move: `peer_is_bonded`/`REQUIRE_BONDED` gate, `store_status_cb` eviction + `store_write` (NVS dedup /
  W-log), `enc_change`/`PARING_COMPLETE`/repeat-pairing handling, boot `bonds N/6`.
- Provides `AUTH_READ_GATE`/`AUTH_WRITE`/`AUTH_ON_GAP`/`AUTH_ADV_SETTINGS`. Introduce `ble_auth.h` here,
  moving the existing `REQUIRE_BONDED` definition into the seam.
- Uses `ble_pairing` (close on bond) and `ble_conn` (per-conn identity stash — also closes the
  `s_bond_persisted` per-conn nit, TODO "Window globals").
- Test: `test_ble_bond_conn` — gate, eviction, window-close-on-bond; the `test_ble` regressions stay the
  end-to-end guardrail.

**4. `ble_hmac_cmd`** — command-scoped auth via HMAC (hmac builds); absorbs `auth.{c,h}`.
- Move: `auth.c`'s table + verify + counter, the `unwrap_signed`/`SIGNED_OVERHEAD` wire framing, and the
  `counter`/`enroll` GATT handlers + UUIDs. Delete `auth.{c,h}`.
- Provides `AUTH_WRITE` (unwrap), `AUTH_OVERHEAD`, `AUTH_INIT`, and `hmac_cmd_chars()`. Uses `ble_pairing`
  (close on enroll).
- Trade-off: it becomes NimBLE-coupled, so it lifts into any *NimBLE stack* (same bar as `ble_bond_conn`),
  not "any project." A non-BLE reuse can split the pure signer (table + verify + framing, no NimBLE) out
  later — YAGNI now, and folding deletes the separate ESP-IDF-decouple step.
- Test: fold the existing HMAC unit tests onto the module.

## What stays in `ble.c`

The cohesive BLE-peripheral wiring — GATT service table + access-callback dispatch, advertising (settings
byte via `AUTH_ADV_SETTINGS`, status mask), top-level GAP dispatch (routes to `AUTH_ON_GAP` + `ble_conn`),
host lifecycle (`on_sync`/`on_reset`/task/init, `AUTH_INIT`), LED forwarding. Merge-by-default; not
everything wants its own file.

## Risks & mitigations

- **Event-ordering invariants** (the shipped fixes — window-survives-reconnect, repeat-pairing-keeps-window
  -open, track-on-first-sight, eviction) can break when state crosses a module boundary → incremental,
  `test_ble` green each step, one module per commit.
- **Lock discipline** (no stack call under `portMUX`) must survive extraction → snapshot-then-notify
  preserved in `ble_conn`.
- **`#if` mode gating** now spans files → build all three modes each step.

## Commit sequence

1. `ble_conn` + tests
2. `ble_pairing` + tests
3. `ble_bond_conn` + `ble_auth.h` seam + tests
4. `ble_hmac_cmd` (absorbs `auth.{c,h}`) + tests
