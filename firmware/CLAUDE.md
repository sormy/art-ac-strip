# art-ac-strip firmware

ESP-IDF v6, XIAO ESP32-C3, 6-outlet BLE smart AC power strip (replaces the stock Tuya CB2S module).
README.md / ../docs/BLE.md / ../docs/HARDWARE.md cover what / protocol / hardware.

## Simple, not easy

Pick single-concern over close-at-hand:

- File split, not `#ifdef`
- Own module, not stashed in `app.c`
- Reject input, not clamp
- Return error, not panic

## Where config lives (one place per knob)

- `pins.h` — GPIO map
- `Kconfig.projbuild` — operator-tunable runtime knobs
- `sdkconfig.defaults` — IDF baseline (everything common)
- `sdkconfig.defaults.{debug,release}` — profile-specific only
- Top of each `.c` — module-internal; never read across modules

## Includes

`<>` for stdlib + ESP-IDF + framework. `""` for project. Grouped, blank line between.
In `.c`, own header first.

## Errors

Hardware init/IO returns `esp_err_t`. Propagate with `ESP_RETURN_ON_ERROR`, terminate at
`app.c` with `ESP_ERROR_CHECK`. No silent failures. A relay GPIO write that fails rolls the
port state machine back so reported state never lies about the relays.

## Log levels

Every problem logs at `ESP_LOGE` or `ESP_LOGW` — never `D`/`I`, where it hides at the default
level (a DEBUG-only failure is a silent failure). Pick by whether it's okaish:

- `ESP_LOGE` — a fault: the device can't do its job (relay write failed; GATT/init setup failed).
- `ESP_LOGW` — recoverable, rejected, or transient-but-real (rejected/oversized command, failed
  notify, encryption failed, NVS persist failed).
- `ESP_LOGI` — the default trace: enough to follow which paths the code takes (lifecycle, commands
  handled, state transitions, decisions taken). If a normal log should explain what happened, it's `I`.
- `ESP_LOGD` — the exception, and it needs a real reason: only detail too noisy for `I` (per-packet,
  per-iteration, tight loops; each retry attempt — the *sustained* failure is the `W`).

## Mutex / NimBLE

Never call NimBLE while holding a module mutex. Collect under lock, emit after release
(`ports.c`).

## Validation

Reject, don't clamp. Every byte range-checked before state changes.

## State persistence (relays)

Relays come up OFF, then `ports_init()` applies the resolved startup state (per-port
default ON / OFF / LAST-STATE). Last-known state is committed to NVS through a debounce
task to limit flash wear — never write per toggle.

## Testing

Every module gets unit tests (exception: `app.c` — wiring). Test through the **public
API**; reaching into internals via `extern` shadows or test-only headers is the exception,
not the rule. If a behavior callers depend on isn't reachable through the public surface,
the API is wrong — change the contract, don't add a back door.

Coverage is a **side effect** of good tests, not the goal. Use it to spot behaviors you
forgot, not as a number to chase.

**IDF code is testable too.** Stubs live under `tests/stubs/`, re-use the SDK header
guards (`#ifndef _DRIVER_GPIO_H_` …) so when `tests/stubs/` is first on the include path
the stub shadows the real header. Per-test deps are surgical: a test pulls in only the
modules-under-test + the fakes it needs.

**Don't split SRP modules just to make pure parts testable.** Stubs unlock the integrated
module — extract only when the responsibilities are genuinely independent.

## Module shape

Each module owns its own task. `app.c` is wiring only. When in doubt, **merge** rather than
split — many small files cost more in mental overhead than they save in SRP purity. Split
when responsibilities are genuinely independent and one is reused (`ports_sm` pure core vs
`ports` task/IO wrapper; `config` NVS layer reused by `ports` and factory reset).

## Comments and docs

Default = zero comments. Every comment must justify its existence.

- WHY only: invariants, race fixes, datasheet quirks, lock-order rules
- Never WHAT — rename or restructure instead
- Shorter than the code it describes
- No section dividers (`// ---- foo ----`), no `Note:`/`Regression:`/`Important:` framers
- No paragraphs. No "this is needed because" preambles. No history. No alternatives.
- Test names carry intent — no preamble comments on tests
- All rationale goes in commit messages, PR descriptions, or `docs/*.md`
- README / docs/*.md = reference (tables, examples, specs), not story; verify URLs load

## When unsure

Design calls (naming, what-belongs-where, refactor scope) → present options + tradeoffs.
Mechanical fixes (renames, error propagation, verified bug fix) → just do.

## Review

Agents catch bugs (races, off-by-ones, lock inversion). Humans catch structural drift
(bloat, lying names, narrating comments, duplicated config). Run both.
