# Wi-Fi plan

Add Wi-Fi next to BLE so the strip works beyond Bluetooth range. **Not started** — LAN `open` first,
`hmac` after; see the [checklist](#scope-and-checklist). Agreed except the
[open questions](#open-questions). Tracked in [TODO.md](TODO.md).

## The idea

- A strip ships with BLE, Wi-Fi, or both (`APP_TRANSPORT` = `BLE` / `WIFI` / `BLE_WIFI`).
- Wi-Fi speaks REST + JSON, plus an SSE stream for live updates.
- Both transports call the same internal API, so the firmware logic is written once.
- Joining Wi-Fi happens only after a button press, through a temporary setup network.
- Clients find the strip over mDNS. CLI and Home Assistant support both transports.
- OTA works over both.

Wi-Fi trades reliability for range: if the router is down, a Wi-Fi-only strip is unreachable
(outlets keep their state). Everything stays on the LAN — no cloud, nothing outbound but DHCP and
mDNS. The LAN isn't trusted either, which is why LAN `hmac` exists.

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
| `GET` / `PUT /v1/policy`          | `{"system":"last_state","ports":["on","inherit",…]}`   |
| `GET /v1/events`                  | SSE stream                                             |
| `GET` / `PUT` / `DELETE /v1/wifi` | status · join (setup network only) · forget            |
| `GET /v1/auth/counter`            | `{"counter":"124"}` — `hmac` only                      |
| `POST /v1/auth/secrets`           | `{"secret":"<64 hex>"}` — `hmac` only, window only     |
| `POST /v1/ota`                    | raw image                                              |
| `POST /v1/reboot`                 | —                                                      |
| `GET` / `POST /v1/debug`          | debug builds only                                      |

- Writes return the full new state.
- Unknown fields are ignored; wrong types or values are rejected.
- Errors look like `{"error":"bad_port","detail":"port 7 ≥ 6"}`.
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

## Joining Wi-Fi

1. Press the button. The LED breathes and the strip opens a setup network named after itself, for 5
   minutes.
2. Join it and send `PUT /v1/wifi {"ssid","psk"}`. In `hmac` mode, add `"secret"` to enroll a client
   in the same step.
3. Unknown network → `404` right away. Otherwise `202`, and the strip tries to join.
4. **Nothing is saved until the join works.** On failure the setup network stays up and
   `GET /v1/wifi` says why. On success the settings are saved and the setup network closes.

The setup network only serves `info`, `wifi`, and `auth/secrets`. The button is what protects it. No
reboots.

Once joined, the strip **never reopens the setup network by itself** — otherwise anyone could jam
your Wi-Fi and grab the strip. When the router goes away it retries forever (backing off to once a
minute) and outlets stay as they are. Changed the router password? Press the button and set it
again.

LED: `SOLID` means connected (a BLE client or Wi-Fi); `OFF` means not. No new patterns.

As today, one credential per button press: a bond, an enroll, or a Wi-Fi join closes the window.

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

- **CLI:** `--addr` or `--host`; `scan` shows both; `wifi set` joins the setup network, sends the
  credentials, and waits for the strip on mDNS.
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
- Debug builds open the setup window at boot while unprovisioned, so tests recover after a factory
  reset without a button press.
- New tests:
  - joining (good password, wrong password, unknown network) and reconnecting after the router
    drops;
  - signed, unsigned, and replayed LAN writes, including replay across transports;
  - the event stream;
  - LAN OTA.

## Docs to update

- `LAN.md` (new): the REST spec.
- `SECURITY.md`: a LAN section.
- `BLE.md`: drop "no Wi-Fi".
- `CLAUDE.md`: name both specs.
- README: the LED meaning.

## Open questions

1. **Setup network security.** Proposed: WPA3 with the network name as password — sniffers can't
   read your Wi-Fi password. Fully open is simpler but leaks it. Needs a hardware check.
2. **No automatic setup network after joining** — proposed: yes, button only.
3. **LAN reads in `hmac` mode** (phase 2). Proposed: open, like BLE. Signing them costs a counter
   per read.
4. **Home Assistant.** Proposed: pick one transport per strip. Automatic failover is the
   alternative.
5. **Enrolling over the LAN** (phase 2). Proposed: allowed after a button press, so HA can enroll
   itself. The secret crosses the LAN once. The alternative is setup network only.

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

- [ ] `api`: typed calls, events, `api_err_t`; `ble.c` goes through it. `test_api.c`.
- [ ] `pairing`: the button window out of `ble.c` — timeout, one credential per window.
      `test_pairing.c`.
- [ ] `ble_proto` stops knowing ATT codes; `ble.c` maps `api_err_t`.
- [ ] CLI and hass: `Strip` interface + `BleStrip` wrapping today's code.
- [ ] Existing firmware, CLI, and hass tests pass unchanged.

**2. Builds**

- [ ] Kconfig: `APP_TRANSPORT` (`BLE` / `WIFI` / `BLE_WIFI`), `APP_LAN_SECURITY` (`open` only for
      now), `APP_PAIRING_WINDOW_SEC` (renamed), `APP_SETUP_WINDOW_SEC`, `APP_REST_MAX_STREAMS`.
- [ ] CMake compiles only the transport modules the build selects; `sdkconfig` fragments per
      transport.
- [ ] `main/idf_component.yml` with `espressif/mdns` + `espressif/cjson`; commit
      `dependencies.lock`.
- [ ] Host tests build cJSON from source; stubs for `esp_wifi`, `esp_netif`, `esp_http_server`,
      `mdns`.
- [ ] All three builds compile.

**3. Join Wi-Fi**

- [ ] `wifi_sm`: pure state machine — unprovisioned, setup, joining, connected, retrying; backoff to
      60 s; save only after the first join; never reopen setup on its own; debug-build auto setup.
      Table-driven `test_wifi_sm.c`.
- [ ] `wifi`: `esp_wifi` / `esp_netif` glue, setup network, credentials in NVS, mDNS with TXT.
      `test_wifi.c`.
- [ ] LED `SOLID` when connected; `BREATHE` while the setup window is open.
- [ ] BLE advert "window open" bit.
- [ ] `rest` serving `info` and `wifi` (status, join, forget); setup network serves only those.
- [ ] CLI: `wifi set`, `wifi status`, mDNS in `scan`.
- [ ] Docs: `LAN.md` (provisioning part), `BLE.md` drops "no Wi-Fi", README build options.

**4. LAN control**

- [ ] `rest_json`: encode/decode `info`, `ports`, `policy`, `wifi`, errors; ignore unknown fields,
      reject bad types. `test_rest_json.c`.
- [ ] `rest`: `ports`, `ports/{n}`, `toggle`, `policy`; error mapping. `test_rest.c`.
- [ ] Events: snapshot first, fan-out, keepalive, 3-stream cap, drop dead streams.
- [ ] Debug builds: `/v1/debug`, `log` / `debug` events.
- [ ] CLI: `LanStrip` (`aiohttp` + event stream), `--host`; tests against a local test server.
- [ ] Docs: `LAN.md` complete, `SECURITY.md` LAN section (open = anyone on the LAN), `CLAUDE.md`
      names both specs.

**5. LAN OTA**

- [ ] `POST /v1/ota` streams into `ota`; aborts cleanly on a short or bad image. Tests with the
      `ota` fake.
- [ ] CLI `ota --host`.

**6. Home Assistant over LAN**

- [ ] `LanStrip`, zeroconf discovery, one transport per strip, live updates from events. Tests.

**7. Hardware — plain ESP32-C3 board**

- [ ] No relays, LED, or button wired: drive with debug hooks, check via debug state.
- [ ] `e2e.toml` + example, env overrides, tests over every transport the build has.
- [ ] Joining: good password, wrong password, unknown network; router drop and return.
- [ ] Control and events over LAN; LAN OTA; BLE-only → `BLE_WIFI` → `WIFI` over the air.
- [ ] Measure: free RAM, BLE/Wi-Fi coexistence, response time with light sleep.
- [ ] Settle open questions 1 and 2.

### Phase 2 — LAN `hmac`

- [ ] `auth` verifies any transport's signed bytes; one counter for both transports.
- [ ] Request headers, `auth/counter`, `auth/secrets`, `secret` in `PUT /v1/wifi`.
- [ ] Signed OTA, checked before the new image is activated.
- [ ] CLI and hass sign requests; tests including cross-transport replay.
- [ ] `SECURITY.md` and `LAN.md` updated; hardware tests.
- [ ] Settle open questions 3 and 5.
