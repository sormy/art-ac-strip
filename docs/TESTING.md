# Testing

Two layers. **Unit tests** run anywhere, in seconds, and gate every change. **Integration tests**
drive a real board over BLE and Wi-Fi, the shipped CLI, and a live Home Assistant, across every
firmware variant — no finger on the button: debug builds expose test hooks that inject button holds,
reboots, and factory resets.

The scope is software integration — firmware, CLI, HA, and the wire between them — on a bare dev
board. Relays, power, and RF in an enclosure are dumb hardware, out of scope; what still needs a person
before a release is in [E2E.md](E2E.md).

## TL;DR

```sh
(cd firmware && make test coverage) && (cd cli && make) && (cd hass && make)   # unit, ~1 min
cd e2e && make integ-quick   # every variant: build, flash, smoke + Wi-Fi + CLI + HA (~1 h)
cd e2e && make integ         # every variant, the full suite                         (~3 h)
```

"Run integ tests" means `make integ-quick` after a change, `make integ` before a release. One
variant: `make integ-quick VARIANTS=ble-wifi.ble-auth-open.wifi-auth-hmac`. What's flashed now, no rebuild: `make test`.

## Unit tests

| Project     | Command                      | Gate                                 |
| ----------- | ---------------------------- | ------------------------------------ |
| `firmware/` | `make test`, `make coverage` | host build against stubs; ≥95% lines, ≥85% branches |
| `cli/`      | `make`                       | ruff, pyright strict, pytest, ≥95%   |
| `hass/`     | `make`                       | ruff, pyright strict, pytest, ≥95%   |

## Integration: the bench, once

1. **A board you can wipe.** A bare XIAO ESP32-C3 on USB, never a strip in use: every run
   factory-resets it. A bare board needs `board = "bare"` (the button pin floats otherwise).
2. **Toolchain.** `cd firmware && make bootstrap` (ESP-IDF), and [`uv`](https://docs.astral.sh/uv/).
3. **`e2e/bench.toml`** from `bench.example.toml`: the board's BLE address (`make list`), Wi-Fi,
   Home Assistant, secrets included — it's git-ignored; keep it `chmod 600`. Any `E2E_*` environment
   variable overrides it.
4. **Home Assistant** (optional): a long-lived access token (Profile → Security) as `token` in
   `bench.toml`, and SSH to the HA host as root (the Terminal & SSH add-on) so the run deploys this
   checkout's integration and resets what HA's BlueZ knows of the board (it keeps a stale
   GATT table across reflashes). Use an HA without other strips, or one whose strips you can lose for an
   hour. Put the board in range of HA's Bluetooth adapter: the suite also adds it over BLE.
5. **The host's Bluetooth.**
   - **Linux**: BlueZ and `bluetoothctl`; nothing else. Pairing is accepted by an agent.
   - **macOS**: `brew install blueutil`, then grant the terminal app **Accessibility** and
     **Automation → System Events** (Privacy & Security). The suite accepts the pairing alert and
     forgets bonds in System Settings by UI automation; validated on macOS 26. Check:
     `osascript -e 'tell application "System Events" to count processes'` prints a number.
6. **Wi-Fi**: the host and the board's network must route to each other (mDNS included). The Mac
   stays on its network: the suite provisions the board over BLE, never through its setup network.

## The matrix

Debug profile, the firmware's [build settings](../firmware/README.md#build-variants), plus the bench's `board`:

| Variant                                   | `TRANSPORT` | `BLE_AUTH` | `WIFI_AUTH` |
| ----------------------------------------- | ----------- | ---------- | ----------- |
| `ble.ble-auth-bonded`                     | `ble`       | `bonded`   | —           |
| `ble.ble-auth-open`                       | `ble`       | `open`     | —           |
| `ble.ble-auth-hmac`                       | `ble`       | `hmac`     | —           |
| `ble-wifi.ble-auth-bonded.wifi-auth-open` | `ble-wifi`  | `bonded`   | `open`      |
| `ble-wifi.ble-auth-bonded.wifi-auth-hmac` | `ble-wifi`  | `bonded`   | `hmac`      |
| `ble-wifi.ble-auth-open.wifi-auth-open`   | `ble-wifi`  | `open`     | `open`      |
| `ble-wifi.ble-auth-open.wifi-auth-hmac`   | `ble-wifi`  | `open`     | `hmac`      |
| `ble-wifi.ble-auth-hmac.wifi-auth-hmac`   | `ble-wifi`  | `hmac`     | `hmac`      |
| `ble-wifi.ble-auth-hmac.wifi-auth-open`   | `ble-wifi`  | `hmac`     | `open`      |
| `wifi.wifi-auth-open`                     | `wifi`      | —          | `open`      |
| `wifi.wifi-auth-hmac`                     | `wifi`      | —          | `hmac`      |

Per variant the runner builds it (the Makefile picks the build dir), flashes it — over USB when a port is
attached (`/dev/cu.usbmodem*`, `/dev/ttyACM*`), else over BLE OTA from the running image — and runs
the suite. Each test skips what the build lacks: mode-tagged tests skip on other modes, Wi-Fi tests on
BLE-only builds, HA tests without a token.

A `wifi` build has no BLE to be driven or joined over, and needs USB: the runner first flashes an open
`ble-wifi` build, factory-resets it, and joins the bench Wi-Fi over BLE, then flashes the `wifi` build,
which keeps the saved network (a USB flash leaves NVS alone). Pytest then runs with `--no-ble`
(`E2E_NO_BLE`, `STRIP_HOST`): every test that needs BLE skips, the rest run over Wi-Fi.

| Marker                   | What                                                                                                                                          |
| ------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `smoke`                  | liveness, first                                                                                                                               |
| `main`                   | control, state, policy, name                                                                                                                  |
| `extended`               | window, reboot persistence, notify                                                                                                            |
| `regression`             | one test per shipped bug                                                                                                                      |
| `bonded`, `hmac`, `open` | mode-specific: pairing, signing, the open contract                                                                                            |
| `wifi`                   | the REST API, Wi-Fi over BLE, both radios on one state, a failed join, an update                                                              |
| `cli`                    | the shipped `art-ac-strip` command, over BLE and the LAN                                                                                      |
| `hass`                   | HA adds a Wi-Fi build over mDNS, a BLE-only build over its own Bluetooth adapter — pairing or enrolling as the build asks — switches it, follows it, removes it |
| `destructive`            | factory resets and forgets; ordered last                                                                                                      |

## Reading results

The runner prints one line per variant and a table at the end; it exits non-zero if any failed.
`e2e/.matrix/<variant>.log` holds the build, the flash, and pytest; `<variant>.console.log` beside it,
the board's USB console during the run (when it's on USB); `e2e/.pytest-last.log` the last pytest run,
one line per test. Debug builds log free heap each second, and on a failed allocation abort with a core
dump of every task (`esp-coredump info_corefile -t b64 -c <dump> <elf>`). A failure is a lead, not a
verdict: read the board's side in the console log, rerun the variant alone (`make integ VARIANTS=…`),
then fix.

## Not automated

- **Setup network**: joining a strip's own network takes a second device — the bench host stays on its
  network ([E2E.md](E2E.md#wi-fi)).
- **Release builds**: no test hooks. Flash `make release flash`, check `art-ac-strip status`, an
  outlet, and a button press by hand.
