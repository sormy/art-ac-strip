# art-ac-strip — Home Assistant integration

Exposes the six outlets of an [art-ac-strip](../README.md) as Home Assistant **switch** entities
over BLE.

- Auto-discovered by name (`art-ac-strip-*`).
- State comes from the advertised status byte — no BLE connection is held open. A short connection
  is opened only to switch an outlet.
- Talks through Home Assistant's own Bluetooth (local adapter or ESPHome proxy).
- Uses only stable HA APIs, so it survives HA updates.

## Requirements

- Home Assistant 2026.1+ with the Bluetooth integration set up.
- Control needs a **bonded** link (firmware default `bonding_required`). Home Assistant cannot
  initiate BLE pairing, so you must bond the strip to the host's Bluetooth adapter **once, before
  adding it** — see [Bonding](#bonding) below. This needs a **local adapter** (not an ESPHome proxy,
  which can't carry bonding). For a proxy-only setup, build the firmware with
  `CONFIG_APP_BLE_SECURITY=open`. See [docs/BLE.md](../docs/BLE.md).

## Bonding

Run **once** before adding the integration. Requires SSH access to the HA host with key auth (no
password), and `bluetoothctl` on the host (present on HA OS).

```sh
make bond              # uses HOST=root@homeassistant; auto-detects the strip
# make bond MAC=40:4C:CA:F4:E5:A2   # if auto-detect can't find it
```

When prompted, **hold the strip's button ~2 s** so the LED breathes (opens the 60 s pairing window);
the script registers a Just-Works agent and retries `pair` + `trust` until the bond sticks. `trust`
makes BlueZ reconnect automatically, and the bond persists across reboots. A firmware factory-reset
wipes bonds — re-run `make bond` if you reset the strip.

## Install (manual)

Run on the Home Assistant host, from your config directory (the one with `configuration.yaml`):

```sh
cd /config   # or wherever configuration.yaml lives
mkdir -p custom_components
git clone --depth 1 --filter=blob:none --sparse https://github.com/art-sormy/art-ac-strip /tmp/art-ac-strip
git -C /tmp/art-ac-strip sparse-checkout set hass/custom_components/art_ac_strip
cp -r /tmp/art-ac-strip/hass/custom_components/art_ac_strip custom_components/
rm -rf /tmp/art-ac-strip
ha core restart   # HA OS / Supervised; otherwise restart from the UI
```

Then confirm the auto-discovered **art-ac-strip** under _Settings → Devices & services_ (or _Add
integration → art-ac-strip_).

## Update

Re-pull the folder, overwriting the installed copy, then restart:

```sh
cd /config
git clone --depth 1 --filter=blob:none --sparse https://github.com/art-sormy/art-ac-strip /tmp/art-ac-strip
git -C /tmp/art-ac-strip sparse-checkout set hass/custom_components/art_ac_strip
rm -rf custom_components/art_ac_strip
cp -r /tmp/art-ac-strip/hass/custom_components/art_ac_strip custom_components/
rm -rf /tmp/art-ac-strip
ha core restart   # HA OS / Supervised; otherwise restart from the UI
```

## Install (remote, from a checkout)

If you have SSH access to the HA host, deploy this folder straight to it:

```sh
make deploy   # defaults: HOST=root@homeassistant CONFIG=/config
```

`HOST` is an ssh target or `~/.ssh/config` alias, `CONFIG` the dir holding `configuration.yaml`. It
wipes and re-copies `custom_components/art_ac_strip`, then runs `ha core restart` (falls back to a
manual-restart note if the host has no `ha` CLI). Re-run the same command to update.

## Install (HACS)

HACS scans `custom_components/` only at a repository root, and this integration lives in the `hass/`
subfolder, so it can't be added as a HACS integration directly. Use the manual steps above, or
mirror this folder to its own repo and add that as a custom repository (category _Integration_).

## Tests

The whole integration is tested — device layer, config flow, and the switch/select platforms — using
`pytest-homeassistant-custom-component` (a real `hass` instance with mocked BLE).

```sh
make sync       # uv venv + dev deps (incl. the HA test harness)
make coverage   # tests + ≥95% gate across all modules
```

## Debugging

Enable debug logging by adding to `configuration.yaml` and restarting:

```yaml
logger:
  logs:
    custom_components.art_ac_strip: debug
    habluetooth: info
```

This logs each connection and outlet write (`connecting` / `connected` / `writing ports …` /
`ports now …` / `disconnected`). Watch the log over SSH:

```sh
ssh root@homeassistant 'ha core logs -f' | grep -iE 'art_ac_strip|d05e|bleak'
```

Common failures:

- `Remote peer disconnected` / `insufficient authentication` on a read or write — the strip isn't
  bonded. Run `make bond` (see [Bonding](#bonding)).
- `TimeoutError` / `could not connect` — out of range, or the host's adapter is busy. Move closer,
  or check no other client holds the connection.
- Switches stay `unavailable` — no status advert reaching HA (check the adapter, or that the
  firmware has `CONFIG_APP_ADV_STATUS_BYTE` enabled).

## Entities

- **Switch** `Outlet 1`…`Outlet N` — one per relay. `unavailable` until the first status advert
  arrives; changes from the button or another client show up too.
- **Select** `Outlet N power-on` — per-outlet power-on policy: _Off / On / Last state / Inherit_
  (Inherit follows the system default).
- **Select** `System power-on default` — _Off / On / Last state_; the policy that "Inherit" outlets
  follow.

The outlet count is chosen during setup (default 6, max 8). Select values are read from the
`defaults` characteristic once bonded; power-on policy changes take effect on the next power-up, not
immediately.
