# art-ac-strip — CLI

A small command-line tool for the [art-ac-strip](../firmware) BLE smart power strip. Scans for the
strip, shows its 6 outlets and their state + power-on defaults, and lets you switch outlets or change
the per-outlet startup policy (and the system policy that `inherit` outlets follow). Talks BLE by
default, or the LAN API on a Wi-Fi build ([`WIFI.md`](../docs/WIFI.md)).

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
make logs HOST=art-ac-strip-a1b2c3.local  # any of these over Wi-Fi; ADDRESS=<address> for a fixed BLE one

uv run art-ac-strip status              # outlet states + defaults table
uv run art-ac-strip ui                  # interactive mode (see below)
uv run art-ac-strip on 2                # turn outlet 2 on
uv run art-ac-strip off 2               # turn outlet 2 off
uv run art-ac-strip toggle 0            # flip outlet 0
uv run art-ac-strip all-on              # / all-off
uv run art-ac-strip mask 0x05           # set every outlet from a 6-bit mask
uv run art-ac-strip port-policy 3 last  # outlet 3 power-on policy: off | on | last | inherit
uv run art-ac-strip system-policy on    # what "inherit" outlets follow: off | on | last
uv run art-ac-strip name                # print the strip's name
uv run art-ac-strip name "Grow lights"  # name it: 1–32 bytes of UTF-8, no control or format characters
uv run art-ac-strip name --clear        # back to just the id

uv run art-ac-strip version             # print the running firmware version
uv run art-ac-strip ota fw.bin          # push a firmware image, then reboot
uv run art-ac-strip logs                # stream the firmware log (debug builds; Ctrl-C to stop)
uv run art-ac-strip hold                # connect and hold the link open (Ctrl-C to release)

uv run art-ac-strip -a AA:BB:CC:DD:EE:FF status   # target a fixed address (skip scan)
uv run art-ac-strip -t 10 status                  # longer scan window
```

Every command (except `scan`) ends by printing the current state:

```
art-ac-strip-f4dc42   2/6 outlets on
port  state  policy
----  -----  ------
  0   ON     LAST
  1   off    OFF
  2   ON     ON
  3   off    INHERIT
  4   off    OFF
  5   off    OFF
system policy: OFF
```

A named strip heads it with `Grow lights (art-ac-strip-f4dc42)`; the id never changes, and `scan`
shows a LAN strip's name too.

An `INHERIT` outlet follows the system policy on power-up; set one with `port-policy <port> inherit`,
and the system policy with `system-policy <off|on|last>`.

`scan` reads the security mode and outlet bitmask straight from the advertisement, so it works
without pairing, and lists Wi-Fi strips it finds over mDNS:

```
art-ac-strip-f4dc42  ble   @F4:DC:42:11:22:33   bonded, 2 on (0x05)
Grow lights (art-ac-strip-a1b2c3)  ble   @A1:B2:C3:44:55:66   hmac, has wifi, 1 on (0x01)
                                   wifi  http://192.168.1.40:80   6 ports, hmac, 1.0.0
```

If multiple strips advertise you'll get an indexed prompt to pick one.

`hold` keeps the link alive with a periodic **DIS firmware-revision read** — a standard characteristic,
not the custom protocol — so it works even when `status`/`ui` can't (e.g. a `defaults` protocol-version
mismatch). In practice the most reliable way to flash is to start `hold` in one terminal and run `ota`
in another at the same time — keeping a second client connected steadies the link through the transfer:

```sh
uv run art-ac-strip hold         # terminal 1
uv run art-ac-strip ota fw.bin   # terminal 2
```


## Wi-Fi

On a Wi-Fi build, `--host` (`-H`) sends the same commands over the LAN instead of BLE; `scan` lists
strips found either way — one entry per strip, a `ble` and/or `wifi` line for each way to reach it. `hold` stays BLE-only; `logs` streams over either (debug builds). With
`-a` and no `-H`, `wifi station` and `wifi status` go over BLE (BLE + Wi-Fi builds).

On a strip with LAN `hmac`, writes are signed with the saved secret (or `--key`). `wifi station` and
`wifi ap` during the button window enroll one for you; `-H <strip> enroll` does it on its own.

```sh
uv run art-ac-strip -H art-ac-strip-a1b2c3.local status
uv run art-ac-strip -H 192.168.1.10 ui              # live, from the strip's event stream
uv run art-ac-strip -H 192.168.1.10 ota fw.bin      # upload, validate, reboot

uv run art-ac-strip -a <address> wifi station home-wifi  # over BLE: no network hop; waits for the lease
uv run art-ac-strip -a <address> wifi status

uv run art-ac-strip wifi status                     # on the strip's own network (192.168.4.1)
uv run art-ac-strip wifi station home-wifi          # join a network; prompts for its password
uv run art-ac-strip wifi ap --ssid barn --password  # run its own network instead
uv run art-ac-strip -H 192.168.1.10 wifi forget     # Wi-Fi off
```

Setup and the modes: [`WIFI.md`](../docs/WIFI.md#setting-it-up).

## Firmware update

`ota` streams a firmware `.bin` into the strip's inactive OTA slot and reboots into it — no USB
needed — over BLE, or over Wi-Fi with `-H`. A partial transfer never boots (the device validates the
full image before switching to it), and over BLE it retries the whole push if the link drops. A
`bonded` strip needs the bond first (see Pairing); an `hmac` one signs with the saved secret on
either radio. From `../firmware`, `make ota` builds + pushes in one step (`HOST=` for Wi-Fi); here,
`make ota FW=../firmware/.build/release/art-ac-strip.bin` does the push (`ADDRESS=` or `HOST=`).


## Interactive mode

`art-ac-strip ui` opens a live one-screen view of the 6 outlets:

```
art-ac-strip-f4dc42   2/6 on
 [0:off]  [1:off] >[2:ON ]<  [3:off]  [4:off]  [5:off]
port 2 power-on: off   (system policy: off)
←/→ select  ↑/↓ on/off  space toggle  a/o all  p port-policy  s system-policy  q quit
```

- **←/→** (or `h`/`l`) move the selection, **↑/↓** (or `k`/`j`) switch the selected outlet on/off,
  **space** toggles it, **a**/**o** all-on/all-off, **q**/**Esc** quit.
- **p** cycles the selected outlet's power-on policy (off → on → last → inherit), **s** cycles the
  system policy (off → on → last) that `inherit` outlets follow — both apply live.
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

