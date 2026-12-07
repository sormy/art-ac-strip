# art-ac-strip — Hardware E2E suite

Drives a **real strip over BLE** and asserts the contract live — the checks unit tests can't cover
(SMP, NVS persistence, the button, the radio under OTA). The strip's `debug` characteristic (slot
`0A`, debug builds only) is the oracle: it streams a state line and takes `button`/`reboot` writes,
so the suite opens the pairing window and power-cycles with no finger on the button.

## Prerequisites

- Strip flashed with the **debug profile** (`CONFIG_APP_DEBUG_HOOKS=y`; `make flash`).
- A host with a working BLE adapter. On a bonded build the suite pairs a fresh client — see
  [Unattended pairing](#unattended-pairing) for the one-time setup (`brew install blueutil` on macOS).
- `uv` installed. `uv run` (via `make`) creates the `.venv` on demand — no manual setup.
- **A bare test strip, not a production one.** Every run starts by factory-resetting the strip and
  clearing the host bond (clean slate), so all state is wiped each time.

## Unattended pairing & unpairing

On a bonded build the suite pairs a fresh client and forgets the host bond (once per run, then reused).

**Linux (CI)** — a NoInputNoOutput BlueZ agent auto-accepts pairing; `bluetoothctl remove` forgets.
Nothing to set up beyond `bluetoothctl`.

**macOS (dev)** — Apple exposes no accept/unpair API, so the suite drives the OS UI. Pairing: it accepts
the "Connection Request" alert (owned by `BluetoothUIServer`) with a Return keystroke, gated on `pgrep`
— never touching that alert's accessibility layer, which freezes while the modal is up. Unpairing: it
navigates System Settings → Bluetooth and forgets `art-ac-strip-*` rows by name (never another device).
Both need two one-time grants under **System Settings → Privacy & Security**:

1. **Accessibility** → add the app you launch tests from (`Terminal`, `iTerm`, or `Code` for the VS
   Code terminal).
2. **Automation** → under that same app, enable **System Events**. This row appears only after the
   first attempt, so on the next run click **OK** on the *"… wants to control System Events"* prompt.

Restart the terminal after granting, then verify:

```sh
osascript -e 'tell application "System Events" to count processes'   # a number = granted; -1719 = not
```

Ungranted, pairing prompts you to click the dialog by hand (dev fallback); forgetting fails with the
`-1719` message — grant, then re-run.

> The macOS pair/unpair UI automation is timing- and structure-dependent and validated **only on macOS
> 26 (Tahoe)**; another release may move UI elements and need tweaks. `make bond`/`make unbond` wrap it.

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
| `destructive` | wipes bonds (factory reset / forget) — ordered last             |
| `slow`        | seconds-long (button holds, OTA, window timeout)                |

## Notes

- **Bonding automation** needs a BlueZ Just-Works agent; tests that must pair a *fresh* client
  `skip` with the exact manual step until that's wired (see `docs/E2E.md`). Everything reachable
  through an already-bonded/open link, plus all window/LED/reboot behaviour, runs unattended.
- Tests are function-scoped (fresh connect each) on purpose — this suite tests connection state, so
  cross-test link reuse would hide the very races it exists to catch.
