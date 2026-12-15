# art-ac-strip — Home Assistant integration

> **Part of the [art-ac-strip](https://github.com/sormy/art-ac-strip) project** — a 6-outlet BLE smart AC
> power strip on open ESP32-C3 firmware. The [main repo](https://github.com/sormy/art-ac-strip) has the
> firmware, the BLE protocol, the CLI, wiring, and the security model. This HACS repo is a **generated
> mirror** of the project's `hass/` folder — open issues and PRs in the main repo.

Exposes the six outlets of an art-ac-strip as Home Assistant **switch** entities over BLE, or over
Wi-Fi for strips built with it.

- Auto-discovered on the LAN over zeroconf, or — a strip built without Wi-Fi — over BLE by name
  (`art-ac-strip-*`).
- Added under the strip's own name when it has one, else its id. The name is read once at setup:
  renaming the strip later doesn't rename the device in HA — rename it there.
- State comes from the advertised status byte — no connection is needed to read it. Control opens a
  connection and reuses it for follow-up commands, dropping it after ~30 s idle and retrying
  transient drops.
- Talks through Home Assistant's own Bluetooth (local adapter or ESPHome proxy).
- Uses only stable HA APIs, so it survives HA updates.

## Requirements

- Home Assistant 2025.8+ (its icon shows from 2026.3) with the Bluetooth integration set up. Validated on a Sabrent BT-UB40
  (CSR8510) USB adapter (~$10 on amazon.com) — the known-good adapter for bonding on a Linux/BlueZ host.
- One of the strip's security modes (see [docs/SECURITY.md](https://github.com/sormy/art-ac-strip/blob/main/docs/SECURITY.md)):
  - **`bonded`** — the firmware **default** and the strongest mode: a one-time bond, done right in
    the setup flow (the integration bonds natively — no `bluetoothctl`, no `make bond`). The bond
    stays on one controller and can't roam, so for a strip that moves between adapters/proxies, bond
    each — read [Bonding](#bonding-bonded--the-default).
  - **`open+hmac-cmd`** — opt-in: plaintext link gated by an HMAC key, so **no bonding** and it roams
    freely across adapters and ESPHome proxies. Enroll a key once with the CLI, paste it at setup.
  - **`open`** — no auth, no key; anyone in range can switch outlets. Bench/trusted only. Just add
    it.

## Setting the key (`open+hmac-cmd`)

An `open+hmac-cmd` strip won't switch outlets until it knows a shared secret. Enroll one with the CLI
(hold the strip's button so the LED breathes, then `art-ac-strip enroll`), and paste the **same
hex** into the **Key** field when you add the integration. That's it — no `make bond`, no
`bluetoothctl`.

If you add the integration without the key (or with a stale one), control fails and HA pops a
**re-authenticate** dialog asking for it — paste the key there and you're set.

## Bonding (`bonded` — the default)

> The default firmware. (Built `open+hmac-cmd` or `open` instead? Use the key / just-add notes above and
> skip this section.)

Adding a `bonded` strip shows a **Bond** dialog. Hold the strip's button ~2 s (LED breathes, opens
the 30 s pairing window) and submit; the integration registers a Just-Works agent on the host's
BlueZ and pairs. If the host already holds the bond (e.g. a re-add), setup skips straight to adding
— no pairing screen. Bonds persist across reboots; a factory reset wipes the strip's bonds.

Roaming across controllers:

- **One fixed adapter → bond once, done.** If the strip sits in one place reached best by a single
  adapter, the bond from setup is all you need. No re-pairing, ever.
- **Multiple adapters / proxies → bond each.** A bond is per-controller: the link key lives on the
  adapter (or ESPHome proxy — presumed, untested) that paired, and HA routes by signal strength with
  no per-device pinning. So if the strip or an adapter moves and HA picks a controller that isn't
  bonded, control fails. To make roaming work, bond **every** controller that can reach the strip:
  move the strip near each one, **⋮ → Reconfigure**, repeat. Once all are bonded, any of them takes
  over seamlessly.
- (`open+hmac-cmd` needs none of this — the key rides each command, so it roams across every adapter and
  proxy after a single enrollment.)

**Re-pairing in place** — **⋮ → Reconfigure**, hold the strip's button until the LED breathes, then
submit. It re-establishes the credential **in place** — keeping the device, its entities, and
automations — and never re-asks for the key. When you need it:

- **bonding** — after a factory reset, or to bond another adapter for roaming (above). Clears the
  stale host bond and re-pairs.
- **open+hmac-cmd** — only after a factory reset (which wipes the strip's key table); re-enrolls the key
  the integration already holds. Not needed for roaming — it roams without bonding.

(Removing and re-adding the device also works.)

Fallback if HA can't pair on your host — bond over SSH (needs key-auth SSH and `bluetoothctl`):

```sh
make bond              # uses HOST=root@homeassistant; auto-detects the strip
# make bond MAC=AA:BB:CC:DD:EE:FF   # if auto-detect can't find it
```

### Private status (optional)

The strip advertises its outlet on/off state so any scanner reads it without connecting — handy, but
on a bonded (encrypted) strip it leaks the very state the link is meant to protect. Build the
firmware with the advert off to keep state private (the flag is general, but privacy matters most
here):

```sh
# firmware sdkconfig (or a sdkconfig.* fragment)
CONFIG_APP_ADV_STATUS_BYTE=n
```

This integration still tracks state with the advert off: over the connection it reads `CHR_PORTS`, then
subscribes to its notify, so switches refresh on every change — no advert, no leak. The CLI's `ui` does
the same. With the advert on, HA still subscribes while it holds a link after a command: BlueZ reports
no adverts from a peer it's connected to. (Default is on — fast, no connection needed; turn it off only
when you want the privacy.)

## Over Wi-Fi

A strip with Wi-Fi on your network
([WIFI.md](https://github.com/sormy/art-ac-strip/blob/main/docs/WIFI.md)) is discovered over zeroconf:
confirm, and it's added. State follows the strip's event stream; while the strip is unreachable its
entities are `unavailable`, and the integration reconnects on its own. A new DHCP address is picked
up from the next announcement.

A strip with Wi-Fi is added over the LAN only: its advert says it has Wi-Fi, so HA doesn't offer it
over Bluetooth — join it to Wi-Fi with the CLI (`art-ac-strip wifi`) and it's discovered there. An
entry added over BLE before keeps working; delete it to have the strip found on the LAN.

A strip with LAN `hmac` asks for a key at setup: hold its button until the LED breathes and submit
blank to enroll a new one, or paste a key enrolled with the CLI. After a factory reset, set up its
Wi-Fi again ([WIFI.md](https://github.com/sormy/art-ac-strip/blob/main/docs/WIFI.md#setting-it-up)),
then Reconfigure to enroll a new key; Reconfigure also enrolls one on a strip reflashed to `hmac`. A
refused key opens a re-authenticate dialog that enrolls a new one the same way. On an `open` strip anyone on the network can switch the outlets.

## Install (manual)

Run on the Home Assistant host, from your config directory (the one with `configuration.yaml`):

```sh
cd /config   # or wherever configuration.yaml lives
mkdir -p custom_components
git clone --depth 1 --filter=blob:none --sparse https://github.com/sormy/art-ac-strip /tmp/art-ac-strip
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
git clone --depth 1 --filter=blob:none --sparse https://github.com/sormy/art-ac-strip /tmp/art-ac-strip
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
subfolder of the monorepo, so it can't be added directly. It's published to a generated mirror whose
root is this folder — [`sormy/art-ac-strip-hass`](https://github.com/sormy/art-ac-strip-hass) — which
you add to HACS as a **custom repository** (category _Integration_). Maintainers regenerate the mirror
from the monorepo with `scripts/publish-mirror.sh` (pure git, one-way; the monorepo stays the source of
truth). Or just use the manual steps above.

## Tests

The whole integration is tested — device layer, config flow, and the switch/select platforms — using
`pytest-homeassistant-custom-component` (a real `hass` instance with mocked BLE), pinned to the oldest
supported Home Assistant; the e2e suite runs the integration on a live, current one.

```sh
make            # default: build + lint + type-check + test
make sync       # uv venv + dev deps (incl. the HA test harness)
make lint       # ruff (lint + format check) + pyright (strict on custom_components)
make format     # ruff auto-format + auto-fix
make coverage   # tests + ≥95% gate across all modules
```

## Debugging

**Live, no restart** — _Developer Tools → Actions_, call `logger.set_level`:

```yaml
action: logger.set_level
data:
  custom_components.art_ac_strip: debug
  bleak.backends.bluezdbus.client: debug # BlueZ ReadValue/WriteValue + InProgress retries
```

**Persistent** — add to `configuration.yaml` and restart:

```yaml
logger:
  logs:
    custom_components.art_ac_strip: debug
    bleak.backends.bluezdbus.client: debug
    habluetooth: info
```

What you'll see (all `debug`, except failures which are `warning`):

- **Setup** — `detected mode <m>`, `already bonded, skipping pairing`, `bonded`, `key enrolled`,
  `reconfigure detected mode …` / `re-bonded` / `re-enrolled key`. A host bond left from an earlier
  flash or a reset is dropped: `clearing the stale host bond` / `the host's bond doesn't open the strip`.
- **Runtime** — `connecting` → `connected [open+hmac-cmd signing | open+hmac-cmd (no key) | open/bonded]`,
  `writing ports …`, `disconnected`, `op timed out (n/3)`.
- **Background state** — `power-on policy loaded` (selects populate, logged once), and
  `status subscribe failing` (logged once per outage, not every tick).

Watch it over SSH:

```sh
ssh root@homeassistant 'ha core logs -f' | grep -iE 'art_ac_strip|d05e|bleak|InProgress'
```

Common failures:

- a rejected write — `open+hmac-cmd` strip with a missing/wrong key shows `Application-specific Error
  0x80` (`AUTH_FAILED`); enter the enrolled key (see
  [Setting the key](#setting-the-key-openhmac-cmd)). A `bonded` strip instead shows `insufficient
  authentication` (no bond) — re-add the integration to bond.
- `TimeoutError` / `could not connect` — out of range, or the host's adapter is busy. Move closer,
  or check no other client holds the connection.
- Switches stay `unavailable` — no status advert reaching HA (check the adapter, or that the
  firmware has `CONFIG_APP_ADV_STATUS_BYTE` enabled).
- **(Bonding) re-add/re-bond fails — control dead, reads stuck** — after removing a `bonded` device,
  adding it back may leave reads wedged (`org.bluez.Error.InProgress`): BlueZ can keep an
  interrupted read pending and never clears it on reconnect. **Power-cycle the whole Home Assistant
  host** (not just the integration or `ha core restart` — bluetoothd lives in the host) to clear it,
  then re-add. See [bluez#21](https://github.com/bluez/bluez/issues/21).

## Entities

- **Switch** `Outlet 1`…`Outlet N` — one per relay. `unavailable` until the first status advert
  (over Wi-Fi, the first event) arrives; changes from the button or another client show up too.
- **Select** `Outlet N power-on` — per-outlet power-on policy: _Off / On / Last state / Inherit_
  (Inherit follows the system default).
- **Select** `System power-on` — _Off / On / Last state_; the policy that "Inherit" outlets follow.

The outlet count is read from the strip (`info`, or `GET /v1/info`) once during setup and remembered
on the config entry — no rebuild per strip, whatever the count. Select values come from
`power_on_policy` on first connect (over Wi-Fi, the first `policy` event); power-on policy changes
take effect on the next power-up, not immediately.
