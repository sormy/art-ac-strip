# Manual checks

The automated suite (`e2e/`, run per [TESTING.md](TESTING.md)) is the primary end-to-end layer: it
drives a bare board over BLE and Wi-Fi, the CLI, and a live Home Assistant across every firmware
variant. This page lists only what it can't reach — a real strip's hardware, gear the bench lacks, and
Home Assistant's UI. Run it before a release. Once a check is automated, delete it here: the test is
the spec, this page never repeats it.

## Setup

- Flash the variant under test (`make release flash TRANSPORT=… BLE_AUTH=… WIFI_AUTH=…`, see
  [firmware/README.md](../firmware/README.md#build-variants)).
- Open window = hold the button ~2 s (LED breathes). Factory reset = hold ~10 s.
- Client = CLI (`art-ac-strip -a <ADDR> …` or `-H <host> …`) or Home Assistant.

## Real strip

- [ ] **Relays click** — flip each outlet → the relay clicks and the socket switches
- [ ] **Outlet count** — the configured count (default 6) = the controllable sockets
- [ ] **Glitch-free boot** — power-up starts every outlet Off, then settles to policy, with no
      spurious On (the transient is gone before any client connects)
- [ ] **Button feel** — short press, ~2 s hold, ~10 s hold each do what the LED promises

## OTA

- [ ] **Upgrade from a past release** — flash the oldest supported release over USB, then `make ota`
      the current build over each transport it has → it boots, and its settings and bonds survive
- [ ] **Interrupted** — cut a BLE and a LAN upload mid-way → the strip stays on the old image
- [ ] **State survives** — outlet policies and last state intact after an update
- [ ] **Holds other links** — push over BLE while a second client stays connected → the second link
      survives (regression `0663604`: the upfront-erase radio starvation)
- [ ] **Changes transport** — a `ble` strip updated over the air to `ble-wifi`, then to `wifi`

## Radio and roaming

- [ ] **ESPHome proxy** — control and state through a Bluetooth proxy, in each BLE auth mode
- [ ] **Roams** — `open` and `hmac` work from whichever adapter is in range, no re-pair
- [ ] **Bonded: no OS prompt** — pairing in the window is one confirm; a bonded client reconnects
      silently
- [ ] **Bonded: second device** — open the window again, pair device B → A and B both control

## Wi-Fi

- [ ] **Router drop** — power the router off and on → the strip rejoins with backoff, no button
- [ ] **Setup from a phone** — hold the button, join the setup network from an iPhone and an Android
      phone → the setup page pops up by itself; join the home network through it → HA discovers the strip
- [ ] **Light sleep** — response time, free RAM, and BLE + Wi-Fi coexistence on a release build

## Home Assistant UI

The suite adds, drives and removes strips through HA's API; these are the screens a person sees.

- [ ] **Discovery** — a strip in range (Bluetooth) or on the network (Wi-Fi) surfaces under
      *Settings → Devices*, once, even when heard both ways
- [ ] **Wi-Fi screen** — after pairing, a Wi-Fi strip asks for a network; the password is masked; a
      wrong password → "Wrong password", a 5 GHz-only or unknown name → "can't see that network",
      both with the name kept; a right one adds the strip with the LAN address
- [ ] **hmac key screen** — blank enrolls a fresh key (button held); a pasted 64-hex key is stored as
      is; non-hex or wrong length re-prompts; window shut → "Couldn't enroll"; table full → says so
- [ ] **Bond dialog** — hold the button, submit → paired in one step; LED dark → "Couldn't bond"
- [ ] **Reconfigure** — hmac: the key screen pre-filled; bonded: re-bond in place; open: "Nothing to
      reconfigure"; a strip reflashed to another mode routes by its live mode
- [ ] **Re-auth** — a refused key raises the re-auth prompt; entering the enrolled key restores control
- [ ] **Remove** — deleting the device clears the host bond, so a re-add pairs clean

## Known limitations (expected, not failures)

- **A single bond doesn't roam.** A bond lives on the controller that paired; bond each adapter that
  should reach the strip (**⋮ → Reconfigure** near each).
- **Just Works = no MITM protection.** An attacker present during the pairing window could MITM that
  one bond.
