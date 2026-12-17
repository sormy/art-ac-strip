# art-ac-strip — Home Assistant integration

> **Part of [art-ac-strip](https://github.com/sormy/art-ac-strip)**, a 6-outlet smart AC strip on open
> ESP32-C3 firmware. The main repo has the firmware, the protocol, the CLI, the wiring, and the
> security model. This HACS repo is a **generated mirror** of its `hass/` folder — open issues and PRs
> there.

Turns each outlet of an art-ac-strip into a Home Assistant **switch**, with a power-on policy
**select** per outlet. It reaches the strip over Wi-Fi when the strip has it, otherwise over Home
Assistant's own Bluetooth (a local adapter or an ESPHome proxy).

- **Discovered automatically** — over zeroconf on the LAN, or over Bluetooth by name
  (`art-ac-strip-*`) for a strip without Wi-Fi.
- **Named after the strip** when it has a name, else its id. The name is read once at setup; rename
  the device in HA after that.
- **Live** — over Wi-Fi, state follows the strip's event stream; over Bluetooth it comes from the
  advertisement, so reading needs no connection. Commands reuse one connection, dropped after ~30 s
  idle.
- **Stable HA APIs only**, so it survives Home Assistant updates.

## Requirements

- **Home Assistant 2025.8 or newer.** The strip's icon shows from 2026.3.
- **For Bluetooth:** the Bluetooth integration set up. A Sabrent BT-UB40 (CSR8510, ~$10) is the
  known-good adapter for bonding on a Linux/BlueZ host.

## Install

### HACS (recommended)

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=sormy&repository=art-ac-strip-hass&category=integration)

The button opens the repository in your HACS. Without it:

1. In Home Assistant, open **HACS → ⋮ → Custom repositories**.
2. Add `https://github.com/sormy/art-ac-strip-hass`, type **Integration**.
3. Search HACS for **art-ac-strip**, open it, and **Download**.
4. Restart Home Assistant.

HACS tracks the mirror's `main`: every change to the integration shows up as an update in HACS, and
installing it is the same Download and restart. (HACS reads integrations only at a repo's root, hence
the generated mirror rather than the monorepo.)

### Manually

On the Home Assistant host, from the directory with `configuration.yaml`:

```sh
cd /config
git clone --depth 1 --filter=blob:none --sparse https://github.com/sormy/art-ac-strip /tmp/art-ac-strip
git -C /tmp/art-ac-strip sparse-checkout set hass/custom_components/art_ac_strip
rm -rf custom_components/art_ac_strip && mkdir -p custom_components
cp -r /tmp/art-ac-strip/hass/custom_components/art_ac_strip custom_components/
rm -rf /tmp/art-ac-strip
ha core restart   # HA OS / Supervised; otherwise restart from the UI
```

Run the same steps again to update.

### From a checkout

With SSH access to the host:

```sh
make deploy   # HOST=root@homeassistant CONFIG=/config by default
```

It replaces `custom_components/art_ac_strip` and restarts Home Assistant (or tells you to, if the host
has no `ha` CLI).

