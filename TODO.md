# art-ac-strip TODO

The lies we tell ourselves at 1 a.m., sorted roughly by how much they haunt us.

## Will actually keep me up at night

- **OTA is flaky.** Currently "retry 10 times and pray" — works often enough to feel cruel. The link
  drops mid-flash like a phone call from someone avoiding you. Root cause still at large; reward
  offered.
- **Open + app-layer key auth** — so Home Assistant can stop performing the bonded-encryption exorcism
  on a Linux box. (HA can't init BLE pairing; the RTL8723B adapter stalls on bonded-link encryption —
  see the hass memory, written in tears.) The plan, already spec'd in [`docs/SECURITY.md`](docs/SECURITY.md):
  - link stays open (no bonding); gate `ports`/`defaults`/`ota` writes on app-layer auth instead
  - challenge-response: device coughs up a nonce, client writes `HMAC-SHA256(key, nonce)[:16]`, firmware
    nods or slams the door
  - build-time key via Kconfig `APP_BLE_APP_KEY` (long hex); same key pasted into cli + hass config flow
  - i.e. the bouncer from SECURITY.md, finally hired

## Should do before pretending this is "done"

- **Support more than 6 ports**, generically, instead of the number 6 being lovingly hand-carved into
  three codebases. Refine the contract so the port count is a parameter, not a personality trait. CLI
  should auto-discover it rather than being told.
- **Evaluate the design for forward compatibility** — will future-me, holding a 12-outlet strip, curse
  present-me? (Yes. The question is how loudly.)
- **Run a deep analysis** — the kind you schedule, dread, and learn something from anyway.

## Hardware honey-do list

- **10 kΩ relay pull-downs** — the boot-flicker mod. Harmless to skip, satisfying to solder, doc'd in
  HARDWARE.md as "the reference build couldn't be bothered." Be better than the reference build.

## Suspiciously close to done

- **Watchdog** — because firmware, like all of us, occasionally needs something to notice it stopped
  responding and quietly reboot it.
- ~~Reorganize and simplify the docs~~ — done, and then some; four docs now share a sense of humour.

## Bureaucracy

- **Tag a HASS release version** — the integration works; it just needs a number stapled to it so HACS
  takes it seriously. Pure paperwork, zero soldering.
