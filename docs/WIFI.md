# art-ac-strip Wi-Fi interface

> The Wi-Fi side of the strip: a small REST API on the local network, for when Bluetooth range runs
> out. No cloud: nothing leaves the strip but DHCP and mDNS.

The Bluetooth side is [BLE.md](BLE.md); both drive the same firmware. The integration suite covers
every Wi-Fi build ([TESTING.md](TESTING.md)); what needs a person is in [E2E.md](E2E.md#wi-fi).

## Builds

Wi-Fi ships beside BLE by default; the radios are a build option (`CONFIG_APP_TRANSPORT`):

| `TRANSPORT` | Radios         |
| ----------- | -------------- |
| `ble-wifi`  | both (default) |
| `ble`       | Bluetooth only |
| `wifi`      | Wi-Fi only     |

A second option, `WIFI_AUTH` (Kconfig `APP_WIFI_AUTH`), picks who may write: `open` (the default) or
`hmac`, [signed requests](#signed-requests-hmac). How to build one:
[firmware/README.md](../firmware/README.md#build-variants).

## Wi-Fi modes

| Mode      | What the strip does                                                 |
| --------- | ------------------------------------------------------------------- |
| `none`    | nothing on Wi-Fi — a fresh or factory-reset strip                   |
| `station` | joins your network; retries forever (backing off to once a minute)  |
| `ap`      | runs its own network: open, or WPA2/WPA3 with a password; no router |

**AP mode** takes the router out of the path: the controller joins the strip's network directly, the
way BLE works, at Wi-Fi range. The network is named after the device id unless you name it. The
strip is `192.168.4.1` on it and hands out addresses by DHCP.

**Station mode** joins the network you give it. If that network goes away the strip keeps retrying
and the outlets stay as they are. It never raises a network of its own on the side — jamming your
Wi-Fi must not open a door.

## Setting it up

**Over BLE** (BLE + Wi-Fi builds): no network hop. Pair or connect as for control, then hand the
strip your network ([BLE `wifi`](BLE.md#wifi)):

```sh
art-ac-strip -a <address> wifi station home-wifi   # prompts; waits for the lease, prints the address
```

This is only as private as the BLE mode: `bonded` encrypts the password on the way, `open+hmac-cmd`
signs it but sends it in the clear, `open` lets anyone in range set it. For an `hmac` LAN, an
`open+hmac-cmd` strip already has its key (one secret signs both radios); a `bonded` strip enrolls one
afterwards: hold the button, then `art-ac-strip -a <host> enroll` from your own network.

**Over the setup network** (any Wi-Fi build; AP mode too):

1. Hold the button 2 s. The LED breathes and the strip raises a **setup network** named after itself
   (`art-ac-strip-XXXXXX`, password = the same name) for 5 minutes.
2. Join it. **A phone opens the setup page by itself**: type your network and its password, Join.
   The page shows a wrong password or an unseen network; on success the strip leaves the setup network,
   the phone drops back to its own, and Home Assistant finds the strip there. A laptop that doesn't
   pop it up: browse to `http://192.168.4.1/`. Or pick a mode with the CLI:

   ```sh
   art-ac-strip wifi station home-wifi        # prompts for the password
   art-ac-strip wifi ap                       # open network named after the strip
   art-ac-strip wifi ap --ssid barn --password
   ```

3. A station join answers right away and runs in the background. **Nothing is saved until the strip
   gets an address**; if it fails, `wifi status` says why and the old setting stays. An AP setting
   is saved at once and takes over half a second after the reply.

On an `hmac` strip the CLI also enrolls itself in this step: it sends its secret along (a new one
the first time) and keeps it. The page enrolls nobody: Home Assistant asks for a button hold when it
adds the strip.

The setup network serves only the page, `info`, `wifi`, and `auth/secrets`: the rest of the API
answers `403 setup_network` there, since its password is no secret. It's a captive portal: its DNS
answers every name with `192.168.4.1`, and any other path redirects (`302`) to the page, which is what
makes a phone open it. From your own network, an already-joined
strip stays fully controllable while the window is open.

The window closes on the first of: a station join that gets a lease, a saved AP, an enroll, a short
press, or the 5-minute timeout. Forgot the AP password? Hold the button: the setup network replaces
your AP until the window closes.

## Discovery

The strip announces `_art-ac-strip._tcp` over mDNS as its device id (`art-ac-strip-XXXXXX.local`),
with TXT records:

| Key    | Value                                     |
| ------ | ----------------------------------------- |
| `v`    | API version (`1`)                         |
| `n`    | outlet count                              |
| `sec`  | LAN security: `open` or `hmac`            |
| `fw`   | firmware version                          |
| `name` | the strip's [name](#put-v1name), when set |

The device id comes from the Bluetooth MAC in every build, so a strip has one identity on both
radios. A name is a label beside it: renaming changes neither the id nor the hostname.
`art-ac-strip scan` lists strips found either way; Home Assistant discovers them from the
announcement and sets each up over one radio.

## Trying it with curl

An `open` LAN takes plain requests (`S` is the strip's address, or `art-ac-strip-xxxxxx.local`):

```sh
S=art-ac-strip-a1b2c3.local
curl -s http://$S/v1/ports                                       # every outlet
curl -s -X PUT http://$S/v1/ports/2 -d '{"on":true}'             # outlet 2 on
curl -s -X POST http://$S/v1/ports/2/toggle                      # and back
curl -sN http://$S/v1/events                                     # follow changes; Ctrl-C to stop
```

An `hmac` LAN takes the same reads, but each write is [signed](#signed-requests-hmac). Enroll a
secret once — hold the button until the LED breathes, then:

```sh
SECRET=$(openssl rand -hex 32)                                   # keep it: it's your key
curl -s -X POST http://$S/v1/auth/secrets -d "{\"secret\":\"$SECRET\"}"
```

Then sign each write with this helper (bash or zsh; needs `openssl`):

```sh
hmac() { openssl dgst -sha256 -mac HMAC -macopt "hexkey:$1" -binary | od -An -v -tx1 | tr -d ' \n'; }
signed() {  # signed METHOD PATH [BODY]
  local key counter sig
  key=$(printf '%s' 'art-ac-strip wifi' | hmac "$SECRET")
  counter=$(( $(curl -s http://$S/v1/auth/counter | tr -dc 0-9) + 1 ))
  sig=$(printf '%s\n%s\n%s\n%s' "$1" "$2" "$counter" "$3" | hmac "$key" | cut -c1-32)
  curl -s -X "$1" "http://$S$2" -H "X-Strip-Counter: $counter" -H "X-Strip-Signature: $sig" \
    ${3:+-d "$3"}
}

signed PUT /v1/ports/2 '{"on":true}'
signed POST /v1/ports/2/toggle
```

The counter is read fresh each time, so the helper never trips `409 stale_counter`; a client that
writes often counts up itself instead.

## REST API

Base URL `http://<strip>/v1`. Bodies are JSON. Unknown request fields are ignored; wrong types,
missing required fields, and out-of-range values are rejected. A body must be under 256 bytes plus
16 per outlet (`413` otherwise). Outlets are numbered from 0, as on BLE; arrays carry exactly one
entry per outlet.

### Signed requests (`hmac`)

An `hmac` strip takes writes — every `PUT`, `POST`, and `DELETE` — only when they're signed with a
secret it has enrolled. Reads stay open, as on BLE. Two headers carry the signature:

```
X-Strip-Counter:   124
X-Strip-Signature: hex(HMAC-SHA256(wifi_key, METHOD \n path \n counter \n payload)[:16])
```

- `wifi_key` is `HMAC-SHA256(secret, "art-ac-strip wifi")`. BLE signs with the secret itself, so a
  message signed for one radio never verifies on the other.
- `path` is the request path as sent (`/v1/ports/2/toggle`); `counter` is its canonical decimal text
  (no leading zeros, at most `2^64 − 1`). The signature is exactly 32 hex digits, either case.
- `payload` is the body's exact bytes (none for a bodyless write) — the strip checks them before
  parsing, so there's no JSON canonicalisation. An OTA upload signs the SHA-256 of its image
  instead, which it declares up front in `X-Strip-Image-Digest` (64 hex digits).
- `counter` must beat the highest the strip has honoured, on **either radio**: BLE `open+hmac-cmd`
  and the LAN share one secret table and one counter, so nothing replays across them. Read it from
  `GET /v1/auth/counter` and count up; after `409 stale_counter`, read it again.
- A missing, malformed, or wrong signature is `401 bad_signature`; nothing happens.

Wi-Fi changes go through unsigned while the button window is open — that's how a strip is set up
before anyone is enrolled.

### `GET /v1/auth/counter` · `POST /v1/auth/secrets`

`hmac` only. `auth/counter` answers `{"counter":"124"}` — a string, so JavaScript keeps every digit.

`auth/secrets` enrolls `{"secret":"<64 hex>"}` and answers `{"enrolled":true}`. Only the button
window admits one (`403 window_closed` otherwise), and it closes the window, one credential per
press as on BLE; re-sending a known secret is a no-op. A full table evicts the oldest secret unless
the build turns that off (`409 table_full`).

### `GET /v1/info`

```json
{
  "version": 1,
  "ports": 6,
  "id": "art-ac-strip-a1b2c3",
  "name": "Grow lights",
  "firmware": "1.4.0",
  "security": "open"
}
```

`name` is `null` until one is set.

### `PUT /v1/name`

`{"name":"Grow lights"}` names the strip; `{"name":null}` clears it. A name is 1–32 bytes of UTF-8
without control or format (Unicode Cf) characters; an empty string is `400 bad_request` (clear with
`null`). The reply is `GET /v1/info`. The same name reads and writes over BLE ([`name`](BLE.md#name)) and rides in the
mDNS TXT.

### `GET` / `PUT /v1/ports`

```json
{ "on": [true, false, false, true, false, false] }
```

`PUT` sets every outlet at once; the reply is the new state.

### `PUT /v1/ports/{n}` · `POST /v1/ports/{n}/toggle`

`PUT` takes `{"on":true}`; `toggle` takes no body. Both reply with all outlets, as `GET /v1/ports`.
An outlet past the last → `404 no_such_port`.

### `GET` / `PUT /v1/policy`

What each outlet does at power-up:

```json
{ "system": "last", "ports": ["on", "inherit", "off", "last", "inherit", "inherit"] }
```

| Value     | At power-up                                           |
| --------- | ----------------------------------------------------- |
| `off`     | off                                                   |
| `on`      | on                                                    |
| `last`    | as it was at power loss                               |
| `inherit` | follow `system` — outlets only; `system` can't be one |

`PUT` replaces both members; the reply is the new policy.

### `GET /v1/events`

A [server-sent events](https://html.spec.whatwg.org/multipage/server-sent-events.html) stream: the
current outlets and policy first, then each change, with the same JSON as `GET /v1/ports` and
`GET /v1/policy`. A comment line every 15 s keeps idle links alive.

```
event: ports
data: {"on":[true,false,false,true,false,false]}

event: policy
data: {"system":"last","ports":["on","inherit","off","last","inherit","inherit"]}

: keepalive
```

Each event carries the state when it was sent, so a burst of changes may arrive as fewer events, but
the last one is always current. At most 3 streams at once (`CONFIG_APP_REST_MAX_STREAMS`); past
that, `503 too_many_streams`. A stream that stops taking data is closed, and the strip may close an
idle one to serve a new client — reconnect and the snapshot catches you up.

Debug builds add events on request, `?include=log,debug` (either or both; `400 bad_request` for one
the build doesn't have):

- `debug` — the [`/v1/debug`](#get--post-v1debug-debug-builds) state, on open and on each change.
- `log` — the firmware log, a `data:` line per log line. The strip's first log stream starts with
  the backlog since boot (as much as the ring holds); later ones join live.

```
event: log
data: I (1234) wifi: connected ip=192.168.1.10
data: I (1240) rest: listening port=80
```

### `POST /v1/ota` · `POST /v1/reboot`

`ota` takes the raw image as the body, with a `Content-Length` (no chunked uploads); the upload may
pause for up to 30 s. The strip writes it to the inactive slot, validates it, and answers `{"staged":true}`; the running firmware is
untouched until `reboot`, which answers `{"rebooting":true}` and restarts half a second later. An
upload cut short or refused leaves the strip running what it ran, though it may have overwritten an
image staged earlier and not yet booted.

One update at a time across both radios: while a BLE update is open, `ota` answers `409 ota_busy`. A
bad image is `400 bad_image`; one empty or larger than the slot, `413 too_large`.

On an `hmac` strip the signature and counter cover the declared digest, so a forged or replayed
upload is refused before a byte is written. Once the image is in, it must hash to that digest before
it can boot (`400 bad_image` otherwise).

### `GET` / `POST /v1/debug` (debug builds)

The test hooks of [BLE `debug`](BLE.md#debug-test-hooks-debug-builds), over the LAN. A deliberate
backdoor: open and unsigned in every mode, setup network included.

`GET` answers the observable state:

```json
{ "led": "BREATHE", "window": "open" }
```

`POST {"command":"button 1500"}` runs a command and answers the state: `button <1–60000 ms>` (an
injected hold through the real gesture handling), `reboot`, or `factory` (wipe, then reboot).
`reboot` and `factory` run half a second later, so the reply gets out. Unknown or malformed →
`400 bad_request`; one of them while another is pending → `409 action_pending`.

### `GET /v1/wifi`

```json
{
  "mode": "station",
  "state": "connected",
  "setup": false,
  "window": false,
  "ssid": "home-wifi",
  "ip": "192.168.1.10",
  "clients": 0,
  "rssi": -55,
  "error": null
}
```

| Field     | Meaning                                                                                                 |
| --------- | ------------------------------------------------------------------------------------------------------- |
| `mode`    | `none`, `station`, `ap`                                                                                 |
| `state`   | `idle`, `joining`, `connected`, `retrying`, `serving` (running its AP)                                  |
| `setup`   | the setup network is up                                                                                 |
| `window`  | the button window is open: Wi-Fi changes go through unsigned (debug builds can have `setup` without it) |
| `ssid`    | network joined, being joined, or served; `null` when none                                               |
| `ip`      | the strip's address — its lease, or `192.168.4.1` in AP mode; else `null`                               |
| `clients` | devices joined to the strip's own network                                                               |
| `rssi`    | signal in dBm while connected as a station; else `null`                                                 |
| `error`   | why the last join failed: `auth_failed`, `ssid_not_found`, `join_failed`, `storage_failed`; else `null` |

### `PUT /v1/wifi`

```json
{ "mode": "station", "ssid": "home-wifi", "psk": "hunter22" }
{ "mode": "ap", "ssid": "barn", "psk": "hunter22" }
```

`ssid` is up to 32 bytes; `psk` is empty (open) or 8–63 bytes. In AP mode both may be left out: the
name defaults to the device id and the network is open. On an `hmac` strip, `"secret":"<64 hex>"`
enrolls a client in the same step — window only, like `auth/secrets`, but it leaves closing the
window to the Wi-Fi change. The credentials are checked first; a window admits one secret, so a
different one after it is `403 window_closed`. A change that then fails (`404`, `500`) keeps the
secret: retry with the same one.

- `station` → `202` with the status; the join runs on. A network out of range → `404 ssid_not_found`,
  nothing changed. A join that fails later keeps the old setting, and `error` says why until a join
  succeeds.
- `ap` → `200` with the status; the strip switches half a second later, so the reply gets out.

### `DELETE /v1/wifi`

Back to `none` and the saved settings erased. `200` with the status; applied half a second later,
like `ap`, but it leaves the window open.

### Errors

```json
{ "error": "ssid_not_found", "detail": null }
```

| Status | `error`                       | When                                                                         |
| ------ | ----------------------------- | ---------------------------------------------------------------------------- |
| `400`  | `bad_request`                 | malformed JSON, wrong types, bad lengths                                     |
| `400`  | `bad_image`                   | the uploaded firmware failed validation                                      |
| `401`  | `bad_signature`               | `hmac`: a write without a valid signature                                    |
| `403`  | `setup_network`               | the API beyond `info`, `wifi`, `auth/secrets`, over the setup network        |
| `403`  | `window_closed`               | `hmac`: enrolling outside the button window, or a second secret in one       |
| `404`  | `ssid_not_found`              | no such network in range                                                     |
| `404`  | `no_such_port`                | outlet index past the last, or a malformed `/v1/ports/…` path                |
| `409`  | `ota_busy`                    | a firmware update is already running over BLE                                |
| `409`  | `action_pending`              | debug builds: another command is already on its way                          |
| `409`  | `stale_counter`               | `hmac`: the counter isn't above the last honoured; re-read it                |
| `409`  | `table_full`                  | `hmac`: no room for another secret (eviction turned off)                     |
| `413`  | `too_large`                   | body at the limit (256 B + 16 per outlet) or over; an image empty or too big |
| `500`  | `storage_failed`              | settings (or the `hmac` counter) couldn't be saved; nothing changed          |
| `500`  | `internal`                    | the strip couldn't encode its reply                                          |
| `500`  | `hardware_failed`             | a relay didn't switch (state rolled back), or a reboot couldn't be scheduled |
| `500`  | `flash_failed`, `no_ota_slot` | the update couldn't be written; the strip runs on                            |
| `503`  | `too_many_streams`            | all event streams in use (3 by default)                                      |

A route the build doesn't have — `/v1/auth/*` on an `open` strip, `/v1/debug` on a release one —
gets the HTTP server's own plain `404` or `405`, not JSON. On the setup network an unknown path
redirects to the setup page instead.

## Security

The short version (the long one is [SECURITY.md](SECURITY.md#lan-wi-fi-builds)):

- An `open` strip lets **anyone who can reach it control it and change its Wi-Fi**. In AP mode that's
  anyone in radio range of an open AP — set a password.
- An `hmac` strip takes writes only from enrolled clients, and only once. It's authentication, not
  secrecy: plain HTTP, so anyone on the network sees outlet states and commands. The secret crosses
  the link once, in the clear — enroll when nobody's listening.
- The setup network's password is its name: a lock with the key taped to it. The button and the short
  window are what guard setup.
