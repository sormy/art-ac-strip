# art-ac-strip — CLI

A small command-line client for the [art-ac-strip](../README.md): find a strip, see its outlets, switch
them, set what they do at power-on, name it, set up its Wi-Fi, and push firmware. It talks to a strip
over the LAN API of a Wi-Fi build where it can ([`WIFI.md`](../docs/WIFI.md)), else over BLE.

## Install

With [uv](https://docs.astral.sh/uv/) (it fetches a matching Python):

```sh
uv tool install "git+https://github.com/sormy/art-ac-strip#subdirectory=cli"   # art-ac-strip on PATH
uv tool upgrade art-ac-strip-cli                                                # later, to update
```

Working on the CLI itself? `cd cli && make sync`, then run it as `uv run art-ac-strip`.

## Use

```sh
art-ac-strip scan                # list strips over BLE and the LAN, without connecting
art-ac-strip status              # outlets and power-on policies (the default command)
art-ac-strip ui                  # full-screen app: every strip, live

art-ac-strip on 2                # also: off 2, toggle 2, all-on, all-off
art-ac-strip mask 0x05           # set every outlet from a bitmask
art-ac-strip port-policy 3 last  # outlet 3 at power-on: off | on | last | inherit
art-ac-strip system-policy on    # what `inherit` outlets follow: off | on | last

art-ac-strip name "Grow lights"  # 1–32 bytes of UTF-8; `name` alone prints it, `--clear` drops it
art-ac-strip version             # firmware version and contract
art-ac-strip logs                # stream the firmware log (debug builds; Ctrl-C to stop)
art-ac-strip ota fw.bin          # push firmware, then reboot into it

art-ac-strip -p status                           # pick the strip again
art-ac-strip -a "Grow lights" status             # by name or id: the last pick's, else a scan
art-ac-strip -a art-ac-strip-a1b2c3.local status # a LAN host (or an IP), no scan
art-ac-strip -a AA:BB:CC:DD:EE:FF status         # a BLE address (a UUID on macOS), no scan
art-ac-strip -t 10 status                        # a longer scan
```

`-a` takes whatever `scan` shows. A name or id goes over Wi-Fi when the strip answers there, else BLE.
Without `-a`, the first run scans BLE and the LAN together, one entry per strip, and asks
which when there are several (`ui` lists them instead). The pick is remembered
(`~/.config/art-ac-strip/last.json`): later runs go straight to it, over Wi-Fi when it has it, else
BLE; one that left the LAN falls back to BLE or a new scan. `hold` and `enroll` stay on BLE.

The same commands work through make: `make status`, `make ui`, `make logs AT=<strip>` (anything
`-a` takes).

Every command except `scan` ends with the strip's state:

```
Grow lights (art-ac-strip-f4dc42)   2/6 outlets on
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

`scan` reads the security mode and outlet state from the advertisement, so it needs no pairing. Each
strip gets a line, then one per radio that reaches it, with what `-a` takes and that radio's security:

```
Grow lights (art-ac-strip-a1b2c3)  1/6 on  1.0.0
  wifi  art-ac-strip-a1b2c3.local  192.168.1.40  hmac
  ble   A1:B2:C3:44:55:66                        hmac
art-ac-strip-f4dc42  2 on (0x05)
  wifi  not on this network
  ble   F4:DC:42:11:22:33    bonded
```

## Pairing

It depends on the strip's security mode ([`SECURITY.md`](../docs/SECURITY.md)):

- **`bonded`** (default) — hold the button until the LED breathes, then run any command; the OS pairs
  and later runs reconnect on their own.
- **`open`** — nothing to do.
- **`open+hmac-cmd`** — enroll a secret once, with the button window open:

  ```sh
  art-ac-strip enroll                 # generate a secret, enroll it, save it
  art-ac-strip enroll --key <64-hex>  # or enroll your own (to share with Home Assistant)
  ```

  Secrets are saved per strip in `~/.config/art-ac-strip/secrets.json`; `--key <hex>` or
  `$ART_AC_STRIP_KEY` override it for one run.

## Wi-Fi

A strip on the LAN is reached by its mDNS name, so a new lease doesn't lose it; `-a <host>` sends any
command there. On an `hmac` LAN, writes are signed with the saved secret; `wifi station` or `wifi ap`
during the button window enrolls one for you, and `-a <host> enroll` does it on its own.

```sh
art-ac-strip -a art-ac-strip-a1b2c3.local status
art-ac-strip -a 192.168.1.10 ui              # live, from the strip's event stream

art-ac-strip -a <address> wifi station home-wifi   # over BLE; waits for the lease
art-ac-strip wifi station home-wifi          # from the strip's setup network; prompts for the password
art-ac-strip wifi ap --ssid barn --password  # run the strip's own network instead
art-ac-strip wifi status
art-ac-strip -a 192.168.1.10 wifi forget     # Wi-Fi off, settings dropped
```

Without `-a`, `wifi` goes to the setup network (`192.168.4.1`). Modes and setup: [`WIFI.md`](../docs/WIFI.md#setting-it-up).

## Firmware updates

`ota` writes the image to the strip's spare slot and reboots into it, over BLE or over Wi-Fi with
`-H`. The strip validates the whole image before switching, so a cut-off upload never boots; over BLE
the CLI retries the push if the link drops. A `bonded` strip needs its bond, an `hmac` one the saved
secret.

From `../firmware`, `make ota` builds and pushes in one go. From here,
`make ota FW=../firmware/.build/release/art-ac-strip.bin` pushes an image you already built.

On a shaky link, run `art-ac-strip hold` in a second terminal during the push: a second client
keeps the link up. `hold` only reads the standard firmware-revision characteristic, so it connects even
when the strip's contract version doesn't match the CLI's.

## Interactive mode

`ui` is a full-screen app: every strip in range on the left, the chosen one's outlets on the right.

```
╭─ strips ───────────────╮╭─ Grow lights (art-ac-strip-f4e5a2) ───────────────╮
│ Grow lights            ││ outlet  state   power-on                          │
│   wifi + ble           ││ 0       ● ON    inherit → on                      │
│ art-ac-strip-fb79be    ││ 1       ○ off   last                              │
│   ble                  ││ …                                                 │
│                        ││ 5/6 on   system power-on: on                      │
│                        ││ wifi  station: connected  ip 192.168.1.197        │
│                        ││ live over wifi 192.168.1.197:80                   │
╰──────────── 2 found ───╯╰───────────────────────────────────────────────────╯
 q quit  r rescan  space toggle  a all on  o all off  p port policy  s system policy  w wifi
```

- It opens the last strip you picked (or the one `-a`/`-H` names; `-p` opens none) and scans both
  radios in the background. Pick another with **Enter** or a click; it's remembered. **r** scans again.
- **Tab** moves between the list and the outlets. **↑/↓** select an outlet, **space** toggles, **a**/**o**
  all on/off, **p** cycles its power-on policy (off → on → last → inherit), **s** the system policy
  (off → on → last), **w** joins a Wi-Fi network (over either radio), **q** quits.
- Over Wi-Fi where the strip has it, else BLE. It follows the strip live: another client's switch shows
  up at once. A strip that drops or refuses says so in place; pick another.

## Tests

```sh
make            # lint, type-check, test (the default)
make lint       # ruff (lint + format check) + pyright (strict on src)
make format     # ruff auto-format and auto-fix
make test       # pytest only
make coverage   # pytest + the ≥95% branch coverage gate
```

Everything but the `python -m` shim is under the gate; `ble_client` runs against a faked bleak.
