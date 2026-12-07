# Wi-Fi plan

Add Wi-Fi next to BLE so the strip works beyond Bluetooth range. **In progress** — code and host
tests done for LAN `open` and `hmac`, hardware tests pending; see the
[checklist](#scope-and-checklist). Agreed except the [open questions](#open-questions). Tracked in
[TODO.md](TODO.md).

## The idea

- A strip ships with BLE, Wi-Fi, or both (`APP_TRANSPORT` = `BLE` / `WIFI` / `BLE_WIFI`).
- Wi-Fi speaks REST + JSON, plus an SSE stream for live updates.
- Both transports call the same internal API, so the firmware logic is written once.
- Two Wi-Fi modes: **station** joins your network; **AP** runs the strip's own network, no router.
- A fresh strip does nothing on Wi-Fi until its button is held.
- Clients find the strip over mDNS. CLI and Home Assistant support both transports.
- OTA works over both.

Station mode trades reliability for range: if the router is down, a Wi-Fi-only strip is unreachable
(outlets keep their state). AP mode takes the router out of the path — the controller joins the
strip directly, the way BLE works, at Wi-Fi range. Everything stays local — no cloud, nothing
outbound but DHCP and mDNS. The LAN isn't trusted either, which is why LAN `hmac` exists.

## Firmware

```
BLE bytes ── ble_proto ──┐
                         ├──► api ──► ports · auth · ota · config · pairing · wifi
HTTP JSON ── rest_json ──┘
```

- `api` — typed calls (`api_ports_set`, `api_policy_get`, `api_enroll`, `api_ota_*`, …), events, and
  one error enum each transport maps to its own codes.
- `pairing` — the button window, no longer BLE-only.
- `auth` — HMAC check over whatever bytes a transport signs; one secret table and **one counter**
  shared by both transports, so a command can't be replayed across them.
- `wifi` — station, setup network, reconnects, mDNS.
- `rest` / `rest_json` — HTTP server and JSON codec.

Security is set per transport: BLE keeps its modes, LAN gets `open` or `hmac`.

The BLE wire contract doesn't change. The partition table doesn't either — the Wi-Fi image (~1.2 MB)
fits the 1.8 MB slot, so an existing strip can move to Wi-Fi by BLE OTA.

cJSON and mDNS aren't in IDF 6 anymore; they come from the component registry.

This changes [BLE_REFACTOR.md](BLE_REFACTOR.md) slightly: `ble_pairing` becomes `pairing`, and
`auth` stays its own module.

## REST API

| Endpoint                          | Body / response                                        |
| --------------------------------- | ------------------------------------------------------ |
| `GET /v1/info`                    | `{"version":1,"ports":6,"id":"art-ac-strip-abc123",…}` |
| `GET` / `PUT /v1/ports`           | `{"on":[true,false,…]}`                                |
| `PUT /v1/ports/{n}`               | `{"on":true}`                                          |
| `POST /v1/ports/{n}/toggle`       | —                                                      |
| `GET` / `PUT /v1/policy`          | `{"system":"last","ports":["on","inherit",…]}`         |
| `GET /v1/events`                  | SSE stream                                             |
| `GET` / `PUT` / `DELETE /v1/wifi` | status · set mode · forget — [modes](#wi-fi-modes)     |
| `GET /v1/auth/counter`            | `{"counter":"124"}` — `hmac` only                      |
| `POST /v1/auth/secrets`           | `{"secret":"<64 hex>"}` — `hmac` only, window only     |
| `POST /v1/ota`                    | raw image                                              |
| `POST /v1/reboot`                 | —                                                      |
| `GET` / `POST /v1/debug`          | debug builds only                                      |

- Writes return the full new state.
- Unknown fields are ignored; wrong types or values are rejected.
- Errors look like `{"error":"no_such_port","detail":null}`.
- The counter is a decimal string, so it survives JavaScript.

**Events.** `GET /v1/events` sends the current `ports` and `policy` first, then every change, plus a
keepalive every ~15 s. Debug builds can add `?include=log,debug`. At most 3 streams at once.

**HMAC.** In `hmac` mode, writes carry two headers:

```
X-Strip-Counter:   124
X-Strip-Signature: hex(HMAC-SHA256(secret, METHOD \n path \n counter \n body)[:16])
```

The strip checks the raw bytes before parsing, so there's no JSON canonicalisation. OTA signs a hash
of the image and is checked before the new image is activated.

## Wi-Fi modes

| Mode      | What the strip does                                      | Saved settings            |
| --------- | -------------------------------------------------------- | ------------------------- |
| `none`    | nothing on Wi-Fi (a fresh strip)                         | —                         |
| `station` | joins your network; retries forever when it's gone       | network name and password |
| `ap`      | runs its own network; open unless you give it a password | network name and password |

The AP network defaults to the device id as its name. With a password it's WPA2/WPA3 mixed, so older
clients still join. `SOLID` LED in AP mode means at least one device is joined.

**Setting it up.** Hold the button 2 s: the LED breathes and the strip raises a setup network named
after itself (WPA2/WPA3, password = the name) for 5 minutes. Join it and send one of:

- `PUT /v1/wifi {"mode":"station","ssid","psk"}` — unknown network → `404`; otherwise `202` and the
  strip tries to join. **Nothing is saved until the join works**; on failure `GET /v1/wifi` says why
  and the old setting stays.
- `PUT /v1/wifi {"mode":"ap","ssid"?,"psk"?}` — saved at once; the strip switches after replying.
- `DELETE /v1/wifi` — back to `none`.

In `hmac` mode, add `"secret"` to enroll a client in the same step.

**Who may change it.** Any authorized LAN client, at any time; the button window bypasses
authorization. Phase 1 (`open`) authorizes everyone on the network — the same people who can already
switch the outlets. Phase 2 (`hmac`) needs a signed request, or the window. During the window the
setup network serves only `info`, `wifi`, and `auth/secrets`.

**Only one AP at a time.** In AP mode a button press swaps your AP for the setup network until the
window closes, so a forgotten AP password is recoverable. Switching from AP to station keeps the AP
up during the trial join; if it fails, the strip stays in AP mode.

**No fallback.** A station strip **never raises a network by itself** — otherwise jamming your Wi-Fi
would open a door. When the router goes away it retries forever (backing off to once a minute) and
outlets stay as they are. Changed the router password? Hold the button and set it again.

LED: `SOLID` means connected (a BLE client, a Wi-Fi lease, or a device on the strip's AP); `OFF`
means not. No new patterns.

As today, one credential per button press: a bond, an enroll, or a Wi-Fi change closes the window.

## Discovery

- mDNS `_art-ac-strip._tcp`, named by device id, with version, port count, security mode, firmware.
- Device id comes from the BLE MAC in every build, so Home Assistant sees one strip on both
  transports.
- BLE adverts gain a "window open" bit, so a client can find the strip you just pressed.

## OTA

BLE OTA stays as is. LAN OTA is one `POST /v1/ota` through the same `ota` module. To test on
hardware: OTA over each transport while the other is active, and the path BLE-only → `BLE_WIFI` →
`WIFI`.

## Clients

CLI and Home Assistant get one `Strip` interface with two implementations, `BleStrip` and
`LanStrip`. Everything above it is transport-agnostic.

- **CLI:** `--address` or `--host`; `scan` shows both; `wifi station` / `wifi ap` configure the
  strip from its setup network.
- **Home Assistant:** discovered over zeroconf, live updates from the event stream. Wi-Fi setup
  happens outside HA, since the HA host can't switch networks.

## Integration tests

Your settings live in `e2e/e2e.toml` (gitignored), copied from `e2e/e2e.example.toml`:

```toml
[strip]
ble_address = "AA:BB:CC:DD:EE:FF"
host = ""            # empty → find via mDNS

[wifi]
ssid = "bench-iot"
psk  = "…"
```

- Env vars override it (`E2E_STRIP_BLE_ADDRESS`, `E2E_WIFI_SSID`, `E2E_WIFI_PSK`).
- A Wi-Fi build without `[wifi]` fails at startup. The password never shows up in output.
- Tests run over every transport the build has.
- Debug builds raise the setup network at boot while unprovisioned (no window: Wi-Fi changes still
  need one). Tests rejoin over BLE `wifi` after a factory reset, without a button press or the host
  leaving its network.
- New tests:
  - joining (good password, wrong password, unknown network) and reconnecting after the router
    drops;
  - signed, unsigned, and replayed LAN writes, including replay across transports;
  - the event stream;
  - LAN OTA.

## Docs to update

- `WIFI.md`: the REST spec — done.
- Done: `BLE.md`, README, and firmware README drop "no Wi-Fi"; README LED meaning and build options.

## Open questions

1. **Setup network security** — decided: WPA2/WPA3 mixed, password = network name, so sniffers can't
   read your Wi-Fi password. Needs a hardware check.
2. **No automatic network after joining** — decided: button only, in both modes.
3. **LAN reads in `hmac` mode** — decided: open, like BLE. Signing them would cost a counter per
   read.
4. **Home Assistant.** Proposed: pick one transport per strip. Automatic failover is the
   alternative.
5. **Enrolling over the LAN** — decided: allowed during the button window, so HA can enroll itself.
   The secret crosses the LAN once.

## Risks

- RAM with BLE, Wi-Fi, HTTP, and mDNS together — measure.
- BLE and Wi-Fi share one radio — measure latency and OTA speed.
- Light sleep (on today) may slow Wi-Fi responses — turn it off for Wi-Fi builds if so.
- The provisioning client can get dropped when the strip changes channel — the CLI waits on mDNS.

## Scope and checklist

**Phase 1 — LAN `open`.** Everything except HMAC: no `auth/*` endpoints, no signed requests. Write
the code and host unit tests now; hardware tests come later on a plain ESP32-C3 dev board.

**Phase 2 — LAN `hmac`.** Added on top once phase 1 works on hardware.

Each group below lands as one commit — firmware, CLI, hass, tests, and docs together — and leaves
`make` green in `firmware/`, `cli/`, and `hass/`. Every new `main/*.c` gets its own host test (the
coverage gate demands it).

### Phase 1

**1. Refactor — no behaviour change**

- [x] `api`: typed calls, events, `api_err_t`; `ble.c` goes through it. `test_api.c`.
- [x] `pairing`: the button window out of `ble.c` — timeout, observers, LED. `test_pairing.c`.
- [x] Kconfig renamed transport-neutral: `APP_PAIRING_WINDOW_SEC`, `APP_CANCEL_PAIRING_ON_PRESS`.
- [x] Existing firmware tests pass; BLE `bonded`, `open`, and `open+hmac-cmd` builds compile.

The Python `Strip` interface moves to group 4, where `LanStrip` gives it a second implementation,
and `e2e.toml` to group 7. `ble_proto` keeps its ATT constants — `ble.c` already maps `api_err_t`.

**2. Builds**

- [x] Kconfig: `APP_TRANSPORT` (`BLE` / `WIFI` / `BLE_WIFI`) with derived `APP_HAS_BLE` /
      `APP_HAS_WIFI`; `APP_WIFI_AUTH` (`open` only for now), `APP_SETUP_WINDOW_SEC`,
      `APP_REST_MAX_STREAMS`. BLE options depend on `APP_HAS_BLE`.
- [x] CMake compiles only the selected transport's sources. Requirements stay unconditional — IDF
      resolves them before sdkconfig loads.
- [x] `sdkconfig.transport-wifi` and `sdkconfig.transport-ble-wifi` fragments.
- [x] `main/idf_component.yml` with `espressif/mdns` + `espressif/cjson`; `dependencies.lock`
      committed, `managed_components/` ignored.
- [x] All five builds compile (BLE `bonded`, `open`, `open+hmac-cmd`, plus `wifi`, `ble_wifi`).

Host tests fetch upstream cJSON 1.7.19, pinned by hash (Espressif's `1.7.19~2` only adds print-side
hardening).

**3. Join Wi-Fi**

- [x] `wifi_sm`: pure state machine — idle, joining, connected, retrying, plus whether the setup
      network is up; 3 tries for new credentials; backoff 1 s → 60 s; save only after the first
      lease; never reopen setup on its own; debug-build auto setup (`CONFIG_APP_WIFI_AUTO_SETUP`).
      `test_wifi_sm.c`.
- [x] `wifi`: `esp_wifi` / `esp_netif` glue, setup network, credentials in NVS, mDNS with TXT.
      `test_wifi.c`, with `esp_wifi` / `esp_netif` / `esp_event` / `mdns` stubs.
- [x] LED `SOLID` while BLE or Wi-Fi is connected (one source per link); `BREATHE` while the setup
      window is open (300 s in Wi-Fi builds).
- [x] BLE advert "window open" bit (settings bit 1); CLI `scan` shows it.
- [x] `rest` serving `info` and `wifi` (status, join, forget), with the `rest_json` codec for both.
      `test_rest.c`, `test_rest_json.c`.
- [x] CLI: `wifi status | forget [--host]`, mDNS in `scan` (`lan_client.py`: `aiohttp` +
      `zeroconf`).
- [x] Docs framing: README, `BLE.md`, and the firmware README stop calling Wi-Fi a non-goal.
- [x] Docs: `WIFI.md` (modes, setup, discovery, `info` / `wifi`), README and firmware README build
      options.

**3b. Wi-Fi modes**

- [x] `wifi_sm`: saved mode `none` / `station` / `ap`; the AP is reconciled (setup during the
      window, else the saved AP, else off); AP → station keeps the AP up until the lease.
      Authorization moved out to `rest`.
- [x] `wifi`: one saved record `{mode, ssid, psk}`; AP WPA2/WPA3 mixed or open; AP clients drive the
      LED; AP changes and forget apply 500 ms after the reply.
- [x] `rest_json` / `rest`: `mode` in `PUT /v1/wifi` (`station` → `202`, `ap` → `200`), `mode` and
      `clients` in the status, `500 storage_failed`; no window check in phase 1.
- [x] CLI: `wifi station <ssid> [--open]`, `wifi ap [--ssid] [--password]` (passwords prompted).

**4. LAN control**

- [x] `rest_json`: encode/decode `ports`, `policy`; ignore unknown fields, reject bad types.
- [x] `rest`: `ports`, `ports/{n}`, `toggle`, `policy`; error mapping; buffers and stack sized by N.
- [x] The setup network serves only `info`, `wifi`, and `auth/secrets` (`403 setup_network`);
      decided by the address the request came in on, unknown = refused while it's up.
- [x] Events: snapshot first, fan-out, keepalive, 3-stream cap, drop dead streams (`rest_sse`).
- [x] Debug builds: `/v1/debug`, `log` / `debug` events.
- [x] CLI: `Strip` protocol (`strip.py`), met by today's `StripClient` as is and by `LanStrip`
      (`aiohttp` + event stream); global `--host`; tests against a local test server.
- [x] The same `Strip` split in hass (group 6).
- [x] Docs: `WIFI.md` covers info, wifi, ports, policy, events; `SECURITY.md` LAN section;
      `CLAUDE.md` names both specs.

**5. LAN OTA**

- [x] `POST /v1/ota` streams into `ota`; aborts cleanly on a short or bad image. Tests with the
      `ota` fake. `POST /v1/reboot` applies it.
- [x] `ota` sessions have an owner: a transport's own re-begin restarts, the other gets `BUSY`.
- [x] CLI `ota --host`.
- [x] LED double-blink during a LAN update: `led_set_ota` is per link, like `led_set_connected`.

**6. Home Assistant over LAN**

- [x] `Strip` base for the entities (`strip.py`); `StripDevice` (BLE) and `LanStripDevice` (REST +
      event stream, reconnect with backoff, unknown while down) implement it. Tests.
- [x] Zeroconf discovery and config flow (follows a new address), LAN setup in `__init__`, one
      transport per strip (the device id is the BLE address's last three bytes). Tests.

**7. Hardware — plain ESP32-C3 board**

- [ ] No relays, LED, or button wired: drive with debug hooks, check via debug state.
- [ ] `e2e.toml` + example (replaces `STRIP_ADDR`), env overrides, tests over every transport the
      build has.
- [ ] Joining: good password, wrong password, unknown network; router drop and return.
- [ ] Control and events over LAN; LAN OTA; BLE-only → `BLE_WIFI` → `WIFI` over the air.
- [ ] Measure: free RAM, BLE/Wi-Fi coexistence, response time with light sleep.
- [ ] Settle open questions 1 and 2.

### Phase 2 — LAN `hmac`

- [x] `auth` verifies any transport's signed bytes; one counter for both transports.
- [x] Request headers, `auth/counter`, `auth/secrets`, `secret` in `PUT /v1/wifi`.
- [x] Signed OTA, checked before the new image is activated.
- [x] CLI and hass sign requests; tests including cross-transport replay.
- [x] `SECURITY.md` and `WIFI.md` updated.
- [ ] Hardware tests (with group 7).
- [x] Settle open questions 3 and 5.
