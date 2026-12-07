# art-ac-strip — CLI

A small command-line tool for the [art-ac-strip](../firmware) BLE smart power strip. Scans for the
strip, shows its 6 outlets and their state + power-on defaults, and lets you switch outlets or change
the per-outlet startup policy (and the system policy that `default` outlets inherit).

## Install

Requires Python ≥ 3.11 and [uv](https://docs.astral.sh/uv/) (it'll fetch a matching interpreter).

```sh
cd cli
make sync                               # uv sync --all-groups → .venv
```

## Use

```sh
make scan                               # list strips + advertised status, no connection needed
make status                             # connect to the (single) strip and show status
make ui                                 # interactive arrow-key control (live)

uv run art-ac-strip status              # outlet states + defaults table
uv run art-ac-strip ui                  # interactive mode (see below)
uv run art-ac-strip on 2                # turn outlet 2 on
uv run art-ac-strip off 2               # turn outlet 2 off
uv run art-ac-strip toggle 0            # flip outlet 0
uv run art-ac-strip all-on              # / all-off
uv run art-ac-strip mask 0x05           # set every outlet from a 6-bit mask
uv run art-ac-strip default 3 last      # outlet 3 power-on policy: off | on | last | default
uv run art-ac-strip default-policy on   # what "default" outlets inherit: off | on | last
uv run art-ac-strip name                # print the strip's name
uv run art-ac-strip name "Grow lights"  # name it: 1–32 bytes of UTF-8, no control or format characters
uv run art-ac-strip name --clear        # back to just the id

uv run art-ac-strip version             # print the running firmware version
uv run art-ac-strip ota fw.bin          # push a firmware image over BLE, then reboot
uv run art-ac-strip hold                # connect and hold the link open (Ctrl-C to release)

uv run art-ac-strip -a AA:BB:CC:DD:EE:FF status   # target a fixed address (skip scan)
uv run art-ac-strip -t 10 status                  # longer scan window
```

`hold` keeps the link alive with a periodic **DIS firmware-revision read** — a standard characteristic,
not the custom protocol — so it works even when `status`/`ui` can't (e.g. a `defaults` protocol-version
mismatch). In practice the most reliable way to flash is to start `hold` in one terminal and run `ota`
in another at the same time — keeping a second client connected steadies the link through the transfer:

```sh
uv run art-ac-strip hold         # terminal 1
uv run art-ac-strip ota fw.bin   # terminal 2
```


## Firmware update

`ota` streams a firmware `.bin` into the strip's inactive OTA slot and reboots into it — no USB
needed. It retries the whole push if the link drops, and a partial transfer never boots (the device
validates the full image before switching to it). From `../firmware`, `make ota` builds + pushes in
one step; here, `make ota FW=../firmware/.build/release/art-ac-strip.bin` does the push. Bond first
(see Pairing).

Every command (except `scan`) ends by printing the current state:

```
art-ac-strip-f4dc42   2/6 outlets on
port  state  default
----  -----  -------
  0   ON     LAST
  1   off    OFF
  2   ON     ON
  3   off    SYSTEM
  4   off    OFF
  5   off    OFF
system default: OFF
```

A named strip heads it with `Grow lights (art-ac-strip-f4dc42)`; the id never changes.

A `SYSTEM` outlet follows the `system default` policy on power-up; set it with `default <port> default`
and change the system policy with `default-policy <off|on|last>`.

`scan` reads the outlet bitmask straight from the advertisement, so it works without pairing:

```
art-ac-strip-f4dc42  @F4:DC:42:…   outlets ●○●○○○
```

If multiple strips advertise you'll get an indexed prompt to pick one.

## Interactive mode

`art-ac-strip ui` opens a live one-screen view of the 6 outlets:

```
art-ac-strip-f4dc42   2/6 on
 [0:off]  [1:off] >[2:ON ]<  [3:off]  [4:off]  [5:off]
port 2 power-on: off   (system default: off)
←/→ select  ↑/↓ on/off  space toggle  a/o all  d default  s system  q quit
```

- **←/→** (or `h`/`l`) move the selection, **↑/↓** (or `k`/`j`) switch the selected outlet on/off,
  **space** toggles it, **a**/**o** all-on/all-off, **q**/**Esc** quit.
- **d** cycles the selected outlet's power-on policy (off → on → last → default), **s** cycles the
  system default (off → on → last) that `default` outlets inherit — both apply live.
- The display updates **live** — it subscribes to state-change notifications, so pressing the strip's
  physical button (or another client switching outlets) is reflected immediately.

Unix terminals only (uses the stdlib raw-terminal API; no extra dependency).

## Pairing / auth

Which step you need depends on the firmware's security mode (see [`../docs/SECURITY.md`](../docs/SECURITY.md)):

- **`bonded`** (default): the OS handles it. Medium-hold the button (LED breathes), run any
  command, and the OS pairs + bonds; later runs reconnect on their own.
- **`open`**: nothing — anyone can control.
- **`open+hmac-cmd`**: enroll a secret once, then every command authenticates with it automatically:

  ```sh
  # medium-hold the button first (LED breathes), then:
  uv run art-ac-strip enroll                 # generates a secret, writes it, saves it locally
  uv run art-ac-strip enroll --key <64-hex>  # or enroll a key you chose (share it with HASS)
  uv run art-ac-strip on 2                   # later commands pick the saved secret up automatically
  ```

  The secret lives in `~/.config/art-ac-strip/secrets.json` (per address). Override per-invocation with
  `--key <hex>` or `$ART_AC_STRIP_KEY`. `scan` needs no auth in any mode.


## Tests

```sh
make                # default: build + lint + type-check + test
make lint           # ruff (lint + format check) + pyright (strict on src)
make format         # ruff auto-format + auto-fix
make test           # pytest only
make coverage       # pytest + ≥95% branch coverage gate on the pure modules
```

`protocol`, `cli`, `tui` and `ble_client` are all under the gate — `ble_client` is tested with bleak's
client/scanner faked. Only `__main__.py` (the `python -m` shim) is omitted.

