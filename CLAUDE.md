# art-ac-strip

Monorepo: `firmware/` (ESP-IDF C), `cli/` + `hass/` (Python, `uv`), `e2e/` (integration), `docs/`. One
ruleset, everywhere.

## Write

- Less code is better — drop dead code, refactor relentlessly, no cleverness without justification.
- Communicate via names, not comments. Default to zero comments; add one only when the WHY is
  non-obvious, and keep it shorter than the code it explains — no section dividers, no `Note:`/`Why:`
  framers, no paragraphs. Rationale, history, and alternatives go in commits, PRs, or `docs/*.md`.
- Clean, concise, content-first prose everywhere — logs, docs, tables, commits, chat. No verbose filler
  or purple "poems"; a joke that genuinely lands is fine, manufactured flourish is not.
- Log by what a level means, not by volume: error = can't do its job, warn = recoverable or rejected,
  info = the trace of decisions and paths taken, debug = noise. Each line states what happened and
  carries the ids to act on it.

## Code

- One responsibility per module; each owns its own task, wiring stays at the top. Merge rather than
  over-split.
- Reject input, don't clamp. Return errors, don't panic. No silent failures — propagate and terminate
  at the top; roll state back rather than report a lie.
- Unknown stays unknown — represent not-yet-known explicitly (e.g. `None`), never fabricate a default to
  paper over it. Fail loudly instead of guessing.
- Never call an external subsystem (the BLE stack, IO) while holding a module lock: collect under the
  lock, act after releasing it.
- Type-safe Python — no `Any`, untyped dicts, or `hasattr` escape hatches; pyright + black clean.

## Test

- Test through the public API, not internals; if a behaviour callers depend on isn't reachable there,
  fix the API. Cover happy + edge, parametrize where it shrinks the test. Trust the tests, not the
  coverage number (each project gates ≥95%).

## Contract

`docs/BLE.md` is the wire spec. Firmware is the source of truth; `cli/`, `hass/`, and `e2e/` mirror it —
a wire change touches all together. Everything is little-endian and sized to the outlet count N (read
from the `info` char at connect, never hardcoded).

## When unsure

Design calls (naming, what-belongs-where, refactor scope) → present options + tradeoffs. Mechanical
fixes (renames, error propagation, a verified bug fix) → just do.
