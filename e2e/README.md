# art-ac-strip — Hardware E2E suite

Drives a **real strip over BLE** and asserts the contract live — the checks unit tests can't cover
(SMP, NVS persistence, the button, the radio under OTA). The strip's `debug` characteristic (slot
`0A`, debug builds only) is the oracle: it streams a state line and takes `button`/`reboot` writes,
so the suite opens the pairing window and power-cycles with no finger on the button.

## Prerequisites

- Strip flashed with the **debug profile** (`CONFIG_APP_BLE_DEBUG=y`; `make flash`).
- A host with a working BLE adapter. Bonding (`--destructive`) needs the pair dialog auto-accepted:
  - **macOS**: `brew install blueutil`, and grant **Accessibility** to the terminal/CI process
    (System Settings → Privacy & Security → Accessibility) so the suite can click the pair dialog.
  - **Linux**: `bluetoothctl` + a running NoInputNoOutput agent (no dialog).
- `uv` installed. `uv run` (via `make`) creates the `.venv` on demand — no manual setup.

## Run

```bash
cd e2e
export STRIP_ADDR=40:4C:CA:F4:E5:A2   # your strip's BLE address (scan to find it)

make smoke        # 1-minute liveness — always start here
make main         # core contract (control / state / policy)
make regression   # the shipped-bug catalog
make test         # everything applicable to the flashed firmware
make destructive  # also the reboot / factory-reset tests
make help         # all targets
```

The firmware mode (open / hmac / bonded) is auto-detected, so bonded tests skip themselves on an open
build — nothing to pass. No `STRIP_ADDR` → the suite skips (never fails blind). Raw pytest works too:
`uv run pytest -m smoke`.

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
