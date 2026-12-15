# art-ac-strip — e2e suite

Drives a **real board over BLE** (and, on Wi-Fi builds, its LAN API) and checks the contract live —
the parts unit tests can't reach: pairing, NVS persistence, the button, the radio under OTA. The
oracle is the `debug` characteristic (debug builds only): it streams the strip's state and takes
`button` / `reboot` / `factory` writes, so the suite opens the pairing window and power-cycles the
board with nobody touching it.

The full procedure — bench setup, every firmware variant, the CLI, Home Assistant — is in
[`docs/TESTING.md`](../docs/TESTING.md); `make integ` runs all of it. This page covers running the
suite against the board you already flashed.

## Prerequisites

- **A board you can wipe**, flashed with a debug build (`make flash` in `firmware/`). Every run
  factory-resets it and forgets the host's bond. A bare dev board needs `BOARD=bare`, or its floating
  button pin reads as a held button and arms a factory reset.
- **A BLE adapter** and [`uv`](https://docs.astral.sh/uv/) (`make` creates the venv on demand).
- **For bonded builds**, the one-time pairing setup below.

## Run

```bash
cd e2e
make list                              # find the board's address
export STRIP_ADDR=AA:BB:CC:DD:EE:FF    # or pass --strip-addr

make smoke        # 1-minute liveness — start here
make main         # control, state, notify
make extended     # window, power-on policy, reboot persistence
make regression   # the shipped-bug catalog
make test         # everything the flashed build supports; resets and forgets last
make help         # the rest
```

The firmware's mode (open, hmac, bonded) is detected from the advert, so mode-specific tests skip
themselves on other builds. Without `STRIP_ADDR` the suite skips rather than guess. Raw pytest works
too: `uv run pytest -m smoke`.

**Wi-Fi builds:** `make wifi` runs the REST API over the LAN — control, policy, events, errors, Wi-Fi
status, OTA, `hmac` signing — cross-checked against BLE. The run's factory reset wipes Wi-Fi, so the
suite rejoins over BLE with the bench network from the environment (never logged):

```bash
export E2E_WIFI_SSID='My Network' E2E_WIFI_PSK='…'
make wifi         # the board is reached at <its BLE name>.local; STRIP_HOST overrides
```

Unset, or on a BLE-only build, the Wi-Fi tests skip.

## Markers

| Marker                     | What                                                            |
| -------------------------- | --------------------------------------------------------------- |
| `smoke`                    | connect, read `info`, parse the debug state line                |
| `main`                     | control: flip, bulk, mask, reject-don't-clamp, notify echo      |
| `extended`                 | window lifecycle, LED, policy, reboot persistence               |
| `regression`               | one test per shipped bug — must never come back                 |
| `bonded` / `hmac` / `open` | need the matching build; skip otherwise                         |
| `wifi`                     | Wi-Fi builds: the REST API over the LAN                         |
| `cli`                      | the `art-ac-strip` CLI end to end, over BLE and the LAN         |
| `hass`                     | Home Assistant adds, switches, follows, and removes the strip   |
| `slow`                     | seconds-long: button holds, OTA, window timeouts                |
| `destructive`              | factory resets and forgets — ordered last                       |

Tests connect fresh each time on purpose: this suite tests connection state, and reusing a link
across tests would hide the races it exists to catch.

## Unattended pairing

On a bonded build the suite pairs a fresh client and forgets the bond afterwards (`make bond` and
`make unbond` do the same by hand).

**Linux:** a NoInputNoOutput BlueZ agent accepts pairing, and `bluetoothctl remove` forgets. Nothing
to set up beyond `bluetoothctl`.

**macOS:** Apple offers no API for either, so the suite drives the UI. It accepts the "Connection
Request" alert with a Return keystroke, and forgets the bench board in System Settings → Bluetooth by
its exact name — never any other device. That needs two grants under **System Settings → Privacy &
Security**:

1. **Accessibility** → the app you run tests from (Terminal, iTerm, or Code).
2. **Automation** → **System Events** under that same app. The row appears only after the first
   attempt: click **OK** on the _"… wants to control System Events"_ prompt next time.

Restart the terminal, then check:

```sh
osascript -e 'tell application "System Events" to count processes'   # a number = granted; -1719 = not
```

Without the grants, pairing falls back to you clicking the dialog, and forgetting fails with `-1719`.
The UI automation is validated on macOS 26 (Tahoe) only; another release may move things around.