However you installed it, the strip then appears as discovered under _Settings → Devices &
services_; [Adding a strip](#adding-a-strip) covers what setup asks.

## Adding a strip

### Over Wi-Fi

A strip with Wi-Fi is run over the LAN, however it was found. Found over Bluetooth, it's paired as its
BLE mode asks (below), then setup asks for your Wi-Fi name and password: Home Assistant hands them to
the strip over BLE, waits for it to join, and adds it at its new address. A strip already on a network
skips the question; a wrong password or an unseen network asks again. A Wi-Fi-only strip gets there from a phone: hold its button and join its
setup network, and a page asks for your Wi-Fi. Already on your network
([WIFI.md](https://github.com/sormy/art-ac-strip/blob/main/docs/WIFI.md)), it's also found over
zeroconf: confirm, and it's added. An older Bluetooth entry for it keeps working; delete it to have the
strip found on the LAN.

- **`open` LAN** — nothing to enter. Anyone on the network can switch the outlets.
- **`hmac` LAN** — setup asks for a key: hold the strip's button until the LED breathes and leave it
  blank to enroll a new one, or paste a key enrolled with the CLI. A strip with an `open+hmac-cmd`
  Bluetooth side reuses the key it enrolled there.

While the strip is unreachable its entities are `unavailable`; the integration reconnects on its own
and picks up a new DHCP address from the next announcement.

### Over Bluetooth

What setup asks depends on the strip's security mode
([SECURITY.md](https://github.com/sormy/art-ac-strip/blob/main/docs/SECURITY.md)):

- **`bonded`** (the firmware default) — a **Bond** dialog. Hold the strip's button ~2 s (the LED
  breathes; a BLE-only build's window stays open 30 s) and submit; the integration pairs through the host's
  BlueZ itself — no `bluetoothctl`. A host that already holds the bond skips straight to adding.
- **`open+hmac-cmd`** — a **Key** field. Enroll a key with the CLI (hold the button, then
  `art-ac-strip enroll`) and paste the same hex. Add it without one and HA asks again when control
  fails.
- **`open`** — nothing to enter; anyone in range can switch the outlets.

**Roaming between adapters.** A bond lives on the adapter (or ESPHome proxy — presumed, untested)
that made it, and HA picks whichever controller hears the strip best. With one adapter, bond once and
you're done. With several, bond each: move the strip near it, **⋮ → Reconfigure**, repeat.
`open+hmac-cmd` needs none of this — the key rides every command.

### Re-pairing and resets

**⋮ → Reconfigure**, with the strip's button held until the LED breathes, re-pairs in place, keeping
the device, its entities, and your automations. You need it:

- after a factory reset (it wipes the strip's bonds and keys): Reconfigure re-bonds, or re-enrolls the
  key the integration already holds. On Wi-Fi, set up the strip's network again first
  ([WIFI.md](https://github.com/sormy/art-ac-strip/blob/main/docs/WIFI.md#setting-it-up));
- to bond another adapter for roaming;
- after reflashing a strip to `hmac`, to enroll a key.

A refused key opens a re-authenticate dialog that enrolls a new one the same way. If HA can't pair on
your host, bond over SSH instead (key-auth SSH and `bluetoothctl` on the host):

```sh
make bond                          # HOST=root@homeassistant; finds the strip itself
make bond MAC=AA:BB:CC:DD:EE:FF    # if it can't
```

### Private state

The strip advertises its outlets so any scanner can read them — handy, but on a `bonded` strip that
leaks exactly what the encrypted link protects. Build the firmware with `CONFIG_APP_ADV_STATUS_BYTE=n`
to keep it private. The integration then reads the outlets over the connection and subscribes to
changes, so it still updates live. (It subscribes whenever it holds a connection anyway, since BlueZ
reports no adverts from a connected peer.)

## Entities

- **Switch** `Outlet 1`…`Outlet N` — one per relay; `unavailable` until the first status arrives.
  Changes from the button or another client show up too.
- **Select** `Outlet N power-on` — _Off / On / Last state / Inherit_ (follow the system policy).
- **Select** `System power-on` — _Off / On / Last state_, what `Inherit` outlets follow.

The outlet count comes from the strip at setup, so any count works without a rebuild. Power-on
policies take effect at the next power-up.

## Debugging

Turn on debug logs live, from _Developer Tools → Actions_:

```yaml
action: logger.set_level
data:
  custom_components.art_ac_strip: debug
  bleak.backends.bluezdbus.client: debug # BlueZ reads/writes and InProgress retries
```

Or for good, in `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.art_ac_strip: debug
    bleak.backends.bluezdbus.client: debug
    habluetooth: info
```

Then watch: `ssh root@homeassistant 'ha core logs -f' | grep -iE 'art_ac_strip|bleak|InProgress'`.
Setup logs the detected mode and each bond or enroll step; at runtime you'll see connects, writes,
disconnects, and timeouts. Failures are warnings, the rest debug.

Common failures:

- **`Application-specific Error 0x80`** — an `open+hmac-cmd` strip refused the key: enter the
  enrolled one. **`insufficient authentication`** on a `bonded` strip means no bond: Reconfigure.
- **`TimeoutError` / `could not connect`** — out of range, or another client holds the strip.
- **Switches stay `unavailable`** over Bluetooth — no advert reaches HA: check the adapter, and that
  the firmware advertises status.
- **Re-adding a `bonded` strip leaves reads stuck** (`org.bluez.Error.InProgress`) — BlueZ can keep
  an interrupted read pending forever ([bluez#21](https://github.com/bluez/bluez/issues/21)). Reboot
  the whole Home Assistant host — `bluetoothd` lives there, so restarting HA isn't enough — then
  re-add.

## Tests

The device layer, config flow, and platforms run against
`pytest-homeassistant-custom-component` (a real `hass` with mocked BLE), pinned to the oldest
supported Home Assistant; the e2e suite runs the integration on a live, current one.

```sh
make            # lint, type-check, test (the default)
make sync       # the venv, with the HA test harness
make lint       # ruff + pyright (strict on custom_components)
make format     # ruff auto-format and auto-fix
make coverage   # tests + the ≥95% gate
```
