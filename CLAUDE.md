# art-ac-strip

Monorepo: `firmware/` (ESP-IDF C), `cli/` + `hass/` (Python, `uv`), `e2e/` (integration), `docs/`. Each
subdir has its own `CLAUDE.md` for specifics; this is the house style everywhere.

## Style

- Less code is better — drop dead code, refactor relentlessly, no cleverness without justification.
- Communicate via names, not comments. A comment earns its place only when the WHY is non-obvious, and
  stays shorter than the code it explains. Rationale, history, and alternatives go in PR descriptions or
  `docs/*.md`, never inline.
- Clean, concise, content-first prose everywhere — logs, docs, tables, commits. No verbose filler or
  purple "poems"; a joke that genuinely lands is fine, manufactured flourish is not.
- Log by what a level means, not by volume: error = can't do its job, warn = recoverable or rejected,
  info = the trace of decisions and paths taken, debug = noise. Each line states what happened and
  carries the ids to act on it.
- Type-safe Python (no `Any`, untyped dicts, or `hasattr` escape hatches); pyright + black clean.
- Tests cover happy + edge; parametrize where it shrinks the test. Trust the tests, not the coverage
  number.

## Contract

`docs/BLE.md` is the wire spec. Firmware is the source of truth; `cli/`, `hass/`, and `e2e/` mirror it —
a wire change touches all of them together.
