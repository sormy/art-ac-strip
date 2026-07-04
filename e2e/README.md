# Hardware E2E suite

Drives a **real strip over BLE** and asserts the contract live — the checks unit tests can't cover
(SMP, NVS persistence, the button, the radio under OTA). The strip's `debug` characteristic (slot
`0A`, debug builds only) is the oracle: it streams a state line and takes `button`/`reboot` writes,
so the suite opens the pairing window and power-cycles with no finger on the button.

Standalone — no dependency on the CLI. `wire.py` re-implements the firmware contract independently
(BLE.md is the spec), so the suite is a black-box second implementation: an encoder bug that matches
between firmware and CLI can't hide from both.

## Prerequisites

- Strip flashed with the **debug profile** (`CONFIG_APP_BLE_DEBUG=y`; `make flash`).
- A Linux host with a working BLE adapter (bonding tests need BlueZ).
- Its own env: `cd e2e && uv sync` (or `pip install -e .`) — installs `bleak` + `pytest-asyncio`.

## Run

```bash
export STRIP_ADDR=40:4C:CA:F4:E5:A2        # your strip's BLE address (scan to find it)

pytest e2e -m smoke                        # 1-minute liveness — always start here
pytest e2e -m "main or extended"           # the core suite
pytest e2e -m regression                   # the shipped-bug catalog
pytest e2e                                  # everything applicable to the flashed mode

pytest e2e --strip-mode open               # match the build (open | hmac | bonded, default bonded)
pytest e2e --destructive                   # also run factory-reset / reboot tests
```

`--strip-addr` overrides `STRIP_ADDR`. No address → the suite skips (never fails blind).

## Suites (pytest markers)

| Marker        | What                                                             |
| ------------- | --------------------------------------------------------------- |
| `smoke`       | connect, read `info`, parse the debug state line                |
| `main`        | control: flip / bulk / mask / reject-don't-clamp / notify echo  |
| `extended`    | window lifecycle, LED resolution, policy, reboot persistence    |
| `regression`  | one test per shipped bug — must never come back                 |
| `bonded` / `hmac` / `open` | require the matching build; auto-skip otherwise    |
| `destructive` | reboots or factory-resets the strip; needs `--destructive`      |
| `slow`        | seconds-long (button holds, OTA, window timeout)                |

## Notes

- **Bonding automation** needs a BlueZ Just-Works agent; tests that must pair a *fresh* client
  `skip` with the exact manual step until that's wired (see `docs/E2E.md`). Everything reachable
  through an already-bonded/open link, plus all window/LED/reboot behaviour, runs unattended.
- Tests are function-scoped (fresh connect each) on purpose — this suite tests connection state, so
  cross-test link reuse would hide the very races it exists to catch.
